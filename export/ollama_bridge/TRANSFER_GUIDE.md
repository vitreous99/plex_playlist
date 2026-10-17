# Reuse Ollama Bridge In Another Application

This folder is a portable Ollama client module you can copy into another Python app.

## What this gives you

- One shared AsyncClient connection object per app process
- Environment-driven settings
- Simple `generate_structured(...)` API for JSON schema-constrained output

## Contents

- `ollama_bridge.py`: reusable client wrapper
- `settings.py`: env-based config
- `__init__.py`: import helpers
- `.env.example`: starter environment values
- `requirements.txt`: minimal dependencies

## Step 1: Copy this folder to your target app

From this repo root:

```bash
cd /home/vitreous99/plex_playlist
cp -r export/ollama_bridge /path/to/your-target-app/
```

Or package + move:

```bash
cd /home/vitreous99/plex_playlist
mkdir -p /tmp/ollama_export
cp -r export/ollama_bridge /tmp/ollama_export/
tar -czf /tmp/ollama_bridge.tgz -C /tmp/ollama_export ollama_bridge
```

Then unpack in target app:

```bash
cd /path/to/your-target-app
tar -xzf /tmp/ollama_bridge.tgz
```

## Step 2: Install dependencies in the target app

```bash
pip install -r ollama_bridge/requirements.txt
```

## Step 3: Configure environment in the target app

Copy and adjust env values:

```bash
cp ollama_bridge/.env.example .env
```

Important values:

- `OLLAMA_BASE_URL`
- `OLLAMA_MODEL`
- `OLLAMA_TEMPERATURE`

## Step 4: Import and use

```python
from ollama_bridge import generate_structured

schema = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "items": {
            "type": "array",
            "items": {"type": "string"}
        }
    },
    "required": ["name", "items"]
}

result = await generate_structured(
    system_prompt="Return JSON only.",
    user_prompt="Make a short playlist name and 3 song themes",
    schema=schema,
)
print(result)
```

## Network URL quick map

Use the same Ollama endpoint your other stack already uses:

- App runs on host: `http://127.0.0.1:11434`
- App container on same Docker network as Ollama service: `http://ollama:11434`
- App container calling host Ollama: `http://host.docker.internal:11434`

## Notes

- This is intentionally Ollama-only to keep it portable.
- If your target app already has settings management, you can merge `settings.py` values into your own config and keep `ollama_bridge.py`.
