# AGENTS.md

Lineage+ (Czech: Rodokmen+) — Multilingual desktop genealogy app (English canonical strings + 100% Czech translation via `i18n.py`; Python, customtkinter, Pillow, reportlab). Flat layout, no package.

## Commands
- Run app: `python main.py`; deps: `pip install -r requirements.txt` (use the local `venv/`).
- Tests (same as CI): `python -m unittest discover -s tests -v`; single: `python -m unittest tests.test_genealogy -v`.
- Build optional C++ routing extension in place: `python build_native.py` (needs setuptools or g++/clang++). CI asserts `graph_routing.USING_CPP_ROUTING` is True after building; `tests/test_graph_routing_cpp.py` depends on it.
- After editing `_graph_routing_cpp.cpp`, rebuild; the stale `.so` in the repo root is what gets imported. `graph_routing.py` silently falls back to pure Python if the import fails, so keep both implementations behaviorally identical.
- Build Fedora RPM package: `python build_rpm.py` (produces `dist/lineage-plus-*.rpm` + `.sha256`).

## Layout
- UI modules: `main.py` (app entry point & window chrome), `ui_icons.py` (reusable vector icons, union pictograms & partner badges), `ui_platform.py` (OS/DPI scaling, portal dark mode & window/dialog icons), `ui_graph_helpers.py` (pure graph geometry, minimap, easing & scroll helpers), `ui_widgets.py` (`PersonPicker` & localized choice labels), `ui_graph_view.py` (`GraphViewMixin`), `ui_person_editor.py` (`PersonEditorMixin`), `ui_photos.py` (`PhotoDialogsMixin`), `ui_dialogs.py` (`AppDialogsMixin`).
- Core & packaging: `genealogy.py` (data model/storage), `i18n.py` + `locales/*.json` (EN/CS localization + plurals), `graph_routing.py` + `_graph_routing_cpp.cpp` (connector routing), `graph_cards.py`, `pdf_export.py`, `file_support.py` (`.lineage` / legacy `.rodokmen` files & preferences), `updater.py` (GitHub Releases updater for Windows `.exe` and Fedora DNF `.rpm`), `version.py`.
- CI builds both Windows single-file executable (`LineagePlus.exe`, PyInstaller `--hidden-import _graph_routing_cpp`, bundles `assets/lineage_plus.png` and `locales/`) and Fedora RPM (`lineage-plus`, `packaging/fedora/`).

## i18n Rules
- Write all new user-facing strings in English via `i18n.t(...)` / `i18n.tn(...)` and add their entries to every locale file in `locales/` (`locales/en.json`, `locales/cs.json`). `tests/test_i18n.py` enforces 100% coverage and matching placeholders across all locale files.

## Gotchas
- **Database backward compatibility is mandatory:** real users already have `.lineage` / `.rodokmen` / `.sqlite3` databases and JSON backups in the wild. Any schema, storage, or backup change MUST remain 100% backward-compatible with older user files via automatic, non-destructive migration (never drop, overwrite, or invalidate existing user data, and always create a backup before any automated repair).
- Root contains the user's real data (`*.sqlite3`, `*.rodokmen`, `*.lineage`, `*.pdf`, `*.json` backups); they are gitignored. Don't modify, delete, or commit them; tests should use temp files.
