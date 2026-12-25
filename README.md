# Lineage+

Desktop genealogy editor for organizing family trees, relationships, life events, and photos locally in a single portable file. Runs on Windows and Linux.

## Features

### Interactive family tree graph
- **Pan, zoom, and minimap:** Navigate large trees smoothly with a translucent overview minimap in the corner.
- **Flexible visibility controls:** Expand or collapse individual branches (`+` / `−`), limit generation depth, toggle siblings and side branches, or filter by family lineage.
- **Clean orthogonal routing:** Automatic layout and connector routing with bridge arches for crossings, accelerated by an optional C++17 native extension.
- **Quick editing from the canvas:** Right-click cards or empty space to add parents, partners, children, or siblings; click union badges to edit relationship types directly.

### People, relationships, and photos
- **Rich person profiles:** Store names, maiden names, birth/death dates, places, occupations, lineages, custom life events, and genealogical notes — saved automatically as you edit.
- **Flexible family modeling:** Support for multiple unions per person (marriage, partnership, unmarried union, biological pair) and child relationship types (biological, adopted, foster, stepchild).
- **Embedded photo gallery:** Store photos directly inside the family tree file, tag people by drawing boxes around their faces, and generate portraits automatically.

### Export and backups
- **Family tree PDF (A0):** Export the current graph view or configure custom filters (siblings, side branches, specific lineages) onto a single A0 sheet.
- **Person profiles PDF (A4):** Generate a printable document with one person per A4 page, including portrait, biography, family relationships, events, notes, and tagged photos — for everyone, visible people, or a custom selection.
- **JSON backup:** Export and import backups with or without embedded photos.

### Single-file format and desktop UI
- **Portable `.lineage` files:** Everything (people, unions, lineages, photos, and settings) lives in one SQLite-backed file. Existing `.rodokmen` and legacy `.sqlite3` files remain supported.
- **Customizable workspace:** Light and dark mode, HiDPI / 4K UI scaling, collapsible side panels, and English / Czech interface (extensible via `locales/*.json`).
- **Built-in updates:** Optional update checks via GitHub Releases (self-updating portable `.exe` on Windows, RPM/`dnf` upgrade on Fedora).

## Running from source

Requires Python 3.11+ with Tkinter support.

```bash
python -m venv venv
source venv/bin/activate   # on Windows: venv\Scripts\activate
pip install -r requirements.txt
python build_native.py     # optional: builds the C++17 graph routing extension
python main.py
```

## Installing via Flatpak (Linux)

```bash
flatpak install https://flatpak.dobiasovsky.net/net.dobiasovsky.lineageplus.flatpakref
```

Or add the repository once and install from it:

```bash
flatpak remote-add --if-not-exists dobiasovsky-apps https://flatpak.dobiasovsky.net/dobiasovsky-apps.flatpakrepo
flatpak install dobiasovsky-apps net.dobiasovsky.lineageplus
```

## Building a Flatpak bundle

```bash
python build_flatpak.py
```

## Building a Fedora RPM

```bash
python build_rpm.py
sudo dnf install ./dist/lineage-plus-*.rpm
```

## Running tests

```bash
python -m unittest discover -s tests -v
```
