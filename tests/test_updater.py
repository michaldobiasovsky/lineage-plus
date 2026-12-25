import hashlib
from io import BytesIO
import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import URLError

import file_support
from i18n import t
import updater
from updater import (
    ReleaseInfo,
    build_windows_update_script,
    can_fedora_dnf_update,
    check_for_update,
    cleanup_stale_update_files,
    download_rpm_update,
    download_update,
    install_fedora_rpm_update,
    is_newer_version,
    launch_windows_self_update,
    parse_release_payload,
    parse_sha256_text,
    parse_version,
)


class _FakeHTTPResponse:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None):
        self._stream = BytesIO(body)
        self.headers = headers or {"Content-Length": str(len(body))}

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *_exc) -> None:
        return None


class UpdaterVersionTests(unittest.TestCase):
    def test_version_comparison_handles_semver_and_prereleases(self):
        self.assertTrue(is_newer_version("0.0.4", "0.0.3"))
        self.assertTrue(is_newer_version("v1.0.0", "0.9.9"))
        self.assertTrue(is_newer_version("1.2.0", "1.2.0-rc.1"))
        self.assertTrue(is_newer_version("1.2.0-rc.2", "1.2.0-rc.1"))
        self.assertFalse(is_newer_version("0.0.3", "0.0.3"))
        self.assertFalse(is_newer_version("0.0.2", "0.0.3"))
        self.assertFalse(is_newer_version("1.2.0-beta.1", "1.2.0"))
        self.assertFalse(is_newer_version("not-a-version", "0.0.3"))
        self.assertLess(parse_version("1.0.0-alpha.1"), parse_version("1.0.0"))


class UpdaterReleaseAndDownloadTests(unittest.TestCase):
    def test_parse_release_payload_and_check_for_update(self):
        payload = {
            "tag_name": "v0.1.0",
            "name": "Rodokmen Plus 0.1.0",
            "body": "Opravy a zrychlení.",
            "html_url": "https://github.com/michaldobiasovsky/rodokmen/releases/tag/v0.1.0",
            "assets": [
                {
                    "name": "RodokmenPlus-0.1.0-Windows-x64.exe",
                    "browser_download_url": "https://github.com/michaldobiasovsky/rodokmen/releases/download/v0.1.0/RodokmenPlus-0.1.0-Windows-x64.exe",
                    "size": 18_500_000,
                },
                {
                    "name": "RodokmenPlus-0.1.0-Windows-x64.exe.sha256",
                    "browser_download_url": "https://github.com/michaldobiasovsky/rodokmen/releases/download/v0.1.0/RodokmenPlus-0.1.0-Windows-x64.exe.sha256",
                    "size": 104,
                },
            ],
        }
        info = parse_release_payload(payload)
        self.assertEqual(info.version, "0.1.0")
        self.assertEqual(info.asset_name, "RodokmenPlus-0.1.0-Windows-x64.exe")
        self.assertTrue(info.checksum_url and info.checksum_url.endswith(".sha256"))

        def fake_open(_req, timeout=10.0):
            return _FakeHTTPResponse(json.dumps(payload).encode("utf-8"))

        found = check_for_update("0.0.3", opener=fake_open)
        self.assertEqual(found, info)
        self.assertIsNone(check_for_update("0.1.0", opener=fake_open))

        def failing_open(_req, timeout=10.0):
            raise URLError("offline")

        with self.assertRaisesRegex(
            RuntimeError,
            re.escape(
                t("Could not connect to the update server. Check your internet connection.")
            ),
        ):
            check_for_update("0.0.3", opener=failing_open)

    def test_download_update_verifies_pe_header_and_sha256(self):
        binary = b"MZ" + b"\x00" * 4094
        digest = hashlib.sha256(binary).hexdigest()
        checksum_text = f"{digest}  RodokmenPlus-0.1.0-Windows-x64.exe\n"
        self.assertEqual(
            parse_sha256_text(checksum_text, "RodokmenPlus-0.1.0-Windows-x64.exe"),
            digest,
        )

        release = ReleaseInfo(
            version="0.1.0",
            tag_name="v0.1.0",
            title="Rodokmen Plus 0.1.0",
            notes="",
            html_url="https://github.com/michaldobiasovsky/rodokmen/releases/tag/v0.1.0",
            asset_name="RodokmenPlus-0.1.0-Windows-x64.exe",
            asset_url="https://github.com/michaldobiasovsky/rodokmen/releases/download/v0.1.0/RodokmenPlus-0.1.0-Windows-x64.exe",
            asset_size=len(binary),
            checksum_url="https://github.com/michaldobiasovsky/rodokmen/releases/download/v0.1.0/RodokmenPlus-0.1.0-Windows-x64.exe.sha256",
        )

        def fake_open(req, timeout=30.0):
            if req.full_url.endswith(".sha256"):
                return _FakeHTTPResponse(checksum_text.encode("utf-8"))
            return _FakeHTTPResponse(binary)

        progress_calls: list[tuple[int, int]] = []
        with tempfile.TemporaryDirectory() as directory:
            dest = Path(directory) / "RodokmenPlus.exe.new"
            saved = download_update(
                release,
                dest,
                on_progress=lambda done, total: progress_calls.append((done, total)),
                min_bytes=1024,
                opener=fake_open,
            )
            self.assertEqual(saved, dest)
            self.assertEqual(dest.read_bytes(), binary)
            self.assertEqual(progress_calls[-1], (len(binary), len(binary)))

            # Corrupted checksum must fail and leave no temp files behind.
            bad_checksum_open = lambda req, timeout=30.0: (
                _FakeHTTPResponse((("0" * 64) + "  RodokmenPlus-0.1.0-Windows-x64.exe\n").encode())
                if req.full_url.endswith(".sha256")
                else _FakeHTTPResponse(binary)
            )
            dest2 = Path(directory) / "bad.exe.new"
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                download_update(release, dest2, min_bytes=1024, opener=bad_checksum_open)
            self.assertFalse(dest2.exists())

            # Non-PE binary must be rejected.
            bad_pe_open = lambda req, timeout=30.0: (
                _FakeHTTPResponse(checksum_text.encode())
                if req.full_url.endswith(".sha256")
                else _FakeHTTPResponse(b"<html>error</html>" * 200)
            )
            with self.assertRaisesRegex(
                ValueError,
                re.escape(t("Downloaded file is not a valid Windows executable (.exe).")),
            ):
                download_update(release, dest2, min_bytes=1024, opener=bad_pe_open)

            # Cancellation aborts cleanly.
            with self.assertRaisesRegex(
                RuntimeError,
                re.escape(t("Update download was cancelled.")),
            ):
                download_update(
                    release,
                    dest2,
                    min_bytes=1024,
                    should_cancel=lambda: True,
                    opener=fake_open,
                )

    def test_windows_update_script_handles_czech_names_and_ampersand(self):
        import base64
        import subprocess
        from unittest import mock

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exe = root / "RodokmenPlus.exe"
            staged = root / "RodokmenPlus.exe.new"
            backup = root / "RodokmenPlus.exe.4242.old"
            doc = root / "Rodokmen rodu Dobiášovský & Březina 'test'.rodokmen"
            staged.write_bytes(b"MZ")
            backup.write_bytes(b"MZ")

            script = build_windows_update_script(
                pid=4242,
                parent_pid=4200,
                staged_exe=staged,
                target_exe=exe,
                reopen_file=doc,
            )
            self.assertIn("$appPid = 4242", script)
            self.assertIn("$parentPid = 4200", script)
            self.assertNotIn("chcp 65001", script)
            self.assertNotIn("find /I", script)
            self.assertNotIn("tasklist", script)
            self.assertIn("PYINSTALLER_RESET_ENVIRONMENT", script)
            self.assertIn("[System.IO.File]::Move($target, $backup)", script)
            self.assertIn("[System.IO.File]::Move($staged, $target)", script)
            # Single quotes in filenames are safely doubled in PowerShell literals.
            self.assertIn("Dobiášovský & Březina ''test''.rodokmen", script)

            spawned: list[tuple[list[str], dict]] = []
            with mock.patch.dict(
                "os.environ",
                {"_MEIPASS": "C:\\Temp\\_MEI123", "TCL_LIBRARY": "C:\\Temp\\_MEI123\\tcl"},
                clear=False,
            ):
                log_path = launch_windows_self_update(
                    staged,
                    target_exe=exe,
                    reopen_file=doc,
                    pid=4242,
                    parent_pid=4200,
                    script_dir=root,
                    spawner=lambda cmd, **kwargs: spawned.append((cmd, kwargs)),
                )
            self.assertEqual(log_path, root / "lineage_update_4242.log")
            cmd, kwargs = spawned[0]
            self.assertTrue(cmd[0].lower().endswith("powershell.exe"))
            self.assertIn("-NoProfile", cmd)
            self.assertIn("-WindowStyle", cmd)
            self.assertIn("Hidden", cmd)
            self.assertIn("-EncodedCommand", cmd)
            encoded = cmd[cmd.index("-EncodedCommand") + 1]
            decoded = base64.b64decode(encoded).decode("utf-16-le")
            self.assertIn("$appPid = 4242", decoded)
            self.assertIn(str(staged.resolve()), decoded)
            self.assertIn(str(exe.resolve()), decoded)
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(kwargs["stdout"], subprocess.DEVNULL)
            self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
            # DETACHED_PROCESS (0x00000008) must NOT be combined with CREATE_NO_WINDOW.
            self.assertTrue(kwargs["creationflags"] & 0x08000000)
            self.assertFalse(kwargs["creationflags"] & 0x00000008)
            self.assertNotIn("_MEIPASS", kwargs["env"])
            self.assertNotIn("TCL_LIBRARY", kwargs["env"])
            self.assertEqual(kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")

            cleanup_stale_update_files(exe)
            self.assertFalse(staged.exists())
            self.assertFalse(backup.exists())

    def test_update_preferences_persist_without_clobbering_recent_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "recent.json"
            sample = root / "muj.rodokmen"
            sample.write_bytes(b"")

            self.assertTrue(file_support.load_auto_check_updates(config))
            self.assertEqual(file_support.load_skipped_update_version(config), "")

            file_support.record_recent_file(sample, config)
            file_support.save_auto_check_updates(False, config)
            file_support.save_skipped_update_version("0.2.0", config)

            self.assertFalse(file_support.load_auto_check_updates(config))
            self.assertEqual(file_support.load_skipped_update_version(config), "0.2.0")
            self.assertEqual(file_support.load_recent_files(config), [sample.resolve()])

    def test_fedora_rpm_parsing_download_and_dnf_install(self):
        payload = {
            "tag_name": "v0.2.0",
            "name": "Rodokmen Plus 0.2.0",
            "body": "Podpora Fedory.",
            "html_url": "https://github.com/michaldobiasovsky/rodokmen/releases/tag/v0.2.0",
            "assets": [
                {
                    "name": "RodokmenPlus-0.2.0-Windows-x64.exe",
                    "browser_download_url": "https://github.com/michaldobiasovsky/rodokmen/releases/download/v0.2.0/RodokmenPlus-0.2.0-Windows-x64.exe",
                    "size": 19_000_000,
                },
                {
                    "name": "RodokmenPlus-0.2.0-Windows-x64.exe.sha256",
                    "browser_download_url": "https://github.com/michaldobiasovsky/rodokmen/releases/download/v0.2.0/RodokmenPlus-0.2.0-Windows-x64.exe.sha256",
                    "size": 104,
                },
                {
                    "name": "rodokmen-plus-0.2.0-1.x86_64.rpm",
                    "browser_download_url": "https://github.com/michaldobiasovsky/rodokmen/releases/download/v0.2.0/rodokmen-plus-0.2.0-1.x86_64.rpm",
                    "size": 650_000,
                },
                {
                    "name": "rodokmen-plus-0.2.0-1.x86_64.rpm.sha256",
                    "browser_download_url": "https://github.com/michaldobiasovsky/rodokmen/releases/download/v0.2.0/rodokmen-plus-0.2.0-1.x86_64.rpm.sha256",
                    "size": 99,
                },
            ],
        }
        info = parse_release_payload(payload)
        self.assertEqual(info.rpm_asset_name, "rodokmen-plus-0.2.0-1.x86_64.rpm")
        self.assertTrue(info.rpm_asset_url and info.rpm_asset_url.endswith(".rpm"))
        self.assertTrue(
            info.rpm_checksum_url and info.rpm_checksum_url.endswith(".rpm.sha256")
        )
        self.assertNotEqual(info.checksum_url, info.rpm_checksum_url)

        rpm_bytes = b"\xed\xab\xee\xdb" + b"\x00" * 2044
        rpm_digest = hashlib.sha256(rpm_bytes).hexdigest()
        rpm_checksum_text = f"{rpm_digest}  rodokmen-plus-0.2.0-1.x86_64.rpm\n"

        def fake_open(req, timeout=30.0):
            if req.full_url.endswith(".rpm.sha256"):
                return _FakeHTTPResponse(rpm_checksum_text.encode("utf-8"))
            return _FakeHTTPResponse(rpm_bytes)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dest = root / "rodokmen-plus-0.2.0-1.x86_64.rpm"
            saved = download_rpm_update(info, dest, min_bytes=512, opener=fake_open)
            self.assertEqual(saved, dest)
            self.assertEqual(dest.read_bytes(), rpm_bytes)

            # Invalid RPM magic must be rejected.
            bad_dest = root / "bad.rpm"
            with self.assertRaisesRegex(ValueError, "RPM"):
                download_rpm_update(
                    info,
                    bad_dest,
                    min_bytes=512,
                    opener=lambda req, timeout=30.0: (
                        _FakeHTTPResponse(rpm_checksum_text.encode("utf-8"))
                        if req.full_url.endswith(".rpm.sha256")
                        else _FakeHTTPResponse(b"not-an-rpm" * 200)
                    ),
                )
            self.assertFalse(bad_dest.exists())

            # Successful DNF upgrade relaunches app with open file and cleans up RPM.
            ran_cmds: list[list[str]] = []
            spawned: list[list[str]] = []
            doc = root / "muj.rodokmen"
            doc.write_bytes(b"")
            install_fedora_rpm_update(
                dest,
                reopen_file=doc,
                runner=lambda cmd, **_kw: (
                    ran_cmds.append(cmd),
                    SimpleNamespace(returncode=0, stdout="OK", stderr=""),
                )[1],
                spawner=lambda cmd, **_kw: spawned.append(cmd),
            )
            self.assertEqual(ran_cmds[0], ["pkexec", "dnf", "upgrade", "-y", str(dest.resolve())])
            self.assertEqual(spawned[0], ["/usr/bin/lineage-plus", str(doc.resolve())])
            self.assertFalse(dest.exists())

            # Polkit cancellation (code 126) raises user-friendly error.
            dest.write_bytes(rpm_bytes)
            with self.assertRaisesRegex(
                RuntimeError,
                re.escape(
                    t("Update was cancelled (administrator permission was not granted).")
                ),
            ):
                install_fedora_rpm_update(
                    dest,
                    runner=lambda _cmd, **_kw: SimpleNamespace(
                        returncode=126, stdout="", stderr="dismissed"
                    ),
                )
            self.assertFalse(dest.exists())

    def test_can_fedora_dnf_update_and_default_user_dir(self):
        with (
            patch.object(updater.sys, "platform", "linux"),
            patch.object(updater.shutil, "which", return_value="/usr/bin/tool"),
            patch.object(updater, "is_flatpak", return_value=False),
        ):
            self.assertTrue(
                can_fedora_dnf_update(app_path=Path("/usr/lib64/lineage-plus/updater.py"))
            )
            self.assertFalse(
                can_fedora_dnf_update(app_path=Path("/home/user/lineage-plus/updater.py"))
            )
        with (
            patch.object(updater.sys, "platform", "linux"),
            patch.object(updater.shutil, "which", return_value="/usr/bin/tool"),
            patch.object(updater, "is_flatpak", return_value=True),
        ):
            self.assertFalse(
                can_fedora_dnf_update(app_path=Path("/usr/lib64/lineage-plus/updater.py"))
            )

        with patch.object(file_support, "app_base_dir", return_value=Path("/usr/lib64/lineage-plus")):
            with patch.object(file_support.os, "access", return_value=False):
                self.assertEqual(file_support.default_user_dir(), Path.home())


if __name__ == "__main__":
    unittest.main()
