"""Internationalization backed by separate JSON locale files in ``locales/``."""

from __future__ import annotations

import json
import locale
import os
from pathlib import Path
import sys
from typing import Any


DEFAULT_LANGUAGE = "en"

_LOCALES: dict[str, dict[str, Any]] = {}
SUPPORTED_LANGUAGES: tuple[str, ...] = ()
LANGUAGE_PREFERENCES: tuple[str, ...] = ("auto",)
LANGUAGE_NATIVE_NAMES: dict[str, str] = {}

_current_language = DEFAULT_LANGUAGE


def locales_dir() -> Path:
    """Return the directory containing ``<lang>.json`` locale files."""
    bundle_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return bundle_root / "locales"


def reload_locales(directory: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load all ``*.json`` locale catalogs from ``directory`` (default ``locales/``)."""
    global SUPPORTED_LANGUAGES, LANGUAGE_PREFERENCES, LANGUAGE_NATIVE_NAMES
    target_dir = directory or locales_dir()
    loaded: dict[str, dict[str, Any]] = {}

    if target_dir.is_dir():
        for path in sorted(target_dir.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
            code = str(meta.get("code") or path.stem).strip().lower()
            if not code:
                continue
            strings = data.get("strings") if isinstance(data.get("strings"), dict) else {}
            plurals = data.get("plurals") if isinstance(data.get("plurals"), dict) else {}
            loaded[code] = {
                "meta": {
                    "code": code,
                    "native_name": str(meta.get("native_name") or code.upper()),
                    "plural_rule": str(meta.get("plural_rule") or code),
                },
                "strings": {str(k): str(v) for k, v in strings.items()},
                "plurals": {
                    str(k): {str(pk): str(pv) for pk, pv in forms.items()}
                    for k, forms in plurals.items()
                    if isinstance(forms, dict)
                },
            }

    if DEFAULT_LANGUAGE not in loaded:
        loaded[DEFAULT_LANGUAGE] = {
            "meta": {
                "code": DEFAULT_LANGUAGE,
                "native_name": "English",
                "plural_rule": DEFAULT_LANGUAGE,
            },
            "strings": {},
            "plurals": {},
        }

    ordered_codes = [DEFAULT_LANGUAGE] + sorted(
        code for code in loaded if code != DEFAULT_LANGUAGE
    )
    _LOCALES.clear()
    for code in ordered_codes:
        _LOCALES[code] = loaded[code]

    SUPPORTED_LANGUAGES = tuple(ordered_codes)
    LANGUAGE_PREFERENCES = ("auto", *SUPPORTED_LANGUAGES)
    LANGUAGE_NATIVE_NAMES = {
        code: _LOCALES[code]["meta"]["native_name"] for code in ordered_codes
    }
    return _LOCALES


def get_locale_data(language: str | None = None) -> dict[str, Any]:
    """Return the loaded locale dictionary for ``language`` (or the active language)."""
    code = language or _current_language
    return _LOCALES.get(code) or _LOCALES[DEFAULT_LANGUAGE]


def get_translations(language: str) -> dict[str, str]:
    """Return the string mapping for ``language``."""
    return get_locale_data(language)["strings"]


def _normalize_lang_code(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = str(raw).strip().replace("-", "_").lower()
    if not cleaned:
        return None
    primary = cleaned.split("_", 1)[0].split(".", 1)[0]
    if primary in _LOCALES:
        return primary
    if primary == "cz" or "czech" in cleaned:
        return "cs" if "cs" in _LOCALES else DEFAULT_LANGUAGE
    if "english" in cleaned:
        return "en"
    return None


def detect_system_language() -> str:
    """Detect preferred UI language from environment / OS locale."""
    for env_key in ("LINEAGE_LANG", "RODOKMEN_LANG"):
        override = _normalize_lang_code(os.environ.get(env_key))
        if override is not None:
            return override

    if sys.platform == "win32":
        try:
            import ctypes

            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            # Primary language ID 0x05 is Czech (cs-CZ = 0x0405).
            if (int(lang_id) & 0x3FF) == 0x05 and "cs" in _LOCALES:
                return "cs"
        except Exception:
            pass

    for env_key in ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"):
        raw = os.environ.get(env_key)
        if not raw:
            continue
        first = raw.split(":")[0]
        detected = _normalize_lang_code(first)
        if detected is not None:
            return detected

    try:
        loc_lang, _encoding = locale.getlocale()
        detected = _normalize_lang_code(loc_lang)
        if detected is not None:
            return detected
    except ValueError:
        pass

    return DEFAULT_LANGUAGE


def resolve_language(preference: str | None = None) -> str:
    """Resolve a stored language preference ('auto' or locale code) to an active code."""
    if preference in SUPPORTED_LANGUAGES:
        return str(preference)
    return detect_system_language()


def get_language() -> str:
    """Return the active UI language code (e.g. 'en' or 'cs')."""
    return _current_language


def set_language(language: str | None) -> str:
    """Set the active UI language (locale code or 'auto') and return the resolved code."""
    global _current_language
    _current_language = resolve_language(language)
    return _current_language


def app_title() -> str:
    """Return the localized application name ('Lineage+' in EN, 'Rodokmen+' in CS)."""
    return t("Lineage+")


def t(text: str, /, **kwargs: Any) -> str:
    """Translate canonical English text using the active locale file."""
    active_strings = get_locale_data(_current_language)["strings"]
    template = active_strings.get(text)
    if template is None:
        template = get_locale_data(DEFAULT_LANGUAGE)["strings"].get(text, text)
    return template.format(**kwargs) if kwargs else template


def plural_category(count: int, rule: str) -> str:
    """Return the CLDR-like plural category ('one', 'few', 'other') for ``count``."""
    abs_count = abs(int(count))
    if rule in ("cs", "sk"):
        if abs_count == 1:
            return "one"
        if 2 <= abs_count <= 4:
            return "few"
        return "other"
    return "one" if abs_count == 1 else "other"


def tn(plural_key: str, count: int, /, **kwargs: Any) -> str:
    """Format a count-dependent string loaded from the active locale's ``plurals``."""
    locale_data = get_locale_data(_current_language)
    rule = locale_data["meta"]["plural_rule"]
    forms = locale_data["plurals"].get(plural_key)
    if not forms:
        default_data = get_locale_data(DEFAULT_LANGUAGE)
        rule = default_data["meta"]["plural_rule"]
        forms = default_data["plurals"].get(plural_key, {})
    category = plural_category(count, rule)
    template = forms.get(category) or forms.get("other") or "{count}"
    return template.format(count=count, **kwargs)


reload_locales()
set_language(detect_system_language())
