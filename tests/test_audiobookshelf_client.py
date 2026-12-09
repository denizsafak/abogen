from __future__ import annotations

import json

import httpx

from abogen.integrations.audiobookshelf import (
    AudiobookshelfClient,
    AudiobookshelfConfig,
)


def test_upload_fields_include_series_sequence(tmp_path):
    audio_path = tmp_path / "book.mp3"
    audio_path.write_bytes(b"audio")

    config = AudiobookshelfConfig(
        base_url="https://example.test",
        api_token="token",
        library_id="library-id",
        folder_id="folder-id",
    )
    client = AudiobookshelfClient(config)

    client._folder_cache = ("folder-id", "Folder", "Library")

    metadata = {
        "title": "Example Title",
        "seriesName": "Example Saga",
        "seriesSequence": "7",
    }

    fields = client._build_upload_fields(audio_path, metadata, chapters=None)

    assert fields["series"] == "Example Saga"
    assert fields["seriesSequence"] == "7"

    assert "metadata" in fields
    payload = json.loads(fields["metadata"])
    assert payload["seriesSequence"] == "7"


def test_upload_fields_normalize_alternate_sequence_keys(tmp_path):
    audio_path = tmp_path / "book.mp3"
    audio_path.write_bytes(b"audio")

    config = AudiobookshelfConfig(
        base_url="https://example.test",
        api_token="token",
        library_id="library-id",
        folder_id="folder-id",
    )
    client = AudiobookshelfClient(config)
    client._folder_cache = ("folder-id", "Folder", "Library")

    metadata = {
        "title": "Example Title",
        "seriesName": "Example Saga",
        "series_index": "Book 3",
    }

    fields = client._build_upload_fields(audio_path, metadata, chapters=None)

    assert fields["series"] == "Example Saga"
    assert fields["seriesSequence"] == "3"


def test_upload_fields_preserve_decimal_sequence(tmp_path):
    audio_path = tmp_path / "book.mp3"
    audio_path.write_bytes(b"audio")

    config = AudiobookshelfConfig(
        base_url="https://example.test",
        api_token="token",
        library_id="library-id",
        folder_id="folder-id",
    )
    client = AudiobookshelfClient(config)
    client._folder_cache = ("folder-id", "Folder", "Library")

    metadata = {
        "title": "Example Title",
        "seriesName": "Example Saga",
        "seriesSequence": "0.5",
    }

    fields = client._build_upload_fields(audio_path, metadata, chapters=None)

    assert fields["seriesSequence"] == "0.5"


def _lookup_client(handler) -> AudiobookshelfClient:
    config = AudiobookshelfConfig(
        base_url="https://example.test",
        api_token="token",
        library_id="library-id",
    )
    client = AudiobookshelfClient(config)
    client._open_client = lambda: httpx.Client(  # type: ignore[method-assign]
        base_url="https://example.test/",
        transport=httpx.MockTransport(handler),
    )
    return client


def test_find_existing_items_matches_normalized_title():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {"id": "item-1", "title": "  Example   TITLE "},
                    {"id": "item-2", "title": "Another Book"},
                ]
            },
        )

    matches = _lookup_client(handler).find_existing_items("Example Title")

    assert [item["id"] for item in matches] == ["item-1"]


def test_find_existing_items_without_matches_returns_empty_list():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": [{"id": "item-2", "title": "Another Book"}]})

    assert _lookup_client(handler).find_existing_items("Example Title") == []
