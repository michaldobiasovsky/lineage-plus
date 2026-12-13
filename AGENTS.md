# AGENTS.md

Rodokmen+ — Czech-language desktop genealogy app (Python, customtkinter, Pillow, reportlab). Flat layout, no package; UI strings and errors are in Czech.

## Commands
- Run app: `python main.py`; deps: `pip install -r requirements.txt` (use the local `venv/`).
- Tests (same as CI): `python -m unittest discover -s tests -v`; single: `python -m unittest tests.test_genealogy -v`.
- Build optional C++ routing extension in place: `python build_native.py` (needs setuptools or g++/clang++). CI asserts `graph_routing.USING_CPP_ROUTING` is True after building; `tests/test_graph_routing_cpp.py` depends on it.
- After editing `_graph_routing_cpp.cpp`, rebuild; the stale `.so` in the repo root is what gets imported. `graph_routing.py` silently falls back to pure Python if the import fails, so keep both implementations behaviorally identical.

## Layout
- `main.py` (UI, ~3.8k lines), `genealogy.py` (data model/storage, ~3k lines), `graph_routing.py` + `_graph_routing_cpp.cpp` (connector routing), `graph_cards.py`, `pdf_export.py`, `file_support.py` (import/export of `.rodokmen` files).
- CI is Windows-only (`.github/workflows`): Python 3.12, PyInstaller one-file build of `main.py` (`--hidden-import _graph_routing_cpp`, bundles `assets/rodokmen_plus.png`). New runtime modules/assets may need PyInstaller flags; `tests/test_packaging.py` covers packaging.

## Gotchas
- Root contains the user's real data (`*.sqlite3`, `*.rodokmen`, `*.pdf`, `*.json` backups); they are gitignored. Don't modify, delete, or commit them; tests should use temp files.
