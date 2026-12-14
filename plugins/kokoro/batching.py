"""Batched inference for Kokoro.

``KModel`` only supports one utterance per forward pass. Each pass issues
thousands of tiny CUDA kernels, so a fast GPU spends most of its time waiting
for Python to launch the next one. Running many utterances per pass fixes that.

Padding a batch naively changes the audio: instance norm averages over the
padding, and convolutions, LSTMs and the (i)STFT read across the end of the
shorter items. Everything here is therefore masked so that each item gets the
result it would have had alone (up to float rounding and the vocoder's random
noise). ``tests/test_kokoro_batching.py`` checks that against the stock model.

The weights and submodules are the stock ones from kokoro 0.9.x; only the
forward pass is reimplemented.
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass
from typing import Any, Iterable, Iterator, Sequence

import torch
import torch.nn.functional as F
from torch.nn.utils.rnn import pack_padded_sequence, pad_packed_sequence


logger = logging.getLogger(__name__)

# Run the vocoder's convolutions in float16 on CUDA (~1.6x faster). The error
# is about 42 dB below the speech.
HALF_VOCODER = True

# Batch size is limited by padded phonemes, which is what VRAM use scales with.
# Throughput is flat beyond this limit; it is lowered on smaller GPUs.
MAX_BATCH_PHONEMES = 12_000
BYTES_PER_PHONEME = 1_000_000

#: Conservative batch used when the driver cannot report free memory. ROCm and
#: some non-CUDA builds fail those probes; the out-of-memory retry in
#: ``_forward`` halves the batch further if this is still too large.
FALLBACK_BATCH_PHONEMES = 2_048


@dataclass(frozen=True)
class BatchItem:
    """One utterance: phonemes, its 1x256 style vector, and its speed."""

    phonemes: str
    ref_s: torch.Tensor
    speed: float = 1.0


class _Span:
    """Valid part of a padded [B, C, T] tensor, at one time resolution."""

    def __init__(self, lengths: torch.Tensor, size: int) -> None:
        steps = torch.arange(size, device=lengths.device)
        self.count = lengths[:, None, None]
        self.padding = (steps[None] >= lengths[:, None])[:, None]

    def clear_(self, x: torch.Tensor) -> torch.Tensor:
        """Zero the padding of *x* in place."""
        return x.masked_fill_(self.padding, 0.0)


class _Lengths:
    """Frame counts of a batch, giving a cached span per time resolution."""

    def __init__(self, lengths: torch.Tensor) -> None:
        self.lengths = lengths
        self._spans: dict[tuple[int, int, int], _Span] = {}

    def span(self, scale: int, offset: int, size: int) -> _Span:
        """Span that is valid below ``length * scale + offset``."""
        key = (scale, offset, size)
        if key not in self._spans:
            self._spans[key] = _Span(self.lengths * scale + offset, size)
        return self._spans[key]


def supports_batching(model: Any) -> bool:
    """Whether *model* has the kokoro 0.9.x layout this module relies on."""
    try:
        return (
            hasattr(model, "bert_encoder")
            and hasattr(model.predictor, "shared")
            and hasattr(model.decoder, "asr_res")
            # The complex STFT is the variant reimplemented below.
            and type(model.decoder.generator.stft).__name__ == "TorchSTFT"
        )
    except AttributeError:
        return False


def optimize_for_inference(model: Any) -> None:
    """Fold weight-norm into plain weights, so it isn't recomputed per call."""
    for module in model.modules():
        if hasattr(module, "weight_g") and hasattr(module, "weight_v"):
            torch.nn.utils.remove_weight_norm(module)


def _lstm(lstm: Any, x: torch.Tensor, lengths: torch.Tensor) -> torch.Tensor:
    """Run a batch-first LSTM over padded [B, T, C] without reading padding."""
    packed = pack_padded_sequence(x, lengths, batch_first=True, enforce_sorted=False)
    lstm.flatten_parameters()
    out, _ = lstm(packed)
    return pad_packed_sequence(out, batch_first=True, total_length=x.shape[1])[0]


def _adain_(
    layer: Any, x: torch.Tensor, s: torch.Tensor, span: _Span
) -> torch.Tensor:
    """AdaIN1d with statistics over valid steps only. Overwrites *x*.

    The vocoder runs this on gigabyte-sized tensors, so it is written to touch
    memory as few times as possible. Statistics always use at least float32.
    """
    norm = layer.norm
    dtype = torch.promote_types(x.dtype, torch.float32)
    span.clear_(x)
    mean = x.sum(-1, keepdim=True, dtype=dtype) / span.count
    power = torch.linalg.vector_norm(x, dim=-1, keepdim=True, dtype=dtype).square()
    var = (power / span.count - mean.square()).clamp(min=0)
    gamma, beta = layer.fc(s)[:, :, None].to(dtype).chunk(2, dim=1)
    scale = (1 + gamma) * norm.weight[None, :, None] / torch.sqrt(var + norm.eps)
    shift = (1 + gamma) * norm.bias[None, :, None] + beta - mean * scale
    return span.clear_(x.mul_(scale.to(x.dtype)).add_(shift.to(x.dtype)))


def _style_block(
    block: Any, x: torch.Tensor, s: torch.Tensor, lens: _Lengths, scale: int
) -> torch.Tensor:
    """AdainResBlk1d. ``scale`` is the input's time scale relative to ``lens``."""
    h = _adain_(block.norm1, x.clone(), s, lens.span(scale, 0, x.shape[-1]))
    h = block.pool(block.actv(h))
    span = lens.span(scale * (h.shape[-1] // x.shape[-1]), 0, h.shape[-1])
    # The upsampling pool has a bias, which makes the padding non-zero again.
    h = block.conv1(span.clear_(h))
    h = block.conv2(block.actv(_adain_(block.norm2, h, s, span)))
    return (h + block._shortcut(x)) * 2**-0.5


def _snake_(x: torch.Tensor, alpha: torch.Tensor) -> torch.Tensor:
    """x + sin(alpha * x)^2 / alpha. Overwrites *x*."""
    alpha = alpha.to(x.dtype)
    wave = (x * alpha).sin_()
    return x.add_(wave.square_().div_(alpha))


def _res_block(
    block: Any, x: torch.Tensor, s: torch.Tensor, span: _Span
) -> torch.Tensor:
    """AdaINResBlock1. AdaIN and snake both keep padding at exactly zero."""
    x = x.clone()
    for c1, c2, n1, n2, a1, a2 in zip(
        block.convs1, block.convs2, block.adain1, block.adain2, block.alpha1, block.alpha2
    ):
        h = c1(_snake_(_adain_(n1, x.clone(), s, span), a1))
        x += c2(_snake_(_adain_(n2, h, s, span), a2))
    return x


def _stft(
    stft: Any, x: torch.Tensor, lengths: torch.Tensor
) -> tuple[torch.Tensor, torch.Tensor]:
    """Centered STFT that reflects each item at its own end."""
    pad = stft.filter_length // 2
    pos = torch.arange(-pad, x.shape[1] + pad, device=x.device)[None]
    last = lengths[:, None] - 1
    index = torch.where(pos > last, 2 * last - pos, pos.abs()).clamp(min=0)
    spec = torch.stft(
        x.gather(1, index),
        stft.filter_length,
        stft.hop_length,
        stft.win_length,
        window=stft.window.to(x.device),
        center=False,
        return_complex=True,
    )
    return spec.abs(), spec.angle()


def _istft(
    stft: Any, mag: torch.Tensor, phase: torch.Tensor, span: _Span
) -> torch.Tensor:
    """Centered inverse STFT, normalized by each item's own window envelope."""
    n_fft, hop = stft.filter_length, stft.hop_length
    window = stft.window.to(mag.device)
    frames = torch.fft.irfft(torch.polar(span.clear_(mag), phase), n=n_fft, dim=1)
    size = (1, (mag.shape[-1] - 1) * hop + n_fft)

    def overlap_add(v: torch.Tensor) -> torch.Tensor:
        return F.fold(v, size, (1, n_fft), stride=(1, hop))[:, 0, 0]

    audio = overlap_add(frames * window[None, :, None])
    envelope = overlap_add(window.square()[None, :, None] * ~span.padding)
    trim = n_fft // 2
    return (audio / envelope.clamp(min=1e-11))[:, trim:-trim]


def _generate(
    gen: Any, x: torch.Tensor, s: torch.Tensor, f0: torch.Tensor, lens: _Lengths
) -> torch.Tensor:
    """Generator (vocoder). ``x`` and ``f0`` run at 2 steps per frame."""
    samples_per_step = int(gen.f0_upsamp.scale_factor)
    hop = gen.stft.hop_length
    source, _, _ = gen.m_source(gen.f0_upsamp(f0[:, None]).transpose(1, 2))
    har = torch.cat(
        _stft(gen.stft, source[..., 0], lens.lengths * 2 * samples_per_step), dim=1
    )
    lens.span(2 * samples_per_step // hop, 1, har.shape[-1]).clear_(har)

    # Pitch and phase above need float32. The convolutions below don't, and they
    # are most of the work, so on CUDA they run in half precision.
    with torch.autocast(x.device.type, torch.float16, enabled=HALF_VOCODER and x.is_cuda):
        scale, offset = 2, 0
        for i in range(gen.num_upsamples):
            x = F.leaky_relu(x, negative_slope=0.1)
            x = gen.ups[i](lens.span(scale, offset, x.shape[-1]).clear_(x))
            scale *= gen.ups[i].stride[0]
            if i == gen.num_upsamples - 1:
                x = gen.reflection_pad(x)
                offset = 1
            span = lens.span(scale, offset, x.shape[-1])
            x = x + _res_block(gen.noise_res[i], gen.noise_convs[i](har), s, span)
            blocks = gen.resblocks[i * gen.num_kernels : (i + 1) * gen.num_kernels]
            x = sum(_res_block(block, x, s, span) for block in blocks) / gen.num_kernels
        x = gen.conv_post(span.clear_(F.leaky_relu(x)))

    x = x.to(f0.dtype)
    bins = gen.post_n_fft // 2 + 1
    return _istft(gen.stft, torch.exp(x[:, :bins]), torch.sin(x[:, bins:]), span)


@torch.inference_mode()
def forward_batch(
    model: Any, items: Sequence[BatchItem]
) -> list[tuple[torch.Tensor, torch.Tensor]]:
    """Synthesize *items* in one pass; returns CPU ``(audio, pred_dur)`` each."""
    device = model.device
    ids = [
        [0, *(i for i in map(model.vocab.get, item.phonemes) if i is not None), 0]
        for item in items
    ]
    token_counts = torch.tensor([len(row) for row in ids])  # on CPU, for packing
    width = int(token_counts.max())
    assert width <= model.context_length, (width, model.context_length)
    input_ids = torch.tensor([row + [0] * (width - len(row)) for row in ids], device=device)
    padding = torch.arange(width, device=device)[None] >= token_counts.to(device)[:, None]
    ref_s = torch.cat([item.ref_s.reshape(1, -1) for item in items]).to(device)
    speed = torch.tensor([float(item.speed) for item in items], device=device)
    decoder_style, s = ref_s[:, :128], ref_s[:, 128:]

    # Text -> durations
    predictor = model.predictor
    hidden = model.bert(input_ids, attention_mask=(~padding).int())
    hidden = model.bert_encoder(hidden).transpose(1, 2)
    d = predictor.text_encoder(hidden, s, token_counts, padding)
    logits = predictor.duration_proj(_lstm(predictor.lstm, d, token_counts))
    duration = torch.sigmoid(logits).sum(-1) / speed[:, None]
    pred_dur = duration.round().clamp(min=1).long().masked_fill(padding, 0).cpu()

    # Durations -> frame alignment
    frame_counts = pred_dur.sum(1)
    frames = int(frame_counts.max())
    index = torch.zeros(len(items), frames, dtype=torch.long)
    for row, dur in enumerate(pred_dur):
        index[row, : frame_counts[row]] = torch.repeat_interleave(torch.arange(width), dur)
    index = index.to(device)
    lens = _Lengths(frame_counts.to(device))
    frame_span = lens.span(1, 0, frames)

    def align(x: torch.Tensor) -> torch.Tensor:  # [B, C, T] -> [B, C, frames]
        return frame_span.clear_(x.gather(2, index[:, None].expand(-1, x.shape[1], -1)))

    # Prosody
    shared = _lstm(predictor.shared, align(d.transpose(1, 2)).transpose(1, 2), frame_counts)
    curves = []
    for blocks, proj in (
        (predictor.F0, predictor.F0_proj),
        (predictor.N, predictor.N_proj),
    ):
        x, scale = shared.transpose(1, 2), 1
        for block in blocks:
            x = _style_block(block, x, s, lens, scale)
            scale = x.shape[-1] // frames
        curves.append(lens.span(scale, 0, x.shape[-1]).clear_(proj(x)))
    f0_curve, n_curve = curves

    # Acoustic decoder
    decoder = model.decoder
    asr = align(model.text_encoder(input_ids, token_counts, padding))
    f0, n = decoder.F0_conv(f0_curve), decoder.N_conv(n_curve)
    x = _style_block(decoder.encode, torch.cat([asr, f0, n], 1), decoder_style, lens, 1)
    asr_res = decoder.asr_res(asr)
    for block in decoder.decode:  # only the last block upsamples
        x = torch.cat([x, asr_res, f0, n], 1)
        x = _style_block(block, x, decoder_style, lens, 1)

    audio = _generate(decoder.generator, x, decoder_style, f0_curve[:, 0], lens).cpu()
    samples_per_frame = audio.shape[1] // frames
    return [
        # Cloned so that one segment doesn't keep the whole batch alive.
        (
            audio[i, : frame_counts[i] * samples_per_frame].clone(),
            pred_dur[i, : token_counts[i]],
        )
        for i in range(len(items))
    ]


@dataclass(frozen=True)
class SpeechCall:
    """Arguments of one ``KPipeline`` call."""

    text: str
    voice: Any
    speed: float = 1.0
    split_pattern: str | None = None


def _available_bytes(device: Any) -> "int | None":
    """Return the bytes this process can still allocate on *device*.

    ``mem_get_info`` and ``set_per_process_memory_fraction`` are CUDA driver
    calls that some ROCm and non-CUDA builds do not implement. They must never
    crash the constructor: a failed probe returns None, the caller starts from
    a conservative batch, and the out-of-memory retry shrinks it further.
    """
    try:
        free, total = torch.cuda.mem_get_info(device)
    except Exception:
        logger.debug("VRAM size probe unavailable on %s", device, exc_info=True)
        return None
    # Windows pages VRAM to system RAM when it runs out, which is far slower
    # than a smaller batch. With a limit we get an OutOfMemoryError instead.
    try:
        reserved = torch.cuda.memory_reserved(device)
        limit = 0.9 * (reserved + free)
        torch.cuda.set_per_process_memory_fraction(min(1.0, limit / total), device)
    except Exception:
        logger.debug("VRAM limit unavailable on %s", device, exc_info=True)
    try:
        # Memory cached by an earlier conversion is available to this one.
        reserved = torch.cuda.memory_reserved(device)
        return int(free + reserved - torch.cuda.memory_allocated(device))
    except Exception:
        return int(free)


class BatchedPipeline:
    """Runs many ``KPipeline`` calls as few large batches.

    Text is split by the stock pipeline, so segments are identical to the ones
    it would produce; only the model evaluation is batched.
    """

    def __init__(self, pipeline: Any) -> None:
        self._pipeline = pipeline
        self._model = pipeline.model
        # A pipeline without a model yields the segments without any audio.
        self._splitter = copy.copy(pipeline)
        self._splitter.model = None
        optimize_for_inference(self._model)

        device = self._model.device
        available = _available_bytes(device)
        if available is None:
            self._budget = FALLBACK_BATCH_PHONEMES
        else:
            self._budget = max(
                1, min(MAX_BATCH_PHONEMES, int(0.5 * available / BYTES_PER_PHONEME))
            )
        logger.info("Kokoro batching enabled: up to %d phonemes per batch", self._budget)

    @classmethod
    def create(cls, pipeline: Any) -> BatchedPipeline | None:
        """Wrap *pipeline*, or return None if it can't or shouldn't be batched."""
        model = getattr(pipeline, "model", None)
        if model is None or not supports_batching(model) or model.device.type != "cuda":
            return None
        return cls(pipeline)

    def stream(self, calls: Iterable[SpeechCall]) -> Iterator[tuple[int, Any]]:
        """Yield ``(call index, KPipeline.Result)`` in order.

        *calls* is consumed lazily, about two batches ahead of the output.
        """
        window: list[tuple[int, Any, BatchItem]] = []
        cost = 0.0
        for entry in self._split(calls):
            window.append(entry)
            cost += self._cost(entry[2])
            if cost >= 2 * self._budget:
                yield from self._synthesize(window)
                window, cost = [], 0.0
        yield from self._synthesize(window)

    def _split(self, calls: Iterable[SpeechCall]) -> Iterator[tuple[int, Any, BatchItem]]:
        for index, call in enumerate(calls):
            pack = self._pipeline.load_voice(call.voice)
            for result in self._splitter(
                call.text, voice=call.voice, speed=call.speed, split_pattern=call.split_pattern
            ):
                style = pack[len(result.phonemes) - 1]
                yield index, result, BatchItem(result.phonemes, style, call.speed)

    @staticmethod
    def _cost(item: BatchItem) -> float:
        return (len(item.phonemes) + 2) / item.speed

    def _synthesize(
        self, window: list[tuple[int, Any, BatchItem]]
    ) -> Iterator[tuple[int, Any]]:
        # Longest first: similar lengths share a batch, which minimizes padding.
        order = sorted(range(len(window)), key=lambda i: -self._cost(window[i][2]))
        start = 0
        while start < len(order):
            size = max(1, int(self._budget / self._cost(window[order[start]][2])))
            batch = order[start : start + size]
            start += size
            outputs = self._forward([window[i][2] for i in batch])
            for i, (audio, pred_dur) in zip(batch, outputs):
                result = window[i][1]
                result.output = type(self._model).Output(audio=audio, pred_dur=pred_dur)
                if result.tokens:
                    self._pipeline.join_timestamps(result.tokens, pred_dur)
        for index, result, _ in window:
            yield index, result

    def _forward(self, items: list[BatchItem]) -> list[tuple[torch.Tensor, torch.Tensor]]:
        try:
            return forward_batch(self._model, items)
        except torch.cuda.OutOfMemoryError:
            if len(items) == 1:
                raise
        # Retried outside the except block, whose traceback keeps tensors alive.
        torch.cuda.empty_cache()
        half = len(items) // 2
        self._budget = max(1, self._budget // 2)
        logger.warning("Out of VRAM; reducing batches to %d phonemes", self._budget)
        return self._forward(items[:half]) + self._forward(items[half:])
