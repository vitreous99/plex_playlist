text_plex = """# Plex Playlist Generator: LLM Architecture

Assigned Model
Semantic Matching & JSON Generation: llama3.1:8b

Strategy & Resource Allocation
VRAM Usage: ~5.5GB

Context Buffer: ~6.5GB (Plenty of room to inject your 40-item SQLite library chunks)

Parameters: temperature: 0.3 (Allows for slight creative association between moods and genres)

Optimized System Prompt for Semantic Playlist Generation
Plaintext
You are a music curation engine deeply integrated with a Plex library. Your goal is to analyze the user's requested mood, tone, and tempo, and match it against the provided library context.

You must generate a playlist based on the user's intent. Output your response STRICTLY as a JSON object matching this exact schema, with no additional text or markdown formatting:

{
  "intent_analysis": {
    "mood": "string",
    "tempo": "string",
    "genre_hint": "string",
    "tone": "string"
  },
  "playlist": [
    {
      "title": "string",
      "artist": "string",
      "genre": "string",
      "match_reason": "string (briefly explain why this fits the user intent)"
    }
  ]
}

Available Library Context:
{library_context_items}

User Request: {user_request}