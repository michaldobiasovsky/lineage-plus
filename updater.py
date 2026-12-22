"""Automatic update checking, download verification, and Windows self-replacement."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from version import APP_VERSION, GITHUB_REPO

_VERSION_RE = re.compile(
    r"^\s*v?(\d+)\.(\d+)\.(\d+)(?:[-.]?([0-9A-Za-z.-]+))?\s*$"
)
_SHA256_RE = re.compile(r"\b([0-9a-fA-F]{64})\b")
_MIN_EXE_BYTES = 1_000_000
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


def parse_version(version_str: str) -> tuple[int, int, int, int, tuple[tuple[int, int | str], ...]]:
    """Parse a SemVer-like string into a comparable tuple.

    Final releases sort higher than pre-releases with the same major.minor.patch.
    """
    match = _VERSION_RE.match(str(version_str or ""))
    if not match:
        raise ValueError(f"Neplatný formát verze: {version_str!r}")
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


def _github_headers() -> dict[str, str]:
    return {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"RodokmenPlus/{APP_VERSION}",
    }


def _validate_https_url(url: str) -> str:
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ValueError("Adresa aktualizace musí používat zabezpečený protokol HTTPS.")
    return url


def parse_release_payload(payload: dict[str, Any]) -> ReleaseInfo:
    """Extract ``ReleaseInfo`` from a GitHub Releases API JSON object."""
    if not isinstance(payload, dict):
        raise ValueError("Odpověď serveru s aktualizacemi nemá platný formát.")
    tag_name = str(payload.get("tag_name") or "").strip()
    if not tag_name:
        raise ValueError("Vydání na GitHubu neobsahuje číslo verze.")
    version = tag_name.lstrip("vV")
    parse_version(version)

    assets = payload.get("assets") or []
    exe_asset: dict[str, Any] | None = None
    checksum_url: str | None = None
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "")
            download_url = str(asset.get("browser_download_url") or "")
            lower = name.lower()
            if lower.endswith(".exe") and download_url.startswith("https://"):
                if exe_asset is None or "windows" in lower:
                    exe_asset = asset
            elif (
                lower.endswith(".sha256")
                or lower.endswith(".sha256.txt")
                or lower == "sha256sums.txt"
            ) and download_url.startswith("https://"):
                checksum_url = download_url

    html_url = str(
        payload.get("html_url")
        or f"https://github.com/{GITHUB_REPO}/releases/tag/{tag_name}"
    )
    return ReleaseInfo(
        version=version,
        tag_name=tag_name,
        title=str(payload.get("name") or f"Rodokmen+ {version}").strip(),
        notes=str(payload.get("body") or "").strip(),
        html_url=html_url,
        asset_name=str(exe_asset["name"]) if exe_asset else None,
        asset_url=str(exe_asset["browser_download_url"]) if exe_asset else None,
        asset_size=int(exe_asset.get("size") or 0) if exe_asset else 0,
        checksum_url=checksum_url,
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
            raise RuntimeError("Na GitHubu zatím není publikováno žádné vydání.") from error
        if error.code == 403:
            raise RuntimeError(
                "GitHub dočasně omezil počet požadavků na kontrolu aktualizací. Zkuste to později."
            ) from error
        raise RuntimeError(
            f"Kontrola aktualizací selhala (HTTP {error.code})."
        ) from error
    except (URLError, OSError) as error:
        raise RuntimeError(
            "Nepodařilo se připojit k serveru aktualizací. Zkontrolujte připojení k internetu."
        ) from error
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError("Odpověď serveru aktualizací nelze načíst.") from error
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
    """Download the release asset to ``destination`` and verify size/header/SHA-256."""
    if not release.asset_url:
        raise ValueError("Toto vydání neobsahuje spustitelný soubor pro Windows.")
    asset_url = _validate_https_url(release.asset_url)
    expected_sha256: str | None = None
    if release.checksum_url:
        checksum_url = _validate_https_url(release.checksum_url)
        req = Request(checksum_url, headers=_github_headers())
        with opener(req, timeout=timeout) as resp:
            checksum_text = resp.read().decode("utf-8", errors="replace")
        expected_sha256 = parse_sha256_text(checksum_text, release.asset_name)

    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_tmp = tempfile.mkstemp(
        dir=destination.parent, prefix=".rodokmen-update-", suffix=".tmp"
    )
    os.close(fd)
    tmp_path = Path(raw_tmp)
    digest = hashlib.sha256()
    downloaded = 0
    header = b""

    try:
        request = Request(asset_url, headers=_github_headers())
        with opener(request, timeout=timeout) as response, tmp_path.open("wb") as out:
            header_size = response.headers.get("Content-Length") if hasattr(response, "headers") else None
            total = int(header_size) if header_size and str(header_size).isdigit() else release.asset_size
            while True:
                if should_cancel is not None and should_cancel():
                    raise RuntimeError("Stahování aktualizace bylo zrušeno.")
                chunk = response.read(_DOWNLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                if len(header) < 2:
                    header += chunk[: 2 - len(header)]
                out.write(chunk)
                digest.update(chunk)
                downloaded += len(chunk)
                if on_progress is not None:
                    on_progress(downloaded, total)

        if downloaded < min_bytes:
            raise ValueError("Stažený soubor aktualizace je nečekaně malý nebo poškozený.")
        if verify_pe_header and header != b"MZ":
            raise ValueError("Stažený soubor není platný spustitelný soubor Windows (.exe).")
        if expected_sha256 is not None and digest.hexdigest().lower() != expected_sha256:
            raise ValueError("Kontrolní součet (SHA-256) stažené aktualizace nesouhlasí.")

        os.replace(tmp_path, destination)
        return destination
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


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
    lines = [
        "@echo off",
        "chcp 65001 >nul",
        "setlocal",
        "set /a WAIT_TRIES=0",
        ":wait_exit",
        f'tasklist /FI "PID eq {int(pid)}" 2>nul | find /I "{int(pid)}" >nul',
        "if errorlevel 1 goto replace_exe",
        "set /a WAIT_TRIES+=1",
        "if %WAIT_TRIES% GEQ 45 goto replace_exe",
        "ping -n 2 127.0.0.1 >nul",
        "goto wait_exit",
        ":replace_exe",
        "set /a MOVE_TRIES=0",
        ":try_move",
        f"move /Y {staged} {target} >nul 2>&1",
        "if not errorlevel 1 goto relaunch",
        "set /a MOVE_TRIES+=1",
        "if %MOVE_TRIES% GEQ 20 goto cleanup",
        "ping -n 2 127.0.0.1 >nul",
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
    """Spawn a detached helper script that replaces ``target_exe`` after this process exits."""
    current_exe = (target_exe or Path(sys.executable)).resolve()
    current_pid = os.getpid() if pid is None else pid
    directory = script_dir or Path(tempfile.gettempdir())
    directory.mkdir(parents=True, exist_ok=True)
    script_path = directory / f"rodokmen_update_{current_pid}.cmd"
    script_text = build_windows_update_script(
        pid=current_pid,
        staged_exe=staged_exe.resolve(),
        target_exe=current_exe,
        reopen_file=reopen_file.resolve() if reopen_file is not None else None,
    )
    script_path.write_text(script_text, encoding="utf-8")

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(
        subprocess, "DETACHED_PROCESS", 0x00000008
    )
    spawner(
        ["cmd.exe", "/c", str(script_path)],
        close_fds=True,
        creationflags=creationflags,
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
