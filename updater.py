"""Automatic update checking, download verification, Windows & Fedora DNF updates."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from i18n import app_title, t
from version import APP_VERSION, GITHUB_REPO

_VERSION_RE = re.compile(
    r"^\s*v?(\d+)\.(\d+)\.(\d+)(?:[-.]?([0-9A-Za-z.-]+))?\s*$"
)
_SHA256_RE = re.compile(r"\b([0-9a-fA-F]{64})\b")
_MIN_EXE_BYTES = 1_000_000
_MIN_RPM_BYTES = 100_000
_RPM_MAGIC = b"\xed\xab\xee\xdb"
_DOWNLOAD_CHUNK_BYTES = 65_536


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    tag_name: str
    title: str
    notes: str
    html_url: str
    asset_name: str | None = None
    asset_url: str | None = None
    asset_size: int = 0
    checksum_url: str | None = None
    rpm_asset_name: str | None = None
    rpm_asset_url: str | None = None
    rpm_asset_size: int = 0
    rpm_checksum_url: str | None = None


def parse_version(version_str: str) -> tuple[int, int, int, int, tuple[tuple[int, int | str], ...]]:
    """Parse a SemVer-like string into a comparable tuple.

    Final releases sort higher than pre-releases with the same major.minor.patch.
    """
    match = _VERSION_RE.match(str(version_str or ""))
    if not match:
        raise ValueError(t("Invalid version format: {version!r}", version=version_str))
    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))
    prerelease = match.group(4)
    if not prerelease:
        return (major, minor, patch, 1, ())
    parts: list[tuple[int, int | str]] = []
    for token in re.split(r"[.-]", prerelease):
        if token.isdigit():
            parts.append((0, int(token)))
        else:
            parts.append((1, token.casefold()))
    return (major, minor, patch, 0, tuple(parts))


def is_newer_version(candidate: str, current: str = APP_VERSION) -> bool:
    """Return True if ``candidate`` is strictly newer than ``current``."""
    try:
        return parse_version(candidate) > parse_version(current)
    except ValueError:
        return False


def can_self_update() -> bool:
    """Return True when running as a frozen Windows single-file executable."""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def can_fedora_dnf_update(*, app_path: Path | None = None) -> bool:
    """Return True when running from an installed Fedora RPM with dnf + pkexec."""
    if not sys.platform.startswith("linux"):
        return False
    target = (app_path or Path(__file__)).resolve()
    try:
        in_usr = target.is_relative_to(Path("/usr").resolve())
    except ValueError:
        in_usr = False
    return bool(in_usr and shutil.which("dnf") and shutil.which("pkexec"))


def _github_headers() -> dict[str, str]:
    return {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"LineagePlus/{APP_VERSION}",
    }


def _validate_https_url(url: str) -> str:
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ValueError(t("Update URL must use the secure HTTPS protocol."))
    return url


def parse_release_payload(payload: dict[str, Any]) -> ReleaseInfo:
    """Extract ``ReleaseInfo`` from a GitHub Releases API JSON object."""
    if not isinstance(payload, dict):
        raise ValueError(t("Update server response has an invalid format."))
    tag_name = str(payload.get("tag_name") or "").strip()
    if not tag_name:
        raise ValueError(t("GitHub release is missing a version number."))
    version = tag_name.lstrip("vV")
    parse_version(version)

    assets = payload.get("assets") or []
    exe_asset: dict[str, Any] | None = None
    rpm_asset: dict[str, Any] | None = None
    exe_checksum_url: str | None = None
    rpm_checksum_url: str | None = None
    generic_checksum_url: str | None = None
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "")
            download_url = str(asset.get("browser_download_url") or "")
            lower = name.lower()
            if not download_url.startswith("https://"):
                continue
            if lower.endswith(".exe"):
                if exe_asset is None or "windows" in lower:
                    exe_asset = asset
            elif lower.endswith(".rpm"):
                if rpm_asset is None or "x86_64" in lower:
                    rpm_asset = asset
            elif lower.endswith(".exe.sha256") or lower.endswith(".exe.sha256.txt"):
                exe_checksum_url = download_url
            elif lower.endswith(".rpm.sha256") or lower.endswith(".rpm.sha256.txt"):
                rpm_checksum_url = download_url
            elif lower.endswith(".sha256") or lower.endswith(".sha256.txt") or lower == "sha256sums.txt":
                generic_checksum_url = download_url

    html_url = str(
        payload.get("html_url")
        or f"https://github.com/{GITHUB_REPO}/releases/tag/{tag_name}"
    )
    return ReleaseInfo(
        version=version,
        tag_name=tag_name,
        title=str(payload.get("name") or f"{app_title()} {version}").strip(),
        notes=str(payload.get("body") or "").strip(),
        html_url=html_url,
        asset_name=str(exe_asset["name"]) if exe_asset else None,
        asset_url=str(exe_asset["browser_download_url"]) if exe_asset else None,
        asset_size=int(exe_asset.get("size") or 0) if exe_asset else 0,
        checksum_url=exe_checksum_url or generic_checksum_url,
        rpm_asset_name=str(rpm_asset["name"]) if rpm_asset else None,
        rpm_asset_url=str(rpm_asset["browser_download_url"]) if rpm_asset else None,
        rpm_asset_size=int(rpm_asset.get("size") or 0) if rpm_asset else 0,
        rpm_checksum_url=rpm_checksum_url or generic_checksum_url,
    )


def fetch_latest_release(
    repo: str = GITHUB_REPO,
    *,
    timeout: float = 10.0,
    opener: Callable[..., Any] = urlopen,
) -> ReleaseInfo:
    """Query GitHub Releases API for the latest published release."""
    url = _validate_https_url(f"https://api.github.com/repos/{repo}/releases/latest")
    request = Request(url, headers=_github_headers())
    try:
        with opener(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
    except HTTPError as error:
        if error.code == 404:
            raise RuntimeError(t("No release has been published on GitHub yet.")) from error
        if error.code == 403:
            raise RuntimeError(
                t(
                    "GitHub temporarily rate-limited update checks. "
                    "Please try again later."
                )
            ) from error
        raise RuntimeError(t("Update check failed (HTTP {code}).", code=error.code)) from error
    except (URLError, OSError) as error:
        raise RuntimeError(
            t("Could not connect to the update server. Check your internet connection.")
        ) from error
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError(t("Could not read update server response.")) from error
    return parse_release_payload(payload)


def check_for_update(
    current_version: str = APP_VERSION,
    repo: str = GITHUB_REPO,
    *,
    timeout: float = 10.0,
    opener: Callable[..., Any] = urlopen,
) -> ReleaseInfo | None:
    """Return ``ReleaseInfo`` if a newer release is available, otherwise ``None``."""
    latest = fetch_latest_release(repo, timeout=timeout, opener=opener)
    if is_newer_version(latest.version, current_version):
        return latest
    return None


def parse_sha256_text(text: str, asset_name: str | None = None) -> str | None:
    """Extract an expected SHA-256 hex digest from a checksum file."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if asset_name:
        target = asset_name.casefold()
        for line in lines:
            if target in line.casefold():
                match = _SHA256_RE.search(line)
                if match:
                    return match.group(1).lower()
    for line in lines:
        match = _SHA256_RE.search(line)
        if match:
            return match.group(1).lower()
    return None


def _download_verified_asset(
    *,
    asset_url: str,
    asset_name: str | None,
    asset_size: int,
    checksum_url: str | None,
    destination: Path,
    expected_magic: bytes | None,
    invalid_magic_error: str,
    min_bytes: int,
    on_progress: Callable[[int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    timeout: float = 30.0,
    opener: Callable[..., Any] = urlopen,
) -> Path:
    validated_url = _validate_https_url(asset_url)
    expected_sha256: str | None = None
    if checksum_url:
        validated_checksum = _validate_https_url(checksum_url)
        req = Request(validated_checksum, headers=_github_headers())
        with opener(req, timeout=timeout) as resp:
            checksum_text = resp.read().decode("utf-8", errors="replace")
        expected_sha256 = parse_sha256_text(checksum_text, asset_name)

    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_tmp = tempfile.mkstemp(
        dir=destination.parent, prefix=".lineage-update-", suffix=".tmp"
    )
    os.close(fd)
    tmp_path = Path(raw_tmp)
    digest = hashlib.sha256()
    downloaded = 0
    magic_len = len(expected_magic) if expected_magic else 0
    header = b""

    try:
        request = Request(validated_url, headers=_github_headers())
        with opener(request, timeout=timeout) as response, tmp_path.open("wb") as out:
            header_size = (
                response.headers.get("Content-Length")
                if hasattr(response, "headers")
                else None
            )
            total = (
                int(header_size)
                if header_size and str(header_size).isdigit()
                else asset_size
            )
            while True:
                if should_cancel is not None and should_cancel():
                    raise RuntimeError(t("Update download was cancelled."))
                chunk = response.read(_DOWNLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                if magic_len and len(header) < magic_len:
                    header += chunk[: magic_len - len(header)]
                out.write(chunk)
                digest.update(chunk)
                downloaded += len(chunk)
                if on_progress is not None:
                    on_progress(downloaded, total)

        if downloaded < min_bytes:
            raise ValueError(t("Downloaded update file is unexpectedly small or corrupted."))
        if expected_magic is not None and header != expected_magic:
            raise ValueError(invalid_magic_error)
        if expected_sha256 is not None and digest.hexdigest().lower() != expected_sha256:
            raise ValueError(t("SHA-256 checksum of the downloaded update does not match."))

        os.replace(tmp_path, destination)
        return destination
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def download_update(
    release: ReleaseInfo,
    destination: Path,
    *,
    on_progress: Callable[[int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    timeout: float = 30.0,
    min_bytes: int = _MIN_EXE_BYTES,
    verify_pe_header: bool = True,
    opener: Callable[..., Any] = urlopen,
) -> Path:
    """Download the Windows .exe release asset to ``destination`` and verify it."""
    if not release.asset_url:
        raise ValueError(t("This release does not include a Windows executable."))
    return _download_verified_asset(
        asset_url=release.asset_url,
        asset_name=release.asset_name,
        asset_size=release.asset_size,
        checksum_url=release.checksum_url,
        destination=destination,
        expected_magic=b"MZ" if verify_pe_header else None,
        invalid_magic_error=t("Downloaded file is not a valid Windows executable (.exe)."),
        min_bytes=min_bytes,
        on_progress=on_progress,
        should_cancel=should_cancel,
        timeout=timeout,
        opener=opener,
    )


def download_rpm_update(
    release: ReleaseInfo,
    destination: Path,
    *,
    on_progress: Callable[[int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    timeout: float = 30.0,
    min_bytes: int = _MIN_RPM_BYTES,
    opener: Callable[..., Any] = urlopen,
) -> Path:
    """Download the Fedora .rpm release asset to ``destination`` and verify it."""
    if not release.rpm_asset_url:
        raise ValueError(t("This release does not include a Fedora .rpm package."))
    return _download_verified_asset(
        asset_url=release.rpm_asset_url,
        asset_name=release.rpm_asset_name,
        asset_size=release.rpm_asset_size,
        checksum_url=release.rpm_checksum_url,
        destination=destination,
        expected_magic=_RPM_MAGIC,
        invalid_magic_error=t("Downloaded file is not a valid Fedora RPM package."),
        min_bytes=min_bytes,
        on_progress=on_progress,
        should_cancel=should_cancel,
        timeout=timeout,
        opener=opener,
    )


def install_fedora_rpm_update(
    rpm_path: Path,
    *,
    reopen_file: Path | None = None,
    launcher: str = "/usr/bin/lineage-plus",
    runner: Callable[..., Any] = subprocess.run,
    spawner: Callable[..., Any] = subprocess.Popen,
) -> None:
    """Install/upgrade a downloaded Fedora RPM via pkexec + dnf and relaunch."""
    resolved = rpm_path.resolve()
    result = runner(
        ["pkexec", "dnf", "upgrade", "-y", str(resolved)],
        capture_output=True,
        text=True,
        check=False,
    )
    resolved.unlink(missing_ok=True)
    if result.returncode != 0:
        if result.returncode in (126, 127):
            raise RuntimeError(
                t("Update was cancelled (administrator permission was not granted).")
            )
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(
            t("Installing the RPM package via DNF failed (code {code}).", code=result.returncode)
            + (f"\n{detail}" if detail else "")
        )
    cmd = [launcher]
    if reopen_file is not None:
        cmd.append(str(reopen_file.resolve()))
    spawner(cmd, start_new_session=True, close_fds=True)


def _cmd_quote(value: str) -> str:
    safe = value.replace("\r", "").replace("\n", "").replace('"', "").replace("%", "%%")
    return f'"{safe}"'


def build_windows_update_script(
    *,
    pid: int,
    staged_exe: Path,
    target_exe: Path,
    reopen_file: Path | None = None,
) -> str:
    """Build a UTF-8 Windows batch script that swaps the running exe and relaunches."""
    staged = _cmd_quote(str(staged_exe))
    target = _cmd_quote(str(target_exe))
    launch_line = (
        f"start \"\" {target} {_cmd_quote(str(reopen_file))}"
        if reopen_file is not None
        else f"start \"\" {target}"
    )
    ping_cmd = '"%SystemRoot%\\System32\\ping.exe" -n 2 127.0.0.1 >nul 2>&1'
    lines = [
        "@echo off",
        "chcp 65001 >nul",
        "setlocal",
        f"rem Replace running executable after PID {int(pid)} exits",
        'set "PYINSTALLER_RESET_ENVIRONMENT=1"',
        'set "_MEIPASS="',
        'set "_MEIPASS2="',
        'set "TCL_LIBRARY="',
        'set "TK_LIBRARY="',
        ping_cmd,
        "set /a MOVE_TRIES=0",
        ":try_move",
        f"move /Y {staged} {target} >nul 2>&1",
        "if not errorlevel 1 goto relaunch",
        "set /a MOVE_TRIES+=1",
        "if %MOVE_TRIES% GEQ 60 goto cleanup",
        ping_cmd,
        "goto try_move",
        ":relaunch",
        launch_line,
        ":cleanup",
        'del /F /Q "%~f0" >nul 2>&1',
    ]
    return "\r\n".join(lines) + "\r\n"


def launch_windows_self_update(
    staged_exe: Path,
    *,
    target_exe: Path | None = None,
    reopen_file: Path | None = None,
    pid: int | None = None,
    script_dir: Path | None = None,
    spawner: Callable[..., Any] = subprocess.Popen,
) -> Path:
    """Spawn a hidden helper script that replaces ``target_exe`` after this process exits."""
    current_exe = (target_exe or Path(sys.executable)).resolve()
    current_pid = os.getpid() if pid is None else pid
    directory = script_dir or Path(tempfile.gettempdir())
    directory.mkdir(parents=True, exist_ok=True)
    script_path = directory / f"lineage_update_{current_pid}.cmd"
    script_text = build_windows_update_script(
        pid=current_pid,
        staged_exe=staged_exe.resolve(),
        target_exe=current_exe,
        reopen_file=reopen_file.resolve() if reopen_file is not None else None,
    )
    script_path.write_text(script_text, encoding="utf-8")

    env = dict(os.environ)
    for var in (
        "_MEIPASS",
        "_MEIPASS2",
        "TCL_LIBRARY",
        "TK_LIBRARY",
        "PYTHONHOME",
        "PYTHONPATH",
    ):
        env.pop(var, None)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"

    # Never combine CREATE_NO_WINDOW with DETACHED_PROCESS: on Windows
    # DETACHED_PROCESS overrides CREATE_NO_WINDOW and makes child console tools
    # allocate a visible terminal window and hang waiting on stdin.
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
    )
    spawner(
        ["cmd.exe", "/c", str(script_path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=creationflags,
        env=env,
    )
    return script_path


def cleanup_stale_update_files(executable: Path | None = None) -> None:
    """Remove leftover staged update binaries next to the frozen executable."""
    if executable is None and not can_self_update():
        return
    target = (executable or Path(sys.executable)).resolve()
    staged = target.with_name(target.name + ".new")
    try:
        if staged.is_file():
            staged.unlink()
    except OSError:
        pass
