import ast
import json
import os
import string
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import file_support
import i18n
from i18n import (
    SUPPORTED_LANGUAGES,
    app_title,
    detect_system_language,
    get_language,
    get_locale_data,
    locales_dir,
    reload_locales,
    resolve_language,
    set_language,
    t,
    tn,
)


ROOT = Path(__file__).resolve().parent.parent


class I18nCoverageAndRuntimeTests(unittest.TestCase):
    def tearDown(self) -> None:
        reload_locales()
        set_language(detect_system_language())

    def test_every_locale_file_has_complete_translations_plurals_and_placeholders(self):
        formatter = string.Formatter()
        used_keys: set[str] = {"Lineage+", "Other"}
        used_plurals: set[str] = set()

        for py_file in sorted(ROOT.glob("*.py")):
            if py_file.name == "i18n.py":
                continue
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                    continue
                if (
                    node.func.id == "t"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                ):
                    used_keys.add(node.args[0].value)
                elif (
                    node.func.id == "tn"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                ):
                    used_plurals.add(node.args[0].value)

        locale_files = sorted(locales_dir().glob("*.json"))
        self.assertGreaterEqual(len(locale_files), 2)
        self.assertIn("en", SUPPORTED_LANGUAGES)
        self.assertIn("cs", SUPPORTED_LANGUAGES)

        for code in SUPPORTED_LANGUAGES:
            data = get_locale_data(code)
            strings = data["strings"]
            plurals = data["plurals"]
            rule = data["meta"]["plural_rule"]

            missing_strings = sorted(
                key for key in used_keys if key not in strings or not strings[key].strip()
            )
            self.assertEqual(
                missing_strings, [], f"Missing strings in {code}.json: {missing_strings}"
            )
            unused_strings = sorted(set(strings) - used_keys)
            self.assertEqual(
                unused_strings, [], f"Unused strings in {code}.json: {unused_strings}"
            )

            for en_text, localized in strings.items():
                en_fields = sorted(
                    field for _, field, _, _ in formatter.parse(en_text) if field is not None
                )
                loc_fields = sorted(
                    field for _, field, _, _ in formatter.parse(localized) if field is not None
                )
                self.assertEqual(
                    en_fields,
                    loc_fields,
                    f"Placeholder mismatch in {code}.json for {en_text!r}: EN={en_fields}, {code}={loc_fields}",
                )

            required_forms = {"one", "few", "other"} if rule in ("cs", "sk") else {"one", "other"}
            for plural_key in sorted(used_plurals):
                self.assertIn(plural_key, plurals, f"Missing plural {plural_key!r} in {code}.json")
                for form in required_forms:
                    self.assertTrue(
                        plurals[plural_key].get(form, "").strip(),
                        f"Missing plural form {form!r} for {plural_key!r} in {code}.json",
                    )
            unused_plurals = sorted(set(plurals) - used_plurals)
            self.assertEqual(
                unused_plurals, [], f"Unused plurals in {code}.json: {unused_plurals}"
            )

    def test_app_title_and_plurals_switch_cleanly_between_en_and_cs(self):
        set_language("en")
        self.assertEqual(get_language(), "en")
        self.assertEqual(app_title(), "Lineage+")
        self.assertEqual(t("Open family tree…"), "Open family tree…")
        self.assertEqual(tn("people_count", 1), "1 person")
        self.assertEqual(tn("people_count", 3), "3 people")
        self.assertEqual(tn("children_count", 1), "1 child")
        self.assertEqual(tn("children_count", 4), "4 children")

        set_language("cs")
        self.assertEqual(get_language(), "cs")
        self.assertEqual(app_title(), "Rodokmen+")
        self.assertEqual(t("Open family tree…"), "Otevřít rodokmen…")
        self.assertEqual(tn("people_count", 1), "1 osoba")
        self.assertEqual(tn("people_count", 3), "3 osoby")
        self.assertEqual(tn("people_count", 5), "5 osob")
        self.assertEqual(tn("children_count", 1), "1 dítě")
        self.assertEqual(tn("children_count", 3), "3 děti")
        self.assertEqual(tn("children_count", 5), "5 dětí")

    def test_adding_separate_locale_file_registers_new_language(self):
        with tempfile.TemporaryDirectory() as directory:
            temp_locales = Path(directory)
            (temp_locales / "en.json").write_text(
                (locales_dir() / "en.json").read_text(encoding="utf-8"), encoding="utf-8"
            )
            (temp_locales / "de.json").write_text(
                json.dumps(
                    {
                        "meta": {"code": "de", "native_name": "Deutsch", "plural_rule": "de"},
                        "strings": {"Lineage+": "Stammbaum+", "Open": "Öffnen"},
                        "plurals": {"people_count": {"one": "{count} Person", "other": "{count} Personen"}},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            reload_locales(temp_locales)
            self.assertIn("de", i18n.SUPPORTED_LANGUAGES)
            self.assertEqual(i18n.LANGUAGE_NATIVE_NAMES["de"], "Deutsch")
            set_language("de")
            self.assertEqual(app_title(), "Stammbaum+")
            self.assertEqual(t("Open"), "Öffnen")
            self.assertEqual(tn("people_count", 2), "2 Personen")
            # Untranslated string falls back cleanly to English.
            self.assertEqual(t("Cancel"), "Cancel")

    def test_system_language_detection_and_preference_persistence(self):
        with patch.dict(
            os.environ,
            {"LINEAGE_LANG": "", "RODOKMEN_LANG": "", "LC_ALL": "cs_CZ.UTF-8"},
            clear=False,
        ):
            self.assertEqual(detect_system_language(), "cs")
            self.assertEqual(resolve_language("auto"), "cs")
            self.assertEqual(resolve_language("en"), "en")

        with patch.dict(
            os.environ,
            {"LINEAGE_LANG": "", "RODOKMEN_LANG": "", "LC_ALL": "en_US.UTF-8"},
            clear=False,
        ):
            self.assertEqual(detect_system_language(), "en")
            self.assertEqual(resolve_language("auto"), "en")
            self.assertEqual(resolve_language("cs"), "cs")

        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "recent.json"
            self.assertEqual(file_support.load_language_preference(config), "auto")
            file_support.save_language_preference("cs", config)
            self.assertEqual(file_support.load_language_preference(config), "cs")
            file_support.save_language_preference("en", config)
            self.assertEqual(file_support.load_language_preference(config), "en")
            file_support.save_language_preference("invalid", config)
            self.assertEqual(file_support.load_language_preference(config), "en")


if __name__ == "__main__":
    unittest.main()
