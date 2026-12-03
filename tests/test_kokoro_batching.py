"""Tests for batched Kokoro inference.

The equivalence test uses randomly initialized weights, so it needs neither a
download nor a GPU. It runs in float64 on purpose: the vocoder integrates pitch
into phase, so in float32 rounding errors grow large enough to hide real bugs
such as padding leaking into shorter items.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("kokoro")

from plugins.kokoro import _load_kpipeline  # noqa: E402
from plugins.kokoro import batching  # noqa: E402
from plugins.kokoro.batching import BatchedPipeline, BatchItem, SpeechCall  # noqa: E402

CONFIG = {
    "vocab": {chr(ord("a") + i): i + 1 for i in range(26)},
    "n_token": 30,
    "hidden_dim": 512,
    "style_dim": 128,
    "n_layer": 2,
    "max_dur": 8,
    "dropout": 0.0,
    "text_encoder_kernel_size": 5,
    "n_mels": 80,
    "plbert": {
        "hidden_size": 32,
        "num_attention_heads": 2,
        "intermediate_size": 32,
        "max_position_embeddings": 64,
        "num_hidden_layers": 1,
    },
    "istftnet": {
        "upsample_kernel_sizes": [20, 12],
        "upsample_rates": [10, 6],
        "gen_istft_hop_size": 5,
        "gen_istft_n_fft": 20,
        "resblock_dilation_sizes": [[1, 3, 5], [1, 3, 5], [1, 3, 5]],
        "resblock_kernel_sizes": [3, 7, 11],
        "upsample_initial_channel": 512,
    },
}


@pytest.fixture
def model(tmp_path, monkeypatch):
    _load_kpipeline()  # applies the transformers 5 workaround
    from kokoro.model import KModel

    empty = tmp_path / "empty.pth"
    torch.save({}, empty)  # nothing to load: keep the random weights
    default_dtype = torch.get_default_dtype()
    torch.set_default_dtype(torch.float64)
    torch.manual_seed(0)
    try:
        model = KModel(repo_id="test", config=CONFIG, model=str(empty)).double().eval()
        stft = model.decoder.generator.stft
        stft.window = stft.window.double()
        # The vocoder's noise is random by design; remove it to compare outputs.
        monkeypatch.setattr(torch, "randn_like", lambda x, **k: torch.zeros_like(x))
        monkeypatch.setattr(torch, "rand", lambda *a, **k: torch.zeros(*a, **k))
        yield model
    finally:
        torch.set_default_dtype(default_dtype)


def test_batch_matches_stock_model(model):
    assert batching.supports_batching(model)
    generator = torch.Generator().manual_seed(1)
    items = [
        BatchItem(phonemes, torch.randn(1, 256, generator=generator), speed)
        for phonemes, speed in [("abcdefghijkl", 1.0), ("a", 1.0), ("hello", 1.3), ("xyzzy", 0.8)]
    ]
    expected = [model(i.phonemes, i.ref_s, i.speed, return_output=True) for i in items]

    batching.optimize_for_inference(model)
    actual = batching.forward_batch(model, items)

    for (audio, pred_dur), stock in zip(actual, expected):
        assert pred_dur.tolist() == stock.pred_dur.tolist()
        assert audio.shape == stock.audio.shape
        error = (audio - stock.audio).norm() / stock.audio.norm()
        assert error < 1e-5


class FakeSplitter:
    """Yields one result per line, like KPipeline without a model."""

    def __call__(self, text, voice, speed, split_pattern):
        for line in text.split(split_pattern):
            yield SimpleNamespace(graphemes=line, phonemes=line, tokens=None, output=None)


def make_batched(budget):
    batched = BatchedPipeline.__new__(BatchedPipeline)
    batched._pipeline = SimpleNamespace(load_voice=lambda voice: torch.zeros(510, 1, 256))
    batched._splitter = FakeSplitter()
    batched._model = type("Model", (), {"Output": SimpleNamespace})()
    batched._budget = budget
    return batched


def test_stream_keeps_order_and_respects_budget(monkeypatch):
    batches = []

    def fake_forward(model, items):
        batches.append([len(i.phonemes) + 2 for i in items])
        return [(i.phonemes, None) for i in items]

    monkeypatch.setattr(batching, "forward_batch", fake_forward)
    texts = ["a" * 9 + "\nbb", "ccc", "d" * 30 + "\ne\nff", "g" * 7]
    calls = (SpeechCall(text, "voice", 1.0, "\n") for text in texts)
    results = list(make_batched(budget=20).stream(calls))

    expected = [(i, line) for i, text in enumerate(texts) for line in text.split("\n")]
    assert [(i, r.output.audio) for i, r in results] == expected
    # Only a single item may exceed the budget
    assert all(len(b) == 1 or len(b) * max(b) <= 20 for b in batches)
    assert any(len(b) > 1 for b in batches)


def test_stream_reads_ahead_lazily(monkeypatch):
    monkeypatch.setattr(
        batching, "forward_batch", lambda model, items: [(i.phonemes, None) for i in items]
    )
    read = []

    def calls():
        for i in range(100):
            read.append(i)
            yield SpeechCall("a" * 8, "voice", 1.0, "\n")

    next(make_batched(budget=20).stream(calls()))
    assert len(read) == 4  # two batches of two


def test_out_of_memory_halves_the_batch(monkeypatch):
    def fake_forward(model, items):
        if len(items) > 2:
            raise torch.cuda.OutOfMemoryError("too big")
        return [(i.phonemes, None) for i in items]

    monkeypatch.setattr(batching, "forward_batch", fake_forward)
    monkeypatch.setattr(torch.cuda, "empty_cache", lambda: None)
    batched = make_batched(budget=1000)
    texts = [c * 5 for c in "abcdefg"]
    results = list(batched.stream(SpeechCall(t, "voice", 1.0, "\n") for t in texts))
    assert [r.output.audio for _, r in results] == texts
    assert batched._budget < 1000


def test_out_of_memory_on_single_item_is_raised(monkeypatch):
    def fake_forward(model, items):
        raise torch.cuda.OutOfMemoryError("too big")

    monkeypatch.setattr(batching, "forward_batch", fake_forward)
    with pytest.raises(torch.cuda.OutOfMemoryError):
        list(make_batched(budget=1000).stream([SpeechCall("abc", "voice", 1.0, "\n")]))
