"""
Tests for the Ollama client (ollama_client.py).
All tests mock llm.generate_structured (the unified LLM gateway used by ollama_client).
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.schemas import PlaylistResponse, SuggestedTrack
from app.services.ollama_client import OllamaError, _deduplicate_tracks, generate_playlist


def _make_playlist_response(track_count: int, prefix: str = "Track") -> PlaylistResponse:
    return PlaylistResponse(
        name="Test Playlist",
        description="A great playlist.",
        tracks=[
            SuggestedTrack(title=f"{prefix} {i}", artist=f"Artist {i}", reasoning="Good.")
            for i in range(track_count)
        ],
    )


def _playlist_dict(track_count: int, prefix: str = "Track") -> dict:
    """Return a playlist as a raw dict (what llm.generate_structured returns)."""
    return _make_playlist_response(track_count, prefix).model_dump()


# ---------------------------------------------------------------------------
# _deduplicate_tracks()
# ---------------------------------------------------------------------------

def test_deduplicate_removes_exact_duplicates() -> None:
    tracks = [
        SuggestedTrack(title="Song A", artist="Artist", reasoning="R"),
        SuggestedTrack(title="Song A", artist="Artist", reasoning="R"),
    ]
    assert len(_deduplicate_tracks(tracks)) == 1


def test_deduplicate_case_insensitive() -> None:
    tracks = [
        SuggestedTrack(title="Song A", artist="artist", reasoning="R"),
        SuggestedTrack(title="song a", artist="ARTIST", reasoning="R"),
    ]
    assert len(_deduplicate_tracks(tracks)) == 1


def test_deduplicate_keeps_distinct_tracks() -> None:
    tracks = [
        SuggestedTrack(title="Song A", artist="Artist", reasoning="R"),
        SuggestedTrack(title="Song B", artist="Artist", reasoning="R"),
    ]
    assert len(_deduplicate_tracks(tracks)) == 2


# ---------------------------------------------------------------------------
# generate_playlist() success path
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_generate_playlist_success() -> None:
    with patch("app.services.ollama_client.llm") as mock_llm:
        mock_llm.generate_structured = AsyncMock(return_value=_playlist_dict(5))
        result = await generate_playlist("sys", "user", 5)

    assert isinstance(result, PlaylistResponse)
    assert len(result.tracks) == 5


@pytest.mark.asyncio
async def test_generate_playlist_trims_to_track_count() -> None:
    with patch("app.services.ollama_client.llm") as mock_llm:
        mock_llm.generate_structured = AsyncMock(return_value=_playlist_dict(10))
        result = await generate_playlist("sys", "user", 5)

    assert len(result.tracks) == 5


# ---------------------------------------------------------------------------
# Error handling — OllamaError raised on LLM failure
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_generate_playlist_raises_on_llm_error() -> None:
    """Any LLM failure raises OllamaError immediately (no retry for errors)."""
    with patch("app.services.ollama_client.llm") as mock_llm:
        mock_llm.generate_structured = AsyncMock(
            side_effect=RuntimeError("LLM unreachable")
        )
        with pytest.raises(OllamaError):
            await generate_playlist("sys", "user", 5)


@pytest.mark.asyncio
async def test_generate_playlist_raises_after_max_json_errors() -> None:
    """Repeated LLM failures exhaust retries and raise OllamaError."""
    with patch("app.services.ollama_client.llm") as mock_llm:
        mock_llm.generate_structured = AsyncMock(
            side_effect=RuntimeError("invalid JSON")
        )
        with pytest.raises(OllamaError):
            await generate_playlist("sys", "user", 5)


@pytest.mark.asyncio
async def test_generate_playlist_raises_on_connection_error() -> None:
    with patch("app.services.ollama_client.llm") as mock_llm:
        mock_llm.generate_structured = AsyncMock(
            side_effect=ConnectionRefusedError("refused")
        )
        with pytest.raises(OllamaError):
            await generate_playlist("sys", "user", 5)


# ---------------------------------------------------------------------------
# Under-count retry
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_generate_playlist_retries_on_under_count() -> None:
    short = _playlist_dict(2)   # fewer than requested 5
    extra = _playlist_dict(5, prefix="Extra")   # supplement
    with patch("app.services.ollama_client.llm") as mock_llm:
        mock_llm.generate_structured = AsyncMock(side_effect=[short, extra])
        result = await generate_playlist("sys", "user", 5)

    assert len(result.tracks) == 5
    assert mock_llm.generate_structured.call_count == 2


# ---------------------------------------------------------------------------
# Deduplication across retries
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_generate_playlist_deduplicates_across_retries() -> None:
    """All attempts return the same 3 tracks — dedup keeps only 3, best-effort."""
    same = _playlist_dict(3)
    with patch("app.services.ollama_client.llm") as mock_llm:
        mock_llm.generate_structured = AsyncMock(side_effect=[same, same, same])
        result = await generate_playlist("sys", "user", 5)

    assert len(result.tracks) <= 3
    assert mock_llm.generate_structured.call_count >= 2
