"""
Prompt processor — NLP keyword extraction and LLM system-prompt builder.

Pipeline:
  1. Pass user prompt to LLM to extract smart search terms (genres, moods, artists).
  2. Query the local SQLite cache for matching artists, genres, and tracks using those terms.
  3. Build a structured system prompt instructing the LLM to select
     tracks exclusively from the user's library.
"""

from __future__ import annotations

import json
import logging
import random
import re
from datetime import datetime
from typing import Callable, Optional, Sequence

from ollama import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.schemas import PlaylistIntent, PlaylistResponse, SeedSelection
from app.models.tables import Track
from app.services.llm_gateway import llm
from app.services.library_search import (
    get_distinct_artists,
    get_distinct_genres,
    get_artists_by_genres,
    get_random_sample_tracks,
    search_tracks_by_keywords,
)
from app.services.vector_index import search_vector_index
from app.trace import get_trace_id

logger = logging.getLogger(__name__)

MAX_CONTEXT_ITEMS = 40

_HOLIDAY_KEYWORDS = frozenset({
    "christmas", "xmas", "holiday", "holidays", "hanukkah",
    "kwanzaa", "halloween", "thanksgiving", "valentine", "valentines", "easter",
})

# Stopwords for keyword extraction
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from",
    "has", "he", "in", "is", "it", "of", "on", "or", "that", "the",
    "to", "was", "will", "with", "you", "your", "me", "my", "what",
    "when", "where", "which", "who", "why", "how", "but", "if", "so",
}

# ---------------------------------------------------------------------------
# Phase 5: Keyword extraction (missing implementation)
# ---------------------------------------------------------------------------


def extract_keywords(text: str) -> list[str]:
    """Extract meaningful keywords from text by tokenizing and filtering.

    Tokenizes on whitespace and punctuation, removes stopwords and single chars,
    and deduplicates results. Returns lowercased, alphanumeric-only terms.

    Args:
        text: Input string to extract keywords from.

    Returns:
        List of cleaned, lowercase keyword strings.
    """
    logger.info("KEYWORDS | INPUT: %r", text)
    
    # Tokenize: split on whitespace and punctuation
    tokens = re.findall(r"\b\w+\b", text.lower())

    # Filter: remove stopwords, single chars, and deduplicate
    keywords = []
    seen = set()
    for token in tokens:
        if token not in _STOPWORDS and len(token) > 1 and token not in seen:
            keywords.append(token)
            seen.add(token)

    logger.info("KEYWORDS | EXTRACTED: %s", keywords)
    return keywords


# ---------------------------------------------------------------------------
# Phase 5: Intent parsing (structured semantic extraction)
# ---------------------------------------------------------------------------

_INTENT_PARSER_PROMPT = """\
Analyze the user's music playlist request and extract a structured intent.

Return a JSON object with:
- mood: Emotional vibe (e.g., "relaxed", "energetic", "melancholic", "focused", "happy"). Use BOTH explicit mentions AND contextual signals (see rules below).
- tempo: Tempo preference (e.g., "slow", "medium", "fast"). Use BOTH explicit mentions AND contextual signals.
- genre_hint: Optional primary genre (e.g., "jazz", "rock", "hiphop", "ambient", "electronic"). If user mentions ANY music genre/style, extract it here. Leave empty if no genre requested.
- tone: Attitude/tone from language and word choice. Detect:
  * "playful" - casual slang ("yo", "gimme", "hook me up"), lowercase, exclamation marks, fun vibes
  * "serious" - formal language ("I need", "please", "I'd like"), proper grammar
  * "demanding" - imperative/urgent ("PLAY", "GIVE ME", all-caps, commanding)
  * "casual" - conversational, relaxed phrasing
  Leave EMPTY if neutral/unclear.
- formality: Formality level:
  * "slang" - uses colloquial/slang terms ("yo", "gimme", "dude")
  * "formal" - uses polite, proper language ("please", "would you", "I would like")
  * "casual" - conversational, everyday speech
  Leave EMPTY if neutral.
- exclude: List of terms to exclude ONLY if the user explicitly asks to avoid/exclude them (e.g., "no christmas", "avoid sad songs"). NEVER put requested genres, moods, or themes in exclude.

CRITICAL RULES:
1. GENRE DETECTION: If user says "hiphop", "hip-hop", "rap", "r&b", "trap", "jazz", "rock", "pop", "metal", "indie", "electronic", "ambient", "lo-fi", etc., extract it as genre_hint.
2. TWO-TIER MOOD/TEMPO DETECTION:
   Tier 1 — EXPLICIT: Direct musical words ("relaxed", "energetic", "slow", "fast") → map directly.
   Tier 2 — CONTEXTUAL: Infer from activity, theme, or setting signals when no explicit words present:
   * Activity signals: "while I read/study/work/focus" → mood: "focused", tempo: "slow"
   * Activity signals: "while I exercise/run/workout" → mood: "energetic", tempo: "fast"
   * Activity signals: "while I sleep/fall asleep/wind down" → mood: "calm", tempo: "slow"
   * Activity signals: "while I cook/clean/do chores" → mood: "upbeat", tempo: "medium"
   * Activity signals: "while I drive/commute/road trip" → mood: "energetic", tempo: "medium"
   * Activity signals: "party/celebration/dancing" → mood: "energetic", tempo: "fast"
   * Thematic signals: "book/article about AI/technology/future/science" → genre_hint: "electronic" if no genre given, mood: "contemplative"
   * Thematic signals: "nature/outdoors/hiking" → mood: "relaxed"
   * Thematic signals: "meditation/yoga/mindfulness" → mood: "calm", genre_hint: "ambient" if no genre given
   * Setting signals: "saturday/sunday afternoon" → mood: "relaxed" if no other mood signal
   * Setting signals: "late night/midnight" → mood: "mellow"
   * Setting signals: "morning/waking up" → mood: "upbeat"
3. TONE DETECTION: Analyze word choice, punctuation, capitalization, and phrasing to detect attitude.
4. If user asks to avoid something (e.g., "no sad songs", "no christmas"), populate exclude.
5. Return ONLY valid JSON conforming to the schema.

Examples:
- "yo play me some true hiphop" → {{"mood": "", "tempo": "", "genre_hint": "hiphop", "tone": "playful", "formality": "slang", "exclude": []}}
- "I need classical music for focus" → {{"mood": "focused", "tempo": "slow", "genre_hint": "classical", "tone": "serious", "formality": "formal", "exclude": []}}
- "relaxed jazz afternoon" → {{"mood": "relaxed", "tempo": "", "genre_hint": "jazz", "tone": "", "formality": "", "exclude": []}}
- "GIMME METAL NOW" → {{"mood": "", "tempo": "fast", "genre_hint": "metal", "tone": "demanding", "formality": "slang", "exclude": []}}
- "upbeat pop no sad stuff" → {{"mood": "upbeat", "tempo": "", "genre_hint": "pop", "tone": "casual", "formality": "", "exclude": ["sad"]}}
- "music to listen to while I read a book about AI and the future" → {{"mood": "focused", "tempo": "slow", "genre_hint": "electronic", "tone": "casual", "formality": "casual", "exclude": []}}
- "something to put on for a saturday afternoon" → {{"mood": "relaxed", "tempo": "", "genre_hint": "", "tone": "casual", "formality": "casual", "exclude": []}}
- "playlist for my morning run" → {{"mood": "energetic", "tempo": "fast", "genre_hint": "", "tone": "casual", "formality": "casual", "exclude": []}}
- "wind down music before bed" → {{"mood": "calm", "tempo": "slow", "genre_hint": "ambient", "tone": "", "formality": "", "exclude": []}}

User Request: "{user_prompt}"
"""


async def parse_intent(user_prompt: str) -> PlaylistIntent:
    """Extract structured intent from user prompt via Ollama (Gemma).

    Calls the LLM to parse mood, tempo, genre hints, and exclusions from the
    natural language request, returning a structured PlaylistIntent for vector
    search and seed selection.

    Args:
        user_prompt: Natural-language playlist request.

    Returns:
        PlaylistIntent with mood, tempo, genre_hint, exclude fields.

    Raises:
        RuntimeError: If LLM is unreachable or response is invalid JSON.
    """
    schema = PlaylistIntent.model_json_schema()
    prompt_text = _INTENT_PARSER_PROMPT.format(user_prompt=user_prompt)

    try:
        data = await llm.generate_structured(
            system_prompt="",
            user_prompt=prompt_text,
            schema=schema
        )
        intent = PlaylistIntent.model_validate(data)
        if intent.exclude:
            prompt_lower = user_prompt.lower()
            negation_re = re.compile(
                r"\b(?:no|not|without|avoid|except|exclude|skip|hate|don't|dont|never)\b"
            )
            filtered_exclude: list[str] = []
            for term in intent.exclude:
                term_lower = term.lower().strip()
                if not term_lower:
                    continue
                # If the term appears in the prompt, only keep it as an exclusion
                # when a negation word precedes it in the same clause.
                idx = prompt_lower.find(term_lower)
                if idx != -1:
                    preceding = prompt_lower[max(0, idx - 30):idx]
                    if not negation_re.search(preceding):
                        logger.warning(
                            "INTENT | Dropping hallucinated exclusion %r (no negation in %r)",
                            term,
                            user_prompt,
                        )
                        continue
                filtered_exclude.append(term)
            intent.exclude = filtered_exclude
    except Exception as exc:
        logger.error(f"Failed to parse intent: {exc}")
        raise RuntimeError(f"Intent parsing failed: {exc}") from exc

    logger.info(f"Parsed intent: mood={intent.mood}, tempo={intent.tempo}, exclude={intent.exclude}")
    return intent


def build_vector_query(intent: PlaylistIntent, fallback: str) -> str | None:
    """Build a musical vocabulary query string for vector search from extracted intent.

    Combines non-empty intent fields (mood, tempo, genre_hint) into a short phrase
    aligned with the vocabulary used in vector index track descriptions
    (e.g. "Genre: Ambient | Mood: Contemplative").

    Returns None when all intent fields are empty — the caller should treat this
    as a "null intent" signal and use random sampling instead of vector search.
    Passing a raw non-musical prompt (e.g. "play the plex") as a FAISS query
    produces near-zero scores against music-vocabulary embeddings and then
    falls through to broken keyword-to-artist substring matching.

    Args:
        intent:   Extracted PlaylistIntent from parse_intent().
        fallback: Unused — kept for API compatibility.

    Returns:
        A short musical term string suitable for FAISS vector search, or None.
    """
    parts = [p for p in [intent.mood, intent.tempo, intent.genre_hint] if p]
    if parts:
        query = " ".join(parts)
        logger.info("VECTOR_QUERY | built from intent fields: %r", query)
        return query
    logger.info("VECTOR_QUERY | all intent fields empty — returning None (null-intent path)")
    return None


# ---------------------------------------------------------------------------
# Phase 5: Seed selection (pick best candidates for sonic expansion)
# ---------------------------------------------------------------------------

_SEED_SELECTOR_PROMPT = """\
Given a list of candidate tracks and a musical vibe, select the 2-3 BEST tracks
to use as seeds for semantic expansion. These will be passed to Plex's sonic engine
for finding similar tracks.

CRITERIA:
- Vibe: {mood} mood, {tempo} tempo, {genre_hint} genre
- Best fits the mood and tempo described above.
- Diverse enough to avoid repetitive expansion.

Candidates:
{candidates_list}

Return a JSON object with "indices" = [1-based positions of selected tracks].
Example: {{"indices": [2, 5]}}
"""


async def select_seeds(
    intent: PlaylistIntent,
    candidates: list[Track],
    on_event: Optional[Callable] = None,
) -> list[Track]:
    """Ask Gemma to pick the 2–3 best sonic seeds from candidate tracks.

    Filters candidates by exclude list and optional genre_hint, then sends 
    remaining candidates to Ollama for semantic selection based on mood/tempo/genre_hint.

    Args:
        intent:      Extracted PlaylistIntent (mood, tempo, genre, exclude).
        candidates:  Full list of candidate Track objects from vector search.
        on_event:    Optional callback for streaming events.

    Returns:
        List of 2–3 Track objects selected as sonic seeds.
    """
    # Filter by exclude list, and reorder by genre_hint match
    excluded_tracks = []
    genre_matched = []
    other_tracks = []
    
    for track in candidates:
        skip = False
        
        # Check exclude list
        for exclude_term in intent.exclude:
            exclude_lower = exclude_term.lower()
            if (exclude_lower in (track.genre or "").lower() or
                exclude_lower in (track.style or "").lower() or
                exclude_lower in track.title.lower() or
                exclude_lower in track.artist.lower()):
                skip = True
                break
        
        if skip:
            excluded_tracks.append(track)
            continue
        
        # Categorize by genre match: genre-matched tracks first (better for selection)
        if intent.genre_hint:
            genre_hint_lower = intent.genre_hint.lower()
            track_genre = (track.genre or "").lower()
            track_style = (track.style or "").lower()
            # Check if track's genre/style contains the hint
            if (genre_hint_lower in track_genre or 
                genre_hint_lower in track_style or
                track_genre.find(genre_hint_lower) != -1):
                genre_matched.append(track)
            else:
                other_tracks.append(track)
        else:
            other_tracks.append(track)
    
    # Reorder: genre-matched first, then others
    filtered_candidates = genre_matched + other_tracks

    if not filtered_candidates:
        # Fallback: if genre filtering was too strict, relax it
        if intent.genre_hint:
            logger.warning(
                f"No candidates matched genre_hint '{intent.genre_hint}'; "
                "relaxing filter to use top 2 from all candidates."
            )
        else:
            logger.warning("All candidates filtered by exclude list; using top 2 anyway.")
        return candidates[:2]

    # Build candidate list string
    candidates_list = "\n".join([
        f"{i}. {t.title} — {t.artist} ({t.genre or 'Unknown'})"
        for i, t in enumerate(filtered_candidates, start=1)
    ])

    # When genre_hint is present, prioritize it in the seed selection prompt
    genre_emphasis = ""
    if intent.genre_hint and genre_matched:
        genre_emphasis = f"\n⭐ NOTE: Prefer tracks from the top of the list (genre-matched to {intent.genre_hint}) if possible."
    
    prompt_text = _SEED_SELECTOR_PROMPT.format(
        mood=intent.mood or "(any mood)",
        tempo=intent.tempo or "(any tempo)",
        genre_hint=intent.genre_hint or "(any)",
        candidates_list=candidates_list,
    ) + genre_emphasis

    schema = SeedSelection.model_json_schema()

    try:
        data = await llm.generate_structured(
            system_prompt="",
            user_prompt=prompt_text,
            schema=schema
        )
        selection = SeedSelection.model_validate(data)
        # Map 1-based indices to Track objects
        selected = []
        for idx in selection.indices:
            if 1 <= idx <= len(filtered_candidates):
                selected.append(filtered_candidates[idx - 1])
        if selected:
            logger.info(f"Selected {len(selected)} seeds: {[t.title for t in selected]}")
            return selected
        else:
            logger.warning("Selected indices out of range; using top 2 fallback.")
            return filtered_candidates[:2]
    except Exception as exc:
        logger.error(f"Failed to select seeds: {exc}")
        # Fallback: return top 2
        return filtered_candidates[:2]
    except Exception as exc:
        logger.warning(f"Seed selection parsing failed: {exc}; using fallback.")
        return filtered_candidates[:2]

# ---------------------------------------------------------------------------
# Pass 1: Term Extraction Prompt Builder
# ---------------------------------------------------------------------------

_TERM_EXTRACTOR_PROMPT = """\
Analyze the following music playlist request and extract 3 to 5 single-word search terms (genres, moods, or artists) to query a database. 

CRITICAL INSTRUCTIONS:
- If the user explicitly asks NOT to play a certain type of music, DO NOT include that term. Instead, output terms that represent the OPPOSITE mood.
- Ignore seasonal/holiday terms if they do not match the current time of year.
- Return ONLY a comma-separated list of lowercase words. Do not include any conversational text.

User Request: "{user_prompt}"
"""


def build_term_extraction_prompt(user_prompt: str) -> str:
    """Builds the prompt to ask the LLM for database search terms."""
    return _TERM_EXTRACTOR_PROMPT.format(user_prompt=user_prompt)


# ---------------------------------------------------------------------------
# Context pool helpers
# ---------------------------------------------------------------------------

_MAX_PER_ARTIST_IN_CONTEXT = 2  # Cap to prevent one prolific artist dominating context


def _tracks_to_strings_with_artist_cap(
    tracks: Sequence[Track],
    *,
    max_per_artist: int = _MAX_PER_ARTIST_IN_CONTEXT,
    limit: int = MAX_CONTEXT_ITEMS,
    include_id: bool = False,
) -> list[str]:
    """Convert Track objects to display strings, capping tracks per artist.

    Prevents a single prolific artist from dominating the sample_tracks
    context block (which would bias the LLM toward that artist).

    Args:
        tracks:         Track objects to convert.
        max_per_artist: Maximum tracks to include for any single artist.
        limit:          Maximum total strings to return.
        include_id:     Whether to prefix each entry with [ID:<rating_key>].

    Returns:
        List of formatted "Title — Artist [Album]" strings.
    """
    artist_counts: dict[str, int] = {}
    result: list[str] = []
    for t in tracks:
        if not (t.title and t.title.strip()) or not (t.artist and t.artist.strip()):
            continue
        artist_key = (t.artist or "").lower()
        if artist_counts.get(artist_key, 0) >= max_per_artist:
            continue
        artist_counts[artist_key] = artist_counts.get(artist_key, 0) + 1
        prefix = f"[ID:{t.rating_key}] " if include_id and t.rating_key is not None else ""
        result.append(
            f"{prefix}{t.title} — {t.artist}" + (f" [{t.album}]" if t.album else "")
        )
        if len(result) >= limit:
            break
    return result


# ---------------------------------------------------------------------------
# Context pool builder
# ---------------------------------------------------------------------------


async def build_context_pool(
    session: AsyncSession,
    search_terms: list[str],
    vector_query: str | None = None,
    genre_hint: str | None = None,
    on_event: Optional[Callable] = None,
) -> dict[str, list[str]]:
    """Query the cache and return matching artists, genres, and sample tracks.

    Selection strategy (in priority order):
      1. NULL INTENT (vector_query is None): random library sample via
         get_random_sample_tracks(). Used when all intent fields are empty
         so a non-musical prompt (e.g. "play the plex") doesn't corrupt
         the artist list through substring matching.
      2. VECTOR SEARCH (vector_query provided): semantic FAISS search.
         Falls through to keyword search if fewer than _MIN_VECTOR_RESULTS
         results exceed _MIN_VECTOR_SCORE.
      3. KEYWORD FALLBACK: search_tracks_by_keywords() for sample tracks.
         Artists are NEVER filtered by user keywords — only by genre_hint
         when provided.

    All three paths apply a per-artist cap on sample_tracks (max 2 tracks
    per artist) to prevent a prolific library artist from dominating the
    context window and biasing the LLM's selections.

    If genre_hint is provided, matching genres are boosted to the front of
    the genre list and artists are filtered to those in matching genres.

    Args:
        session:       Async DB session.
        search_terms:  Keyword search terms (used only in fallback path 3).
        vector_query:  Musical query for FAISS (None signals null intent).
        genre_hint:    Optional genre to prioritize (e.g., "hiphop", "jazz").
        on_event:      Optional callback for streaming events.

    Returns:
        Dict with keys "artists", "genres", "sample_tracks".
    """
    logger.info(
        "CONTEXT_POOL | START | search_terms=%s | vector_query=%r | genre_hint=%r",
        search_terms,
        vector_query,
        genre_hint,
    )

    all_artists = await get_distinct_artists(session)  # already shuffled
    all_genres = await get_distinct_genres(session)    # already shuffled

    # Default to a random slice of all artists/genres — overridden below if
    # genre_hint is provided or genre filtering applies
    matching_artists: list[str] = all_artists[:MAX_CONTEXT_ITEMS]
    matching_genres: list[str] = all_genres[:MAX_CONTEXT_ITEMS]

    logger.info("CONTEXT_POOL | Available: %d artists, %d genres", len(all_artists), len(all_genres))

    _MIN_VECTOR_SCORE = 0.25
    _MIN_VECTOR_RESULTS = 5

    sample_tracks: list[str] = []

    # ------------------------------------------------------------------
    # Path 1: NULL INTENT — random library sample
    # ------------------------------------------------------------------
    if vector_query is None:
        random_tracks = await get_random_sample_tracks(
            session, limit=MAX_CONTEXT_ITEMS, max_per_artist=_MAX_PER_ARTIST_IN_CONTEXT
        )
        sample_tracks = _tracks_to_strings_with_artist_cap(
            random_tracks,
            max_per_artist=_MAX_PER_ARTIST_IN_CONTEXT,
            limit=MAX_CONTEXT_ITEMS,
            include_id=True,
        )
        logger.info(
            "CONTEXT_POOL | NULL_INTENT path → %d random tracks (no vector query)",
            len(sample_tracks),
        )

    # ------------------------------------------------------------------
    # Path 2: VECTOR SEARCH
    # ------------------------------------------------------------------
    else:
        try:
            rating_keys = search_vector_index(
                vector_query,
                top_k=MAX_CONTEXT_ITEMS * 3,  # over-fetch for artist-cap filtering
                min_score=_MIN_VECTOR_SCORE,
            )
            if len(rating_keys) >= _MIN_VECTOR_RESULTS:
                result = await session.execute(
                    select(Track).where(Track.rating_key.in_(rating_keys))
                )
                tracks = list(result.scalars().all())
                random.shuffle(tracks)
                sample_tracks = _tracks_to_strings_with_artist_cap(
                    tracks,
                    max_per_artist=_MAX_PER_ARTIST_IN_CONTEXT,
                    limit=MAX_CONTEXT_ITEMS,
                    include_id=True,
                )
                logger.info(
                    "CONTEXT_POOL | VECTOR path → %d tracks for '%s'",
                    len(sample_tracks),
                    vector_query,
                )
            else:
                logger.info(
                    "CONTEXT_POOL | VECTOR path returned only %d results above "
                    "score %.2f for '%s'; falling back to keyword search.",
                    len(rating_keys),
                    _MIN_VECTOR_SCORE,
                    vector_query,
                )
        except Exception as exc:
            logger.warning(
                "CONTEXT_POOL | Vector search failed (%s); falling back to keyword search.",
                exc,
            )

    # ------------------------------------------------------------------
    # Path 3: KEYWORD FALLBACK (no sample_tracks yet)
    # ------------------------------------------------------------------
    if not sample_tracks and search_terms:
        # Over-fetch so the per-artist cap still yields MAX_CONTEXT_ITEMS entries
        tracks = list(
            await search_tracks_by_keywords(
                session, search_terms, limit=MAX_CONTEXT_ITEMS * 4
            )
        )
        random.shuffle(tracks)
        sample_tracks = _tracks_to_strings_with_artist_cap(
            tracks,
            max_per_artist=_MAX_PER_ARTIST_IN_CONTEXT,
            limit=MAX_CONTEXT_ITEMS,
            include_id=True,
        )
        logger.info(
            "CONTEXT_POOL | KEYWORD path → %d tracks for terms %s",
            len(sample_tracks),
            search_terms,
        )

    # ------------------------------------------------------------------
    # Explicit holiday terms: blend matching holiday tracks into sample_tracks
    # ------------------------------------------------------------------
    holiday_terms = [t for t in search_terms if t.lower() in _HOLIDAY_KEYWORDS]
    if holiday_terms:
        holiday_tracks = list(
            await search_tracks_by_keywords(
                session, holiday_terms, limit=MAX_CONTEXT_ITEMS * 2
            )
        )
        random.shuffle(holiday_tracks)
        holiday_samples = _tracks_to_strings_with_artist_cap(
            holiday_tracks,
            max_per_artist=_MAX_PER_ARTIST_IN_CONTEXT,
            limit=MAX_CONTEXT_ITEMS // 2,
            include_id=True,
        )
        if holiday_samples:
            seen: set[str] = set()
            merged: list[str] = []
            # Interleave holiday samples and existing samples so both are well represented
            for idx in range(max(len(holiday_samples), len(sample_tracks))):
                if idx < len(holiday_samples) and holiday_samples[idx] not in seen:
                    seen.add(holiday_samples[idx])
                    merged.append(holiday_samples[idx])
                if idx < len(sample_tracks) and sample_tracks[idx] not in seen:
                    seen.add(sample_tracks[idx])
                    merged.append(sample_tracks[idx])
                if len(merged) >= MAX_CONTEXT_ITEMS:
                    break
            sample_tracks = merged[:MAX_CONTEXT_ITEMS]
            logger.info(
                "CONTEXT_POOL | HOLIDAY blend → %d holiday tracks merged (total %d) for %s",
                len(holiday_samples),
                len(sample_tracks),
                holiday_terms,
            )

    # ------------------------------------------------------------------
    # Genre hint: boost matching genres to front, filter artists by genre
    # ------------------------------------------------------------------
    if genre_hint:
        genre_hint_lower = genre_hint.lower()
        genre_hint_normalized = re.sub(r"[\s\-\(\)]", "", genre_hint_lower)

        matching_genre_for_hint = [
            g for g in all_genres
            if genre_hint_normalized in re.sub(r"[\s\-\(\)]", "", g.lower())
            or genre_hint_lower in g.lower()
        ]
        if matching_genre_for_hint:
            other_genres = [g for g in matching_genres if g not in matching_genre_for_hint]
            matching_genres = (matching_genre_for_hint + other_genres)[:MAX_CONTEXT_ITEMS]
            logger.info(
                "CONTEXT_POOL | Genre hint '%s' → %d matching genres: %s",
                genre_hint,
                len(matching_genre_for_hint),
                matching_genre_for_hint,
            )

            genre_filtered_artists = await get_artists_by_genres(session, matching_genre_for_hint)
            if genre_filtered_artists:
                matching_artists = genre_filtered_artists[:MAX_CONTEXT_ITEMS]
                logger.info(
                    "CONTEXT_POOL | Genre filter → %d artists for %s",
                    len(genre_filtered_artists),
                    matching_genre_for_hint,
                )

    logger.info(
        "CONTEXT_POOL | COMPLETE | artists=%d | genres=%d | samples=%d",
        len(matching_artists),
        len(matching_genres),
        len(sample_tracks),
    )

    return {
        "artists": matching_artists,
        "genres": matching_genres,
        "sample_tracks": sample_tracks,
    }

# ---------------------------------------------------------------------------
# System prompt builder
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT_TEMPLATE = """\
You are an expert music curator for a personal Plex music library.
Your task is to generate a playlist based on the user's request. 
You MUST only suggest tracks that could plausibly exist in the user's library.
Focus on titles and artists that match the context provided below.

## User's Intent & Attitude
Mood: {mood}
Tempo: {tempo}
Genre hint: {genre_hint}
Tone: {tone}
Formality: {formality}
Exclusions: {exclusions}

## Playlist Strategy Based on User's Tone
{tone_strategy}

## Library Context
Artists available in library:
{artists}

Genres available in library:
{genres}

## Instructions
- Select exactly {track_count} tracks from the user's library.
- PRIORITISE selecting tracks directly from "Sample Tracks From Your Library" below. When you select a track from that list, set `rating_key` to its numeric ID (`[ID:...]`) and copy its exact `title` and `artist`.
- If the user requests a mix or blend of themes/genres (e.g., Christmas mixed with Sunday morning jazz), select a balanced mix of tracks from EACH requested theme/genre.
- Match the user's tone and energy in your selections.
- Provide a concise reasoning for each track (1-2 sentences).
- Name the playlist based on the user's request, mood, or genre — NOT the current date or season unless the user explicitly mentioned a season or time of year.
- No more than 2 tracks by the same artist.

## Negative Constraints (CRITICAL)
- DO NOT include holiday-specific music (e.g., Christmas, Halloween, Thanksgiving) UNLESS the user explicitly requests it, or it perfectly matches the current season ({current_season}).
- Respect all terms in the Exclusions list above.
- If the prompt is broad (e.g., "rainy sunday afternoon"), default to universally appropriate tracks and avoid highly niche, depressing, or holiday-themed extremes.

## Sample Tracks From Your Library
The following tracks are confirmed to exist in the library. Prioritise selecting
from this list, then supplement from the artists/genres above if needed.
{sample_tracks}

- Return ONLY a valid JSON object conforming to this schema:
{schema}
"""


def get_current_season() -> str:
    """Helper to determine the current season based on the month."""
    month = datetime.now().month
    if month in [12, 1, 2]:
        return "Winter"
    elif month in [3, 4, 5]:
        return "Spring"
    elif month in [6, 7, 8]:
        return "Summer"
    else:
        return "Autumn/Fall"


def build_system_prompt(
    context_pool: dict[str, list[str]],
    track_count: int,
    intent: PlaylistIntent | None = None,
) -> str:
    """Build the system prompt injected into the LLM conversation.
    
    Args:
        context_pool: Dict with "artists", "genres", "sample_tracks" lists.
        track_count: Number of tracks requested.
        intent: Optional PlaylistIntent with mood, tempo, genre_hint, tone, formality, exclude.
    
    Returns:
        Complete system prompt string ready for the LLM.
    """
    artists_block = (
        "\n".join(f"  - {a}" for a in context_pool["artists"]) or "  (none found)"
    )
    genres_block = (
        "\n".join(f"  - {g}" for g in context_pool["genres"]) or "  (none found)"
    )
    tracks_block = (
        "\n".join(f"  - {t}" for t in context_pool["sample_tracks"])
        or "  (no matching tracks found)"
    )
 
    schema_str = json.dumps(PlaylistResponse.model_json_schema(), indent=2)
    
    # Get current season for holiday-specific music filtering
    current_season = get_current_season()
    
    # Extract intent fields, with defaults if None
    mood = (intent.mood if intent else "") or "any mood"
    tempo = (intent.tempo if intent else "") or "any tempo"
    genre_hint = (intent.genre_hint if intent else "") or "any genre"
    tone = (intent.tone if intent else "") or "neutral"
    formality = (intent.formality if intent else "") or "neutral"
    exclusions = ", ".join(intent.exclude) if intent and intent.exclude else "none"
    
    # Build tone-aware strategy guidance
    tone_strategy = ""
    if intent and intent.tone:
        tone_lower = intent.tone.lower()
        if "playful" in tone_lower:
            tone_strategy = (
                "- The user is asking in a PLAYFUL way. "
                "Favor track variety, unexpected gems, deep cuts, and fun discovery. "
                "Mix popular tracks with interesting hidden gems."
            )
        elif "demanding" in tone_lower:
            tone_strategy = (
                "- The user is asking DEMANDINGLY. "
                "Prioritize iconic, definitive, and chart-topping tracks. "
                "Focus on the most acclaimed/landmark selections in the genre."
            )
        elif "serious" in tone_lower:
            tone_strategy = (
                "- The user is asking SERIOUSLY. "
                "Favor cohesive, high-quality, well-regarded tracks. "
                "Suggest thoughtful, focused selections that create a unified vibe."
            )
        elif "casual" in tone_lower:
            tone_strategy = (
                "- The user is asking CASUALLY. "
                "Favor approachable, fun, and well-known tracks. "
                "Balance familiar hits with some interesting alternatives."
            )
    
    if not tone_strategy:
        tone_strategy = "- Match the user's implied energy and attitude in track selection."

    prompt = _SYSTEM_PROMPT_TEMPLATE.format(
        current_season=current_season,
        mood=mood,
        tempo=tempo,
        genre_hint=genre_hint,
        tone=tone,
        formality=formality,
        exclusions=exclusions,
        tone_strategy=tone_strategy,
        max_items=MAX_CONTEXT_ITEMS,
        artists=artists_block,
        genres=genres_block,
        sample_tracks=tracks_block,
        track_count=track_count,
        schema=schema_str,
    )
    
    logger.info(
        "SYSTEM_PROMPT | track_count=%d | mood=%s | tone=%s | artists_sample=%s | genres_sample=%s",
        track_count,
        mood,
        tone,
        list(context_pool["artists"])[:3] if context_pool["artists"] else [],
        list(context_pool["genres"])[:3] if context_pool["genres"] else [],
    )
    
    return prompt


async def build_prompt(
    session: AsyncSession,
    user_prompt: str,
    search_terms: list[str],
    track_count: int,
    intent: PlaylistIntent | None = None,
) -> tuple[str, str]:
    """Full pipeline: smart terms → context pool → system + user prompts.

    Args:
        session:      Async DB session.
        user_prompt:  Raw user input.
        search_terms: Smart search terms generated by the LLM pass 1.
        track_count:  Number of tracks requested.
        intent:       Optional parsed intent with genre_hint, mood, tone, etc.

    Returns:
        Tuple of (system_prompt, user_message) ready for the LLM.
    """
    logger.info("BUILD_PROMPT | START | user_prompt=%r | track_count=%d", user_prompt, track_count)

    genre_hint = intent.genre_hint if intent else None
    vector_query = build_vector_query(intent, user_prompt) if intent else None
    context_pool = await build_context_pool(
        session, search_terms, vector_query=vector_query, genre_hint=genre_hint
    )
    system_prompt = build_system_prompt(context_pool, track_count, intent=intent)
    user_message = (
        f"Please create a {track_count}-track playlist for: {user_prompt}"
    )

    logger.info("BUILD_PROMPT | COMPLETE | user_message_len=%d", len(user_message))

    return system_prompt, user_message
