"""
Tests for the prompt processor (prompt_processor.py).
"""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tables import Track
from app.models.schemas import PlaylistIntent, SeedSelection
from app.services.prompt_processor import (
    _tracks_to_strings_with_artist_cap,
    build_context_pool,
    build_prompt,
    build_system_prompt,
    build_vector_query,
    extract_keywords,
    parse_intent,
    select_seeds,
)


# ---------------------------------------------------------------------------
# extract_keywords()
# ---------------------------------------------------------------------------

def test_extract_keywords_basic() -> None:
    kws = extract_keywords("chill jazz for a rainy night")
    assert "jazz" in kws
    assert "chill" in kws
    assert "rainy" in kws
    assert "night" in kws
    assert "for" not in kws
    assert "a" not in kws


def test_extract_keywords_deduplicates() -> None:
    kws = extract_keywords("jazz jazz jazz")
    assert kws.count("jazz") == 1


def test_extract_keywords_removes_punctuation() -> None:
    kws = extract_keywords("rock, metal! blues?")
    assert "rock" in kws
    assert "metal" in kws
    assert "blues" in kws


def test_extract_keywords_single_char_removed() -> None:
    kws = extract_keywords("a b c rock")
    assert "rock" in kws
    assert "a" not in kws
    assert "b" not in kws


def test_extract_keywords_empty_string() -> None:
    assert extract_keywords("") == []


def test_extract_keywords_only_stopwords() -> None:
    assert extract_keywords("the and or but for of") == []


# ---------------------------------------------------------------------------
# DB seed helper
# ---------------------------------------------------------------------------

async def _seed_tracks(session: AsyncSession) -> None:
    tracks = [
        Track(rating_key=1, title="Blue in Green", artist="Miles Davis",
              album="Kind of Blue", genre="Jazz", style="Modal Jazz",
              has_sonic_analysis=True, synced_at=datetime.now(timezone.utc)),
        Track(rating_key=2, title="Bohemian Rhapsody", artist="Queen",
              album="A Night at the Opera", genre="Rock, Progressive Rock",
              style=None, has_sonic_analysis=False, synced_at=datetime.now(timezone.utc)),
        Track(rating_key=3, title="So What", artist="Miles Davis",
              album="Kind of Blue", genre="Jazz", style="Cool Jazz",
              has_sonic_analysis=True, synced_at=datetime.now(timezone.utc)),
    ]
    session.add_all(tracks)
    await session.commit()


# ---------------------------------------------------------------------------
# build_vector_query()
# ---------------------------------------------------------------------------

def test_build_vector_query_returns_intent_parts() -> None:
    intent = PlaylistIntent(mood="relaxed", tempo="slow", genre_hint="jazz")
    result = build_vector_query(intent, fallback="play the plex")
    assert result == "relaxed slow jazz"


def test_build_vector_query_partial_intent() -> None:
    intent = PlaylistIntent(mood="", tempo="", genre_hint="hiphop")
    result = build_vector_query(intent, fallback="some prompt")
    assert result == "hiphop"


def test_build_vector_query_empty_intent_returns_none() -> None:
    """Empty intent (all fields blank) returns None, not the raw prompt.

    This prevents non-musical user input like "play the plex" from being
    used as a FAISS vector query, which would produce near-zero scores
    against music-vocabulary embeddings and then fall through to the broken
    keyword-to-artist substring filter.
    """
    intent = PlaylistIntent(mood="", tempo="", genre_hint="")
    result = build_vector_query(intent, fallback="play the plex")
    assert result is None


# ---------------------------------------------------------------------------
# _tracks_to_strings_with_artist_cap()
# ---------------------------------------------------------------------------

def _make_tracks(*specs: tuple) -> list[Track]:
    return [
        Track(rating_key=i, title=title, artist=artist, album=None,
              genre=None, style=None, has_sonic_analysis=False,
              synced_at=datetime.now(timezone.utc))
        for i, (title, artist) in enumerate(specs, start=1)
    ]


def test_artist_cap_limits_per_artist() -> None:
    tracks = _make_tracks(
        ("Song A", "Beatles"), ("Song B", "Beatles"), ("Song C", "Beatles"),
        ("Song D", "Queen"),
    )
    result = _tracks_to_strings_with_artist_cap(tracks, max_per_artist=2, limit=10)
    beatles_count = sum(1 for r in result if "Beatles" in r)
    assert beatles_count == 2  # capped at 2


def test_artist_cap_respects_limit() -> None:
    tracks = _make_tracks(
        ("Song A", "A"), ("Song B", "B"), ("Song C", "C"), ("Song D", "D"),
    )
    result = _tracks_to_strings_with_artist_cap(tracks, max_per_artist=2, limit=2)
    assert len(result) == 2


def test_artist_cap_includes_album() -> None:
    tracks = [Track(rating_key=1, title="Song", artist="Artist", album="Album",
                    genre=None, style=None, has_sonic_analysis=False,
                    synced_at=datetime.now(timezone.utc))]
    result = _tracks_to_strings_with_artist_cap(tracks)
    assert "[Album]" in result[0]


# ---------------------------------------------------------------------------
# build_context_pool()
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_build_context_pool_all_artists_present(db_session: AsyncSession) -> None:
    """All artists appear regardless of search_terms (no keyword→artist filter)."""
    await _seed_tracks(db_session)
    pool = await build_context_pool(db_session, ["davis"])
    assert "Miles Davis" in pool["artists"]
    assert "Queen" in pool["artists"]


@pytest.mark.asyncio
async def test_build_context_pool_matching_genres(db_session: AsyncSession) -> None:
    await _seed_tracks(db_session)
    pool = await build_context_pool(db_session, ["jazz"])
    assert "Jazz" in pool["genres"]


@pytest.mark.asyncio
async def test_build_context_pool_null_intent_uses_random_sample(
    db_session: AsyncSession,
) -> None:
    """vector_query=None triggers the null-intent random-sample path."""
    await _seed_tracks(db_session)
    pool = await build_context_pool(db_session, [], vector_query=None)
    assert len(pool["sample_tracks"]) > 0


@pytest.mark.asyncio
async def test_build_context_pool_sample_tracks_no_artist_overflow(
    db_session: AsyncSession,
) -> None:
    """sample_tracks never has more than 2 entries for the same artist."""
    await _seed_tracks(db_session)
    pool = await build_context_pool(db_session, ["jazz"])
    counts: dict[str, int] = {}
    for entry in pool["sample_tracks"]:
        # entry format: "Title — Artist [Album]"
        artist = entry.split(" — ", 1)[1].split(" [")[0]
        counts[artist] = counts.get(artist, 0) + 1
    assert all(c <= 2 for c in counts.values())


@pytest.mark.asyncio
async def test_build_context_pool_falls_back_all_artists(db_session: AsyncSession) -> None:
    await _seed_tracks(db_session)
    pool = await build_context_pool(db_session, ["zzznomatch"])
    assert "Miles Davis" in pool["artists"]
    assert "Queen" in pool["artists"]


@pytest.mark.asyncio
async def test_build_context_pool_empty_keywords_null_intent(db_session: AsyncSession) -> None:
    await _seed_tracks(db_session)
    pool = await build_context_pool(db_session, [])
    assert len(pool["artists"]) > 0


@pytest.mark.asyncio
async def test_build_context_pool_keyword_artist_not_filtered_by_user_words(
    db_session: AsyncSession,
) -> None:
    """'play' and 'plex' as keywords must NOT filter artists to 'Coldplay'-only.

    This is the original bug: user input 'play the plex' extracted keywords
    ['play', 'plex'], which were substring-matched against artist names,
    returning only artists whose names contained 'play'.
    """
    await _seed_tracks(db_session)
    pool = await build_context_pool(db_session, ["play", "plex"])
    # All artists should appear, not just ones containing "play"
    assert "Miles Davis" in pool["artists"]
    assert "Queen" in pool["artists"]


async def test_build_context_pool_blends_explicit_holiday_tracks(
    db_session: AsyncSession,
) -> None:
    """Explicit holiday keywords (e.g. 'christmas') must blend holiday tracks even when vector search returns jazz."""
    from unittest.mock import patch
    from app.models.tables import Track

    db_session.add_all([
        Track(rating_key=101, title="So What", artist="Miles Davis", album="Kind of Blue", genre="Jazz"),
        Track(rating_key=102, title="Blue in Green", artist="Miles Davis", album="Kind of Blue", genre="Jazz"),
        Track(rating_key=103, title="Take Five", artist="Dave Brubeck", album="Time Out", genre="Jazz"),
        Track(rating_key=104, title="Autumn Leaves", artist="Bill Evans", album="Portrait in Jazz", genre="Jazz"),
        Track(rating_key=105, title="My Favorite Things", artist="John Coltrane", album="My Favorite Things", genre="Jazz"),
        Track(rating_key=201, title="White Christmas", artist="Bing Crosby", album="White Christmas", genre="Holiday"),
        Track(rating_key=202, title="Christmas Time Is Here", artist="Vince Guaraldi Trio", album="A Charlie Brown Christmas", genre="Christmas Music"),
    ])
    await db_session.commit()

    with patch(
        "app.services.prompt_processor.search_vector_index",
        return_value=[101, 102, 103, 104, 105],
    ):
        pool = await build_context_pool(
            db_session,
            search_terms=["christmas", "sunday", "morning", "jazz"],
            vector_query="relaxed slow jazz",
            genre_hint="jazz",
        )

    samples_joined = " | ".join(pool["sample_tracks"])
    assert "White Christmas" in samples_joined or "Christmas Time Is Here" in samples_joined
    assert "So What" in samples_joined or "Take Five" in samples_joined


# ---------------------------------------------------------------------------
# build_system_prompt()
# ---------------------------------------------------------------------------

def test_build_system_prompt_contains_track_count() -> None:
    ctx = {"artists": ["Miles Davis"], "genres": ["Jazz"], "sample_tracks": []}
    prompt = build_system_prompt(ctx, track_count=20)
    assert "20" in prompt


def test_build_system_prompt_contains_artists() -> None:
    ctx = {"artists": ["Miles Davis", "Queen"], "genres": ["Jazz"], "sample_tracks": []}
    prompt = build_system_prompt(ctx, track_count=10)
    assert "Miles Davis" in prompt
    assert "Queen" in prompt


def test_build_system_prompt_contains_schema() -> None:
    ctx = {"artists": [], "genres": [], "sample_tracks": []}
    prompt = build_system_prompt(ctx, track_count=5)
    assert "tracks" in prompt
    assert "description" in prompt


def test_build_system_prompt_empty_context() -> None:
    ctx = {"artists": [], "genres": [], "sample_tracks": []}
    prompt = build_system_prompt(ctx, track_count=10)
    assert "(none found)" in prompt


def test_build_system_prompt_sample_tracks_at_end() -> None:
    """Sample tracks must appear after the Instructions block (not in the middle).

    Per Liu et al. 2023 'Lost in the Middle': LLMs attend best to context
    at the beginning and end of the prompt. Placing sample_tracks near the
    end puts them in the recency-favored position.
    """
    ctx = {
        "artists": ["Miles Davis"],
        "genres": ["Jazz"],
        "sample_tracks": ["Blue in Green — Miles Davis [Kind of Blue]"],
    }
    prompt = build_system_prompt(ctx, track_count=5)
    instructions_pos = prompt.find("## Instructions")
    sample_tracks_pos = prompt.find("## Sample Tracks")
    assert instructions_pos != -1
    assert sample_tracks_pos != -1
    assert sample_tracks_pos > instructions_pos, (
        "sample_tracks section must appear AFTER ## Instructions (recency position)"
    )


def test_build_system_prompt_has_per_artist_cap() -> None:
    """System prompt must include explicit 'no more than 2 tracks by the same artist'."""
    ctx = {"artists": [], "genres": [], "sample_tracks": []}
    prompt = build_system_prompt(ctx, track_count=10)
    assert "2 tracks by the same artist" in prompt


# ---------------------------------------------------------------------------
# build_prompt() — full pipeline
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_build_prompt_returns_tuple(db_session: AsyncSession) -> None:
    await _seed_tracks(db_session)
    system_prompt, user_message = await build_prompt(
        db_session, "mellow jazz", search_terms=["jazz", "mellow"], track_count=10
    )
    assert isinstance(system_prompt, str)
    assert isinstance(user_message, str)
    assert len(system_prompt) > 100


@pytest.mark.asyncio
async def test_build_prompt_user_message_contains_prompt(db_session: AsyncSession) -> None:
    await _seed_tracks(db_session)
    _, user_message = await build_prompt(
        db_session, "chill rainy jazz", search_terms=["jazz", "chill"], track_count=5
    )
    assert "chill rainy jazz" in user_message


# ---------------------------------------------------------------------------
# Phase 5: parse_intent() — structured intent extraction
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_parse_intent_returns_valid_intent() -> None:
    """Test parse_intent returns a valid PlaylistIntent with required fields."""
    with patch("app.services.prompt_processor.llm") as mock_llm:
        mock_llm.generate_structured = AsyncMock(return_value={
            "mood": "relaxed", "tempo": "slow", "genre_hint": "jazz",
            "tone": "", "formality": "", "exclude": [],
        })

        intent = await parse_intent("chill Sunday morning")

        assert isinstance(intent, PlaylistIntent)
        assert intent.mood == "relaxed"
        assert intent.tempo == "slow"
        assert intent.genre_hint == "jazz"
        assert intent.exclude == []


@pytest.mark.asyncio
async def test_parse_intent_with_exclude_list() -> None:
    """Test parse_intent correctly parses exclude list."""
    with patch("app.services.prompt_processor.llm") as mock_llm:
        mock_llm.generate_structured = AsyncMock(return_value={
            "mood": "happy", "tempo": "fast", "genre_hint": "",
            "tone": "", "formality": "", "exclude": ["christmas", "sad"],
        })

        intent = await parse_intent("upbeat party songs, but no sad stuff")

        assert "christmas" in intent.exclude
        assert "sad" in intent.exclude


@pytest.mark.asyncio
async def test_parse_intent_graceful_failure() -> None:
    """Test parse_intent raises RuntimeError on LLM failure."""
    with patch("app.services.prompt_processor.llm") as mock_llm:
        mock_llm.generate_structured = AsyncMock(
            side_effect=Exception("LLM unreachable")
        )

        with pytest.raises(RuntimeError):
            await parse_intent("any prompt")


# ---------------------------------------------------------------------------
# Phase 5: select_seeds() — seed selection
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_select_seeds_returns_valid_tracks() -> None:
    """Test select_seeds returns Track objects from candidates."""
    tracks = [
        Track(rating_key=1, title="Blue in Green", artist="Miles Davis", genre="Jazz"),
        Track(rating_key=2, title="Bohemian Rhapsody", artist="Queen", genre="Rock"),
        Track(rating_key=3, title="So What", artist="Miles Davis", genre="Jazz"),
    ]

    intent = PlaylistIntent(mood="relaxed", tempo="slow", genre_hint="jazz", exclude=[])

    with patch("app.services.prompt_processor.llm") as mock_llm:
        # genre-matched jazz tracks are reordered first; indices [1, 2] select them
        mock_llm.generate_structured = AsyncMock(return_value={"indices": [1, 2]})

        selected = await select_seeds(intent, tracks)

        assert len(selected) == 2
        assert selected[0].title == "Blue in Green"
        assert selected[1].title == "So What"


@pytest.mark.asyncio
async def test_select_seeds_respects_exclude_list() -> None:
    """Test select_seeds filters candidates by exclude list."""
    tracks = [
        Track(rating_key=1, title="Blue in Green", artist="Miles Davis", genre="Jazz", style="Modal Jazz"),
        Track(rating_key=2, title="Bohemian Rhapsody", artist="Queen", genre="Rock, Christmas"),
        Track(rating_key=3, title="So What", artist="Miles Davis", genre="Jazz"),
    ]

    intent = PlaylistIntent(mood="happy", tempo="medium", genre_hint="jazz", exclude=["christmas"])

    with patch("app.services.prompt_processor.llm") as mock_llm:
        # Bohemian excluded; filtered list has jazz tracks first, then nothing else
        mock_llm.generate_structured = AsyncMock(return_value={"indices": [1, 2]})

        selected = await select_seeds(intent, tracks)
        
        # Verify no "christmas" tracks selected
        for track in selected:
            assert "christmas" not in (track.genre or "").lower()


@pytest.mark.asyncio
async def test_select_seeds_fallback_to_top_2() -> None:
    """Test select_seeds returns top 2 on parsing failure."""
    tracks = [
        Track(rating_key=1, title="Track1", artist="Artist1", genre="Jazz"),
        Track(rating_key=2, title="Track2", artist="Artist2", genre="Jazz"),
        Track(rating_key=3, title="Track3", artist="Artist3", genre="Jazz"),
    ]

    intent = PlaylistIntent(mood="relaxed", tempo="slow", genre_hint="", exclude=[])

    with patch("app.services.prompt_processor.llm") as mock_llm:
        mock_llm.generate_structured = AsyncMock(
            side_effect=Exception("invalid JSON")
        )

        selected = await select_seeds(intent, tracks)

        # Should fallback to top 2
        assert len(selected) == 2
        assert selected[0].title == "Track1"
        assert selected[1].title == "Track2"

