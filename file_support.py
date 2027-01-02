"""Helpers for .lineage / .rodokmen files, recent history, CLI launch, and Windows association."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import json
import os
from pathlib import Path
import sqlite3
import sys
from typing import Any

from genealogy import (
    LINEAGE_EXTENSION,
    RODOKMEN_EXTENSION,
    SUPPORTED_DATABASE_EXTENSIONS,
)
from i18n import LANGUAGE_PREFERENCES, t

PROG_ID = "LineagePlus.Document"
LEGACY_PROG_ID = "RodokmenPlus.Document"
DEFAULT_FILENAME = f"family-tree{LINEAGE_EXTENSION}"
LEGACY_SQLITE_FILENAME = "rodokmen.sqlite3"
UI_SCALE_PREFERENCES = ("auto", "1.0", "1.25", "1.5", "1.75", "2.0")


def document_type_label() -> str:
    return t("Lineage+ Document")


def open_filetypes() -> list[tuple[str, str]]:
    return [
        (
            t(
                "Lineage+ files (*{ext} *{legacy})",
                ext=LINEAGE_EXTENSION,
                legacy=RODOKMEN_EXTENSION,
            ),
            f"*{LINEAGE_EXTENSION} *{RODOKMEN_EXTENSION}",
        ),
        (t("Legacy SQLite databases"), "*.sqlite3 *.db"),
        (t("All files"), "*.*"),
    ]


def save_filetypes() -> list[tuple[str, str]]:
    return [
        (
            t("Lineage+ file (*{ext})", ext=LINEAGE_EXTENSION),
            f"*{LINEAGE_EXTENSION}",
        ),
        (
            t("Legacy Rodokmen+ file (*{legacy})", legacy=RODOKMEN_EXTENSION),
            f"*{RODOKMEN_EXTENSION}",
        ),
    ]


def ensure_lineage_extension(
    path: str | Path, *, allow_legacy: bool = True
) -> Path:
    """Return ``path`` ending in ``.lineage`` (preserving ``.rodokmen`` if allowed)."""
    candidate = Path(path)
    suffix = candidate.suffix.lower()
    if suffix == LINEAGE_EXTENSION:
        return candidate
    if allow_legacy and suffix == RODOKMEN_EXTENSION:
        return candidate
    return candidate.with_name(candidate.name + LINEAGE_EXTENSION)


def app_base_dir() -> Path:
    """Return the directory alongside the executable (frozen) or source files."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def default_user_dir() -> Path:
    """Return a writable default directory for file dialogs."""
    base = app_base_dir()
    if base.is_dir() and os.access(base, os.W_OK):
        return base
    return Path.home()


def default_database_path() -> Path:
    """Return the default .lineage file path next to the application."""
    return app_base_dir() / DEFAULT_FILENAME


def resolve_startup_file(argv: Sequence[str] | None = None) -> Path | None:
    """Extract an optional family tree file path passed on the command line."""
    args = list(sys.argv[1:] if argv is None else argv)
    after_double_dash = False
    for raw in args:
        if not raw:
            continue
        if not after_double_dash and raw == "--":
            after_double_dash = True
            continue
        if not after_double_dash and raw.startswith("-"):
            continue
        return Path(raw).expanduser().resolve()
    return None


def recent_files_config_path() -> Path:
    """Return the per-user path storing recently opened files and app preferences."""
    if sys.platform == "win32":
        root = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        return root / "LineagePlus" / "recent.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "LineagePlus" / "recent.json"
    root = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return root / "lineage-plus" / "recent.json"


def _legacy_recent_files_config_path() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        return root / "RodokmenPlus" / "recent.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "RodokmenPlus" / "recent.json"
    root = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return root / "rodokmen-plus" / "recent.json"


def _path_identity(path: Path) -> str:
    resolved = str(path.resolve())
    return resolved.casefold() if sys.platform == "win32" else resolved


def _load_config_dict(config_path: Path | None = None) -> dict[str, Any]:
    target = config_path or recent_files_config_path()
    candidates = [target]
    if config_path is None and not target.exists():
        candidates.append(_legacy_recent_files_config_path())
    for candidate in candidates:
        try:
            raw = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(raw, dict):
            return raw
    return {}


def _save_config_dict(data: dict[str, Any], config_path: Path | None = None) -> None:
    target = config_path or recent_files_config_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass


def load_language_preference(config_path: Path | None = None) -> str:
    """Return the stored language preference ('auto', 'en', or 'cs')."""
    data = _load_config_dict(config_path)
    value = data.get("language")
    return value if value in LANGUAGE_PREFERENCES else "auto"


def save_language_preference(
    language: str, config_path: Path | None = None
) -> None:
    """Persist the user's interface language preference ('auto', 'en', or 'cs')."""
    if language not in LANGUAGE_PREFERENCES:
        return
    data = _load_config_dict(config_path)
    data["language"] = language
    _save_config_dict(data, config_path)


def load_ui_scale_preference(config_path: Path | None = None) -> str:
    """Return the stored UI scale preference ('auto', '1.0', '1.25', ..., '2.0')."""
    data = _load_config_dict(config_path)
    value = str(data.get("ui_scale") or "").strip()
    return value if value in UI_SCALE_PREFERENCES else "auto"


def save_ui_scale_preference(
    scale: str, config_path: Path | None = None
) -> None:
    """Persist the user's UI scale preference."""
    cleaned = str(scale or "").strip()
    if cleaned not in UI_SCALE_PREFERENCES:
        return
    data = _load_config_dict(config_path)
    data["ui_scale"] = cleaned
    _save_config_dict(data, config_path)


def load_show_people_panel(config_path: Path | None = None) -> bool:
    """Return True if the left people sidebar should be visible."""
    data = _load_config_dict(config_path)
    value = data.get("show_people_panel")
    return value if isinstance(value, bool) else True


def save_show_people_panel(
    visible: bool, config_path: Path | None = None
) -> None:
    """Persist whether the left people sidebar is shown."""
    data = _load_config_dict(config_path)
    data["show_people_panel"] = bool(visible)
    _save_config_dict(data, config_path)


def load_show_detail_panel(config_path: Path | None = None) -> bool:
    """Return True if the right person details panel should be visible."""
    data = _load_config_dict(config_path)
    value = data.get("show_detail_panel")
    return value if isinstance(value, bool) else True


def save_show_detail_panel(
    visible: bool, config_path: Path | None = None
) -> None:
    """Persist whether the right person details panel is shown."""
    data = _load_config_dict(config_path)
    data["show_detail_panel"] = bool(visible)
    _save_config_dict(data, config_path)


def load_people_panel_width(config_path: Path | None = None) -> int | None:
    """Return the stored logical width of the left people sidebar, or None."""
    data = _load_config_dict(config_path)
    value = data.get("people_panel_width")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return int(round(value))
    return None


def save_people_panel_width(
    width: int, config_path: Path | None = None
) -> None:
    """Persist the user's preferred logical width of the left people sidebar."""
    cleaned = int(round(width))
    if cleaned <= 0:
        return
    data = _load_config_dict(config_path)
    data["people_panel_width"] = cleaned
    _save_config_dict(data, config_path)


def load_detail_panel_width(config_path: Path | None = None) -> int | None:
    """Return the stored logical width of the right details sidebar, or None."""
    data = _load_config_dict(config_path)
    value = data.get("detail_panel_width")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return int(round(value))
    return None


def save_detail_panel_width(
    width: int, config_path: Path | None = None
) -> None:
    """Persist the user's preferred logical width of the right details sidebar."""
    cleaned = int(round(width))
    if cleaned <= 0:
        return
    data = _load_config_dict(config_path)
    data["detail_panel_width"] = cleaned
    _save_config_dict(data, config_path)


def load_appearance_mode(
    config_path: Path | None = None,
    *,
    search_dir: Path | None = None,
    fallback_db: Path | None = None,
) -> str:
    """Return the preferred startup appearance mode ('Dark', 'Light', or 'System')."""
    data = _load_config_dict(config_path)
    saved = data.get("appearance_mode")
    if saved in {"Dark", "Light"}:
        return saved
    candidates: list[Path] = []
    if fallback_db is not None and fallback_db.is_file():
        candidates.append(fallback_db)
    candidates.extend(discover_startup_files(config_path, search_dir=search_dir))
    for candidate in candidates:
        mode = _read_database_appearance_mode(candidate)
        if mode in {"Dark", "Light"}:
            return mode
    return "System"


def _read_database_appearance_mode(path: Path) -> str | None:
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT value FROM metadata WHERE key = 'appearance_mode'"
            ).fetchone()
        finally:
            conn.close()
    except (OSError, ValueError, sqlite3.Error):
        return None
    value = row[0] if row else None
    return value if value in {"Dark", "Light"} else None


def save_appearance_mode(mode: str, config_path: Path | None = None) -> None:
    """Persist the preferred appearance mode alongside recent files."""
    if mode not in {"Dark", "Light"}:
        return
    data = _load_config_dict(config_path)
    data["appearance_mode"] = mode
    _save_config_dict(data, config_path)


def load_auto_check_updates(config_path: Path | None = None) -> bool:
    """Return True if automatic update checks on startup are enabled."""
    data = _load_config_dict(config_path)
    value = data.get("auto_check_updates")
    return value if isinstance(value, bool) else True


def save_auto_check_updates(enabled: bool, config_path: Path | None = None) -> None:
    """Persist whether automatic update checks run on startup."""
    data = _load_config_dict(config_path)
    data["auto_check_updates"] = bool(enabled)
    _save_config_dict(data, config_path)


def load_skipped_update_version(config_path: Path | None = None) -> str:
    """Return the version string the user chose to skip, or empty string."""
    data = _load_config_dict(config_path)
    value = data.get("skipped_update_version")
    return value.strip() if isinstance(value, str) else ""


def save_skipped_update_version(
    version: str, config_path: Path | None = None
) -> None:
    """Persist a release version to suppress automatic update prompts for."""
    data = _load_config_dict(config_path)
    cleaned = str(version or "").strip()
    if cleaned:
        data["skipped_update_version"] = cleaned
    else:
        data.pop("skipped_update_version", None)
    _save_config_dict(data, config_path)


def load_recent_files(
    config_path: Path | None = None,
    *,
    existing_only: bool = True,
) -> list[Path]:
    """Load the list of recently opened genealogy files."""
    raw = _load_config_dict(config_path)
    entries = raw.get("recent_files", [])
    if not isinstance(entries, list):
        return []
    results: list[Path] = []
    seen: set[str] = set()
    for item in entries:
        if not isinstance(item, str) or not item.strip():
            continue
        path = Path(item).expanduser()
        if existing_only and not path.is_file():
            continue
        identity = _path_identity(path)
        if identity in seen:
            continue
        seen.add(identity)
        results.append(path.resolve() if path.exists() else path)
    return results


def record_recent_file(
    file_path: str | Path,
    config_path: Path | None = None,
    *,
    limit: int = 8,
) -> list[Path]:
    """Add ``file_path`` to the top of the recent files list and persist it."""
    resolved = Path(file_path).expanduser().resolve()
    data = _load_config_dict(config_path)
    current = load_recent_files(config_path, existing_only=False)
    identity = _path_identity(resolved)
    updated = [resolved] + [
        item for item in current if _path_identity(item) != identity
    ]
    updated = updated[: max(limit, 1)]
    data["recent_files"] = [str(item) for item in updated]
    _save_config_dict(data, config_path)
    return updated


def discover_startup_files(
    config_path: Path | None = None,
    search_dir: Path | None = None,
    *,
    limit: int = 10,
) -> list[Path]:
    """Combine recent existing files with nearby .lineage / .rodokmen / legacy sqlite files."""
    found = load_recent_files(config_path, existing_only=True)
    seen = {_path_identity(path) for path in found}
    directory = search_dir or app_base_dir()
    if directory.is_dir():
        nearby: list[Path] = []
        try:
            db_files: list[Path] = []
            for ext in SUPPORTED_DATABASE_EXTENSIONS:
                db_files.extend(
                    item for item in directory.glob(f"*{ext}") if item.is_file()
                )
            db_files.sort(key=lambda item: item.stat().st_mtime, reverse=True)
            nearby.extend(db_files)
            legacy = directory / LEGACY_SQLITE_FILENAME
            if legacy.is_file():
                nearby.append(legacy)
        except OSError:
            nearby = []
        for candidate in nearby:
            resolved = candidate.resolve()
            identity = _path_identity(resolved)
            if identity not in seen:
                seen.add(identity)
                found.append(resolved)
    return found[: max(limit, 1)]


def supports_windows_file_association() -> bool:
    """Return True on Windows where HKCU file associations are available."""
    return sys.platform == "win32"


def _load_winreg(reg: Any = None) -> Any:
    if reg is not None:
        return reg
    if sys.platform != "win32":
        raise RuntimeError(t("Windows file associations are only available on Windows."))
    import winreg

    return winreg


def _notify_windows_shell() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
    except Exception:
        pass


def _windows_open_command(entry_script: Path | None = None) -> tuple[str, str]:
    if getattr(sys, "frozen", False):
        executable = str(Path(sys.executable).resolve())
        return f'"{executable}" "%1"', f'"{executable}",0'
    python_exe = Path(sys.executable).resolve()
    if python_exe.name.lower() == "python.exe":
        pythonw = python_exe.with_name("pythonw.exe")
        if pythonw.exists():
            python_exe = pythonw
    script = (entry_script or Path(__file__).resolve().with_name("main.py")).resolve()
    icon_file = script.parent / "assets" / "lineage_plus.ico"
    icon_spec = f'"{icon_file}"' if icon_file.exists() else f'"{python_exe}",0'
    return f'"{python_exe}" "{script}" "%1"', icon_spec


def is_windows_file_association_registered(*, reg: Any = None) -> bool:
    """Return True if ``.lineage`` is registered for Lineage+ in HKCU."""
    if reg is None and not supports_windows_file_association():
        return False
    winreg = _load_winreg(reg)
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, rf"Software\Classes\{LINEAGE_EXTENSION}"
        ) as ext_key:
            prog_id, _kind = winreg.QueryValueEx(ext_key, "")
        if prog_id != PROG_ID:
            return False
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            rf"Software\Classes\{PROG_ID}\shell\open\command",
        ) as cmd_key:
            command, _kind = winreg.QueryValueEx(cmd_key, "")
        return bool(str(command).strip())
    except OSError:
        return False


def register_windows_file_association(
    entry_script: Path | None = None,
    *,
    reg: Any = None,
    notify: Callable[[], None] | None = None,
) -> str:
    """Register ``.lineage`` and ``.rodokmen`` for the current Windows user."""
    winreg = _load_winreg(reg)
    command, icon_spec = _windows_open_command(entry_script)
    entries = (
        (rf"Software\Classes\{LINEAGE_EXTENSION}", PROG_ID),
        (rf"Software\Classes\{RODOKMEN_EXTENSION}", PROG_ID),
        (rf"Software\Classes\{PROG_ID}", document_type_label()),
        (rf"Software\Classes\{PROG_ID}\DefaultIcon", icon_spec),
        (rf"Software\Classes\{PROG_ID}\shell\open\command", command),
    )
    for subkey, value in entries:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, subkey) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, value)
    (notify or _notify_windows_shell)()
    return command


def _delete_registry_tree(winreg: Any, root: Any, subkey: str) -> None:
    try:
        with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            children: list[str] = []
            index = 0
            while True:
                try:
                    children.append(winreg.EnumKey(key, index))
                    index += 1
                except OSError:
                    break
        for child in children:
            _delete_registry_tree(winreg, root, rf"{subkey}\{child}")
        winreg.DeleteKey(root, subkey)
    except OSError:
        pass


def unregister_windows_file_association(
    *,
    reg: Any = None,
    notify: Callable[[], None] | None = None,
) -> None:
    """Remove per-user ``.lineage`` and ``.rodokmen`` file associations from HKCU."""
    winreg = _load_winreg(reg)
    for ext in SUPPORTED_DATABASE_EXTENSIONS:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, rf"Software\Classes\{ext}"
            ) as ext_key:
                prog_id, _kind = winreg.QueryValueEx(ext_key, "")
            if prog_id in (PROG_ID, LEGACY_PROG_ID):
                _delete_registry_tree(
                    winreg, winreg.HKEY_CURRENT_USER, rf"Software\Classes\{ext}"
                )
        except OSError:
            pass
    for prog_id in (PROG_ID, LEGACY_PROG_ID):
        _delete_registry_tree(
            winreg, winreg.HKEY_CURRENT_USER, rf"Software\Classes\{prog_id}"
        )
    (notify or _notify_windows_shell)()
