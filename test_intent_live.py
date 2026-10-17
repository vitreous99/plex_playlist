"""
Live test: hit Gemma with intent parser and report results.

Usage (from workspace root with venv active):
    python test_intent_live.py
"""

import asyncio
import sys

sys.path.insert(0, "backend")

from app.services.prompt_processor import parse_intent, build_vector_query

TEST_PROMPTS = [
    "make me a playlist to listen to while I read a book about the future of humanity as it relates to AI and technology on a saturday afternoon",
    "playlist for my morning run",
    "yo gimme some true hiphop",
    "wind down music before bed",
    "I need classical music for focus, nothing with lyrics",
]

EXPECTED = [
    {"mood": ["focused", "contemplative"], "genre_hint": ["electronic"], "vector_q_contains": ["electronic"]},
    {"mood": ["energetic"],               "genre_hint": [],              "vector_q_contains": ["energetic", "fast"]},
    {"mood": [],                           "genre_hint": ["hiphop"],     "vector_q_contains": ["hiphop"]},
    {"mood": ["calm"],                     "genre_hint": ["ambient"],    "vector_q_contains": ["calm", "ambient"]},
    {"mood": ["focused"],                  "genre_hint": ["classical"],  "vector_q_contains": ["classical"]},
]

PASS = "\033[92mPASS\033[0m"
FAIL = "\033[91mFAIL\033[0m"


def check(label: str, value: str, expected_options: list[str]) -> bool:
    """Return True if value matches any expected option (case-insensitive). Empty list = skip check."""
    if not expected_options:
        return True
    v = value.lower()
    return any(opt.lower() in v for opt in expected_options)


async def main() -> None:
    print("=" * 70)
    print("INTENT PARSER + VECTOR QUERY — LIVE GEMMA TEST")
    print("=" * 70)

    all_pass = True

    for i, (prompt, expected) in enumerate(zip(TEST_PROMPTS, EXPECTED), 1):
        print(f"\n[{i}] {prompt[:80]}{'...' if len(prompt) > 80 else ''}")
        intent = await parse_intent(prompt)
        vq = build_vector_query(intent, prompt)

        mood_ok    = check("mood",       intent.mood or "",       expected["mood"])
        genre_ok   = check("genre_hint", intent.genre_hint or "", expected["genre_hint"])
        vq_ok      = all(term in vq.lower() for term in expected["vector_q_contains"])

        mood_icon  = PASS if mood_ok  else FAIL
        genre_icon = PASS if genre_ok else FAIL
        vq_icon    = PASS if vq_ok    else FAIL

        if not (mood_ok and genre_ok and vq_ok):
            all_pass = False

        print(f"  mood       : {intent.mood!r:20s}  (want: {expected['mood']})  {mood_icon}")
        print(f"  tempo      : {intent.tempo!r}")
        print(f"  genre_hint : {intent.genre_hint!r:20s}  (want: {expected['genre_hint']})  {genre_icon}")
        print(f"  tone       : {intent.tone!r}")
        print(f"  exclude    : {intent.exclude}")
        print(f"  vector_q   : {vq!r:40s}  (want terms: {expected['vector_q_contains']})  {vq_icon}")

    print("\n" + "=" * 70)
    print("RESULT:", PASS if all_pass else FAIL)
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(main())
