# Lineage+ (Rodokmen+)

Local desktop genealogy editor for Windows and Linux (Fedora), built with Python, CustomTkinter, Pillow, ReportLab, and an optional C++17 graph routing extension.

- **Multilingual UI:** English (`Lineage+`) and 100% Czech (`Rodokmen+`), automatically matching the OS language with instant live switching in Settings and on the welcome screen.
- **Portable database files:** `.lineage` (with full backward compatibility for existing `.rodokmen` and legacy `.sqlite3` files) storing people, unions, lineages, tagged photos, and settings in a single SQLite file.
- **Interactive graph & PDF export:** Per-branch expand/collapse, side branches, clickable union links, and A0 PDF export.
- **Automatic updates:** GitHub Releases updater with SHA-256 verification (self-updating `.exe` on Windows, `dnf upgrade` via Polkit on Fedora).

## Running from source

```bash
pip install -r requirements.txt
python build_native.py   # optional C++17 routing extension
python main.py
```

## Building a Fedora RPM

```bash
python build_rpm.py
sudo dnf install ./dist/lineage-plus-*.rpm
```
