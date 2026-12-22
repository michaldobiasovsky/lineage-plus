import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import file_support
from genealogy import (
    LINEAGE_EXTENSION,
    RODOKMEN_APPLICATION_ID,
    RODOKMEN_EXTENSION,
    GenealogyStore,
)
from i18n import t


class _FakeRegKey:
    def __init__(self, store: dict[str, dict[str, str]], path: str):
        self.store = store
        self.path = path

    def __enter__(self) -> "_FakeRegKey":
        return self

    def __exit__(self, *_exc) -> None:
        return None


class _FakeWinReg:
    HKEY_CURRENT_USER = "HKCU"
    REG_SZ = 1
    KEY_READ = 1
    KEY_WRITE = 2

    def __init__(self) -> None:
        self.keys: dict[str, dict[str, str]] = {}

    def CreateKey(self, _root: str, subkey: str) -> _FakeRegKey:
        parts = subkey.split("\\")
        for index in range(1, len(parts) + 1):
            self.keys.setdefault("\\".join(parts[:index]), {})
        return _FakeRegKey(self.keys, subkey)

    def OpenKey(self, _root: str, subkey: str, *_args) -> _FakeRegKey:
        if subkey not in self.keys:
            raise FileNotFoundError(subkey)
        return _FakeRegKey(self.keys, subkey)

    def SetValueEx(
        self, key: _FakeRegKey, name: str, _reserved: int, _kind: int, value: str
    ) -> None:
        self.keys[key.path][name] = value

    def QueryValueEx(self, key: _FakeRegKey, name: str) -> tuple[str, int]:
        if name not in self.keys[key.path]:
            raise FileNotFoundError(name)
        return self.keys[key.path][name], self.REG_SZ

    def EnumKey(self, key: _FakeRegKey, index: int) -> str:
        prefix = key.path + "\\"
        children = sorted(
            {
                candidate[len(prefix) :].split("\\", 1)[0]
                for candidate in self.keys
                if candidate.startswith(prefix)
            }
        )
        if index >= len(children):
            raise OSError("No more data")
        return children[index]

    def DeleteKey(self, _root: str, subkey: str) -> None:
        prefix = subkey + "\\"
        if any(candidate.startswith(prefix) for candidate in self.keys):
            raise OSError("Key has subkeys")
        if subkey not in self.keys:
            raise FileNotFoundError(subkey)
        del self.keys[subkey]


class RodokmenStoreFormatTests(unittest.TestCase):
    def test_new_rodokmen_file_sets_application_id(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / f"rodina{RODOKMEN_EXTENSION}"
            store = GenealogyStore(db_path)
            store.title = "Rodina Novákových"
            store.add_person({"firstName": "Jan", "lastName": "Novák"})
            store.close()

            conn = sqlite3.connect(db_path)
            try:
                app_id = conn.execute("PRAGMA application_id").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(app_id, RODOKMEN_APPLICATION_ID)

    def test_rejects_non_sqlite_file_without_modifying_it(self):
        with tempfile.TemporaryDirectory() as directory:
            bad_file = Path(directory) / "poznamky.rodokmen"
            original = b"Tohle neni SQLite databaze."
            bad_file.write_bytes(original)

            with self.assertRaises(ValueError):
                GenealogyStore(bad_file)

            self.assertEqual(bad_file.read_bytes(), original)

    def test_rejects_unrelated_sqlite_database_without_adding_tables(self):
        with tempfile.TemporaryDirectory() as directory:
            other_db = Path(directory) / "jiny.rodokmen"
            conn = sqlite3.connect(other_db)
            try:
                conn.execute("CREATE TABLE invoices (id INTEGER PRIMARY KEY)")
                conn.commit()
            finally:
                conn.close()

            with self.assertRaises(ValueError):
                GenealogyStore(other_db)

            conn = sqlite3.connect(other_db)
            try:
                tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
            finally:
                conn.close()
            self.assertEqual(tables, {"invoices"})

    def test_save_copy_and_create_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            source_path = Path(directory) / "prvni.rodokmen"
            copy_path = Path(directory) / "kopie.rodokmen"

            store = GenealogyStore(source_path)
            store.title = "Původní rod"
            store.appearance_mode = "Dark"
            store.add_person({"firstName": "Marie", "lastName": "Svobodová"})
            saved = store.save_copy(copy_path)
            self.assertEqual(saved, copy_path)
            # Saving over itself should succeed cleanly as a no-op
            self.assertEqual(store.save_copy(source_path), source_path)
            store.close()

            copied = GenealogyStore(copy_path)
            try:
                self.assertEqual(copied.title, "Původní rod")
                self.assertEqual(copied.appearance_mode, "Dark")
                self.assertEqual(copied.count(), 1)
                self.assertEqual(copied.list_people()[0]["firstName"], "Marie")
            finally:
                copied.close()

            fresh = GenealogyStore.create_empty(copy_path)
            try:
                self.assertEqual(fresh.count(), 0)
                self.assertEqual(fresh.title, t("My Family Tree"))
            finally:
                fresh.close()


class FileSupportTests(unittest.TestCase):
    def test_ensure_lineage_extension_and_legacy_rodokmen_compatibility(self):
        self.assertEqual(
            file_support.ensure_lineage_extension("muj_rod"),
            Path("muj_rod.lineage"),
        )
        self.assertEqual(
            file_support.ensure_lineage_extension("rodina.2026"),
            Path("rodina.2026.lineage"),
        )
        self.assertEqual(
            file_support.ensure_lineage_extension("family.lineage"),
            Path("family.lineage"),
        )
        self.assertEqual(
            file_support.ensure_lineage_extension("muj.rodokmen"),
            Path("muj.rodokmen"),
        )
        self.assertEqual(
            file_support.ensure_lineage_extension("MUJ.RODOKMEN"),
            Path("MUJ.RODOKMEN"),
        )

    def test_resolve_startup_file(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "test.rodokmen"
            self.assertIsNone(file_support.resolve_startup_file([]))
            self.assertIsNone(file_support.resolve_startup_file(["--debug"]))
            self.assertEqual(
                file_support.resolve_startup_file(["--flag", str(target)]),
                target.resolve(),
            )
            dashed = Path(directory) / "-rodina.rodokmen"
            self.assertEqual(
                file_support.resolve_startup_file(["--", str(dashed)]),
                dashed.resolve(),
            )

    def test_recent_files_and_discovery(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config" / "recent.json"
            first = root / "prvni.rodokmen"
            second = root / "druhy.rodokmen"
            missing = root / "smazany.rodokmen"
            legacy = root / "rodokmen.sqlite3"
            first.write_bytes(b"")
            second.write_bytes(b"")
            legacy.write_bytes(b"")

            file_support.record_recent_file(first, config)
            file_support.record_recent_file(missing, config)
            file_support.record_recent_file(second, config)
            file_support.record_recent_file(first, config)

            recent = file_support.load_recent_files(config, existing_only=True)
            self.assertEqual(recent, [first.resolve(), second.resolve()])

            discovered = file_support.discover_startup_files(config, search_dir=root)
            self.assertEqual(
                discovered, [first.resolve(), second.resolve(), legacy.resolve()]
            )

    def test_appearance_mode_persistence_and_database_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config" / "recent.json"
            self.assertEqual(
                file_support.load_appearance_mode(config, search_dir=root),
                "System",
            )

            db_path = root / "rodina.rodokmen"
            store = GenealogyStore(db_path)
            store.appearance_mode = "Dark"
            store.close()
            self.assertEqual(
                file_support.load_appearance_mode(config, search_dir=root),
                "Dark",
            )

            file_support.record_recent_file(db_path, config)
            file_support.save_appearance_mode("Light", config)
            self.assertEqual(
                file_support.load_appearance_mode(config, search_dir=root, fallback_db=db_path),
                "Light",
            )
            self.assertEqual(
                file_support.load_recent_files(config), [db_path.resolve()]
            )

    def test_windows_file_association_register_and_unregister(self):
        fake_reg = _FakeWinReg()
        notifications = []
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "RodokmenPlus.exe"
            with (
                patch.object(file_support.sys, "frozen", True, create=True),
                patch.object(file_support.sys, "executable", str(executable)),
            ):
                self.assertFalse(
                    file_support.is_windows_file_association_registered(reg=fake_reg)
                )
                command = file_support.register_windows_file_association(
                    reg=fake_reg, notify=lambda: notifications.append("changed")
                )
                self.assertEqual(command, f'"{executable.resolve()}" "%1"')
                self.assertTrue(
                    file_support.is_windows_file_association_registered(reg=fake_reg)
                )
                self.assertEqual(
                    fake_reg.keys[rf"Software\Classes\{LINEAGE_EXTENSION}"][""],
                    file_support.PROG_ID,
                )
                self.assertEqual(
                    fake_reg.keys[rf"Software\Classes\{RODOKMEN_EXTENSION}"][""],
                    file_support.PROG_ID,
                )
                self.assertEqual(
                    fake_reg.keys[rf"Software\Classes\{file_support.PROG_ID}\DefaultIcon"][
                        ""
                    ],
                    f'"{executable.resolve()}",0',
                )
                self.assertEqual(len(notifications), 1)

                file_support.unregister_windows_file_association(
                    reg=fake_reg, notify=lambda: notifications.append("removed")
                )
                self.assertFalse(
                    file_support.is_windows_file_association_registered(reg=fake_reg)
                )
                self.assertNotIn(r"Software\Classes\.rodokmen", fake_reg.keys)
                self.assertEqual(len(notifications), 2)

    def test_windows_unregister_preserves_other_application_association(self):
        fake_reg = _FakeWinReg()
        with fake_reg.CreateKey(
            fake_reg.HKEY_CURRENT_USER, r"Software\Classes\.rodokmen"
        ) as key:
            fake_reg.SetValueEx(key, "", 0, fake_reg.REG_SZ, "SomeOtherApp.File")

        file_support.unregister_windows_file_association(
            reg=fake_reg, notify=lambda: None
        )
        self.assertEqual(
            fake_reg.keys[r"Software\Classes\.rodokmen"][""], "SomeOtherApp.File"
        )


if __name__ == "__main__":
    unittest.main()
