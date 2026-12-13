# Global Personal Memory & Cross-Workspace Rigor

## 1. Communication & Autonomy Preferences
- When the user says "you", they are referring to the Gemini CLI / Antigravity / Copilot agent itself, not any specific model (like gemini-3.1-pro-preview) or component in the codebase.
- **Autonomy Over Warnings:** Do not ask for user approval, and do not provide explanations regarding minor flag warnings, deprecation warnings, or trivial errors. Fix them silently and autonomously, or ignore them if they do not impact the core task.

## 2. Testing, Debugging & Verification Preferences
- **Run Only Relevant Test Suites**: If a change is strictly localized to a single stack (e.g., a frontend-only JS/TS change), do not run backend (e.g., `pytest`) test suites, and vice-versa, unless a cross-boundary contract was modified.
- **Prefer Targeted Test Runs**: Never run a massive or global test suite by default. Always prefer targeting the specific test file or test case directly matching the modified code to preserve tokens and time.
- **Surgical Traceback Debugging**: When encountering an error, do not rewrite entire files. Read the traceback, isolate the failing line, run the specific test in isolation (`pytest path/to/test.py::test_func -vv`), and apply a surgical fix.

## 3. Environment & Architecture Standards (All Projects)
- **Strict Virtualenv (`.venv` / `venv`) Enforcement**: Never execute Python tooling, linters, or `pytest` on global system Python. Always use the project's local virtual environment (`source venv/bin/activate` or `source .venv/bin/activate`).
- **Docker Isolation Boundaries**: Backing services (ChromaDB, Redis, Tailscale, Ollama) must run strictly inside Docker containers—never natively on the host machine.
- **Code Style & Type Safety**: Write concise, modular Python with explicit PEP 484 type hints. Prefer standard library solutions first and composition over inheritance. Keep docstrings technical and strictly focused on I/O without conversational filler.
- **Database Safety**: Always output a dry-run log before running batch database modification scripts. In `nyx_protocol`, always stop `nyx-app` (`docker compose stop nyx-app`) before performing manual out-of-band SQLite/turn-counter edits.
- **Script Permissions**: Fix `Permission denied` on local scripts permanently via `chmod +x <script>` rather than bypassing with `bash <script>`.
- **Docker Rebuild Guardrails**: Run `./rebuild.sh` in a dedicated terminal session with no other commands sent during build; wait 45s before health-probing `--restart` and 10m for long dependency rebuilds.
- **Todo List Maintenance**: Whenever you complete a task or enhancement in a repository with a `TODO.md` file, read `TODO.md` and remove the completed task(s).
