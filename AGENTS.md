# Agent Guidelines

## Session Workflow
- Read [`docs/STATUS.md`](./docs/STATUS.md) at the start of each session to check current verification state and open items.
- Update [`docs/STATUS.md`](./docs/STATUS.md) at the end of a session whenever code, tests, workflows, or verification gates change.

## Language & Documentation Policy
- **Technical docs, code, comments, tests, and GitHub Actions workflows:** English (`README.md`, `docs/BLUEPRINT.md`, `docs/STATUS.md`, `AGENTS.md`, `src/`, `tests/`, `.github/workflows/`).
- **User-facing web UI:** Polish (`site_dist/`, methodology/scope strings emitted by `src/plk_monitor/site_export.py`).
- Keep `README.md` concise and avoid hardcoding ephemeral details (e.g. cache-bust query strings like `?v=...`) or duplicating config files verbatim in `docs/BLUEPRINT.md`.

## Verification Commands
```bash
ruff check .
ruff format --check .
mypy src/
pytest -v
python -m plk_monitor.site_publish --dry-run
```
