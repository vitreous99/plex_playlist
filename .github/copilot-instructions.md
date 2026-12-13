---
name: Nyx workspace instructions
description: "Short workspace instruction for Copilot/agents. Use when editing core services, running tests, or updating developer docs."
applyTo:
  - "**"
  - "src/**"
  - "tests/**"
  - "docs/**"
---

This file is a compact discovery instruction for Copilot/agents. Full operational and architectural details can be found in `GEMINI.md` and the `docs/` folder to avoid loading large, always-included content into the agent context.

## Core Rigor & Compliance Rules (Synced with `GEMINI.md` & `.clinerules`)
- **Virtual Environment Enforcement:** Never run Python commands on global system Python. Always activate `./venv` (`source venv/bin/activate`).
- **Docker Isolation Boundaries:** ChromaDB (`8001`), Redis (`6380`), Tailscale, and Ollama (`11434`) must run strictly in Docker containers—never natively on the host.
- **Out-of-Band Database Edits:** Before manually editing `data/sqlite/nyx_protocol.db` or resetting turn counters, you MUST stop `nyx-app` first (`docker compose stop nyx-app`) so the shutdown hook does not overwrite your edits.
- **Surgical Debugging & Testing:** Do not rewrite entire files on error. Read the traceback, run only the targeted test file/case (`pytest tests/test_file.py::test_func -vv`), and apply surgical fixes.
- **Style & Architecture:** Write concise, modular Python with explicit PEP 484 type hints. Prefer standard library solutions. Guard heavy imports (`CUDA`, `unstructured`) with `ImportError` fallbacks.
- **Todo List Maintenance Rule:** Whenever you complete any task or enhancement in this codebase, read `TODO.md` in the root directory and delete the corresponding task(s).

## Docker Rebuild Safety Policy (Workspace-Wide)
- Run long rebuilds (`./rebuild.sh`, `./rebuild.sh --force`, `./rebuild.sh --no-cache`) in a dedicated terminal session.
- Do not run any other command in the same terminal while a rebuild is active.
- For long dependency rebuild cycles, wait 10 minutes before the first status/output check.
- Run health checks only after the rebuild command exits and the shell prompt returns.
- For `./rebuild.sh --restart`, wait at least 45 seconds before the first health/status probe.
- After restart, avoid tight polling: run one delayed check, then at most two additional checks spaced 20 seconds apart.

## Shared Workspace Skills (`.github/skills/`)
- `architecture-checker`, `env-compliance`, `qa-tester`, `docker-rebuild`, `ci-cd-pipeline-push` (`git-push`)

See: [GEMINI.md](../GEMINI.md)
