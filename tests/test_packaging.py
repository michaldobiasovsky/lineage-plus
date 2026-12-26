import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import main


class DatabasePathTests(unittest.TestCase):
    def test_frozen_app_stores_database_next_to_executable(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "LineagePlus.exe"
            with (
                patch.object(main.sys, "frozen", True, create=True),
                patch.object(main.sys, "executable", str(executable)),
            ):
                self.assertEqual(
                    main._database_path(),
                    executable.resolve().with_name("family-tree.lineage"),
                )

    def test_source_app_stores_database_next_to_source(self):
        with patch.object(main.sys, "frozen", False, create=True):
            self.assertEqual(
                main._database_path(),
                Path(main.__file__).resolve().with_name("family-tree.lineage"),
            )

    def test_windows_ico_has_valid_bmp_frames_and_is_bundled_in_workflow(self):
        import struct

        repo_root = Path(main.__file__).resolve().parent
        ico_path = repo_root / "assets" / "lineage_plus.ico"
        data = ico_path.read_bytes()
        reserved, ico_type, count = struct.unpack_from("<HHH", data, 0)
        self.assertEqual((reserved, ico_type), (0, 1))
        self.assertGreaterEqual(count, 6)
        sizes_and_sigs = {}
        for index in range(count):
            w, h, _c, _r, planes, bpp, _size, offset = struct.unpack_from(
                "<BBBBHHII", data, 6 + index * 16
            )
            self.assertEqual(planes, 1)
            self.assertEqual(bpp, 32)
            sizes_and_sigs[w or 256] = data[offset : offset + 4]
        # Small/medium sizes must use BMP/DIB (BITMAPINFOHEADER = 40 bytes) for Tk/Win32.
        for size in (16, 24, 32, 48, 64, 128):
            self.assertEqual(sizes_and_sigs.get(size), b"(\x00\x00\x00")
        self.assertEqual(sizes_and_sigs.get(256), b"\x89PNG")

        workflow = (
            repo_root / ".github" / "workflows" / "build-windows-portable.yml"
        ).read_text(encoding="utf-8")
        self.assertIn('--add-data "assets/lineage_plus.ico;assets"', workflow)
        self.assertIn('--add-data "assets/lineage_plus.png;assets"', workflow)

    def test_apply_windows_app_icon_sets_root_and_toplevel_hook(self):
        import customtkinter as ctk

        calls: list[tuple[str, tuple, dict]] = []

        class FakeWindow:
            _iconbitmap_method_called = False

            def winfo_exists(self):
                return True

            def iconbitmap(self, *args, **kwargs):
                self._iconbitmap_method_called = True
                calls.append(("iconbitmap", args, kwargs))

            def iconphoto(self, *args, **kwargs):
                calls.append(("iconphoto", args, kwargs))

            def after(self, delay, fn):
                calls.append(("after", (delay,), {}))

            def bind(self, seq, fn, add=None):
                calls.append(("bind", (seq,), {"add": add}))

            def resizable(self, w, h):
                pass

            def protocol(self, name, fn):
                pass

            def transient(self, owner):
                pass

            def destroy(self):
                pass

        import ui_platform

        ico_path = Path(main.__file__).resolve().parent / "assets" / "lineage_plus.ico"
        orig_root_hook = ctk.CTk._windows_set_titlebar_icon
        orig_top_hook = ctk.CTkToplevel._windows_set_titlebar_icon
        orig_ico_state = ui_platform._APP_WINDOWS_ICO_PATH
        orig_photos = ui_platform._APP_ICON_PHOTOS
        try:
            win = FakeWindow()
            main._apply_windows_app_icon(win, ico_path, app_icons=("photo16", "photo32"))
            self.assertTrue(win._iconbitmap_method_called)
            self.assertIn(("iconbitmap", (), {"default": str(ico_path)}), calls)
            self.assertIn(("iconbitmap", (str(ico_path),), {}), calls)

            # Hook re-applies icon on toplevels even if called again after transient/theme toggle.
            dialog = FakeWindow()
            ctk.CTkToplevel._windows_set_titlebar_icon(dialog)
            self.assertTrue(dialog._iconbitmap_method_called)
            self.assertEqual(calls[-1], ("iconbitmap", (str(ico_path),), {}))
            ctk.CTkToplevel._windows_set_titlebar_icon(dialog)
            self.assertEqual(calls[-1], ("iconbitmap", (str(ico_path),), {}))

            # _prepare_dialog_window applies icon + <Map> hook + delayed refresh on Windows.
            calls.clear()
            with patch.object(main.sys, "platform", "win32"):
                main._prepare_dialog_window(dialog, win)
            self.assertIn(("iconbitmap", (str(ico_path),), {}), calls)
            self.assertIn(("bind", ("<Map>",), {"add": "+"}), calls)
            self.assertIn(("after", (30,), {}), calls)

            # Even without .ico, CTkToplevel hook blocks CustomTkinter's default cube icon
            # and falls back to the in-memory app_icons via iconphoto.
            calls.clear()
            fallback_win = FakeWindow()
            main._apply_windows_app_icon(fallback_win, None, app_icons=("photo16", "photo32"))
            fallback_dialog = FakeWindow()
            ctk.CTkToplevel._windows_set_titlebar_icon(fallback_dialog)
            self.assertTrue(fallback_dialog._iconbitmap_method_called)
            self.assertIn(("iconphoto", (False, "photo16", "photo32"), {}), calls)
        finally:
            ctk.CTk._windows_set_titlebar_icon = orig_root_hook
            ctk.CTkToplevel._windows_set_titlebar_icon = orig_top_hook
            ui_platform._APP_WINDOWS_ICO_PATH = orig_ico_state
            ui_platform._APP_ICON_PHOTOS = orig_photos

    def test_fedora_desktop_entry_sets_startup_wm_class_and_linux_process_name(self):
        import sys

        repo_root = Path(main.__file__).resolve().parent
        desktop = (
            repo_root / "packaging" / "fedora" / "lineage-plus.desktop"
        ).read_text(encoding="utf-8")
        self.assertIn("StartupWMClass=lineage-plus", desktop)

        if sys.platform.startswith("linux"):
            orig_comm = Path("/proc/self/comm").read_text(encoding="utf-8").strip()
            try:
                main._set_linux_process_name("Lineage+")
                self.assertEqual(
                    Path("/proc/self/comm").read_text(encoding="utf-8").strip(),
                    "Lineage+",
                )
            finally:
                main._set_linux_process_name(orig_comm)

    def test_flatpak_manifest_and_metadata_are_consistent(self):
        import re
        import build_flatpak

        repo_root = Path(main.__file__).resolve().parent
        fp_dir = repo_root / "packaging" / "flatpak"
        app_id = build_flatpak.FLATPAK_APP_ID
        self.assertEqual(app_id, "net.dobiasovsky.lineageplus")

        manifest = (fp_dir / f"{app_id}.yaml").read_text(encoding="utf-8")
        self.assertIn(f"app-id: {app_id}", manifest)
        self.assertNotIn("--share=network", manifest)
        sha_matches = re.findall(r"sha256:\s*(\S+)", manifest)
        self.assertGreaterEqual(len(sha_matches), 8)
        for digest in sha_matches:
            self.assertRegex(digest, r"^[0-9a-f]{64}$")

        flatpakref = (fp_dir / f"{app_id}.flatpakref").read_text(encoding="utf-8")
        self.assertIn(f"Name={app_id}", flatpakref)
        self.assertIn("Url=https://flatpak.dobiasovsky.net/", flatpakref)
        self.assertIn("SuggestRemoteName=dobiasovsky-apps", flatpakref)

        desktop = (fp_dir / f"{app_id}.desktop").read_text(encoding="utf-8")
        self.assertIn(f"Icon={app_id}", desktop)
        self.assertIn("StartupWMClass=lineage-plus", desktop)
        self.assertIn("application/x-lineage-plus", desktop)

        metainfo = (fp_dir / f"{app_id}.metainfo.xml").read_text(encoding="utf-8")
        self.assertIn(f"<id>{app_id}</id>", metainfo)
        self.assertIn(f"{app_id}.desktop", metainfo)

        rendered = build_flatpak.render_git_manifest(
            version="1.2.3",
            tag="v1.2.3",
            commit="0" * 40,
            release_date="2026-12-25",
        )
        self.assertIn("type: git", rendered)
        self.assertIn("tag: v1.2.3", rendered)
        self.assertIn("commit: " + "0" * 40, rendered)
        self.assertIn('APP_VERSION = \\"1.2.3\\"', rendered)
        self.assertIn('<release version=\\"1.2.3\\" date=\\"2026-12-25\\"', rendered)
        self.assertNotIn("type: dir", rendered)

    def test_rpm_and_flatpak_bundle_all_ui_modules(self):
        import build_flatpak
        import build_rpm

        repo_root = Path(main.__file__).resolve().parent
        ui_modules = sorted(p.name for p in repo_root.glob("ui_*.py"))
        self.assertGreaterEqual(len(ui_modules), 4)
        manifest = (
            repo_root
            / "packaging"
            / "flatpak"
            / f"{build_flatpak.FLATPAK_APP_ID}.yaml"
        ).read_text(encoding="utf-8")
        for mod in ("main.py", *ui_modules):
            self.assertIn(mod, build_rpm.APP_MODULES)
            self.assertIn(mod, manifest)


if __name__ == "__main__":
    unittest.main()
