"""Build a Lineage+ Flatpak bundle or render a git-pinned Flatpak manifest."""

from __future__ import annotations

import argparse
from datetime import date
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from version import APP_VERSION, GITHUB_REPO

ROOT = Path(__file__).resolve().parent
FLATPAK_APP_ID = "net.dobiasovsky.lineageplus"
FLATPAK_REPO_URL = "https://flatpak.dobiasovsky.net/"
MANIFEST_TEMPLATE = ROOT / "packaging" / "flatpak" / f"{FLATPAK_APP_ID}.yaml"
FLATPAKREF_PATH = ROOT / "packaging" / "flatpak" / f"{FLATPAK_APP_ID}.flatpakref"
DIST_DIR = ROOT / "dist"


def render_git_manifest(
    *,
    version: str,
    tag: str,
    commit: str,
    release_date: str | None = None,
    repo_url: str = f"https://github.com/{GITHUB_REPO}.git",
) -> str:
    """Return the Flatpak manifest pinned to a git tag/commit and stamped version."""
    text = MANIFEST_TEMPLATE.read_text(encoding="utf-8")
    rel_date = release_date or date.today().isoformat()
    stamp_cmd = (
        f'      - python3 -c \'import pathlib, re; '
        f'p = pathlib.Path("version.py"); '
        f'p.write_text(re.sub(r"APP_VERSION\\s*=\\s*\\"[^\\"]*\\"", '
        f'"APP_VERSION = \\"{version}\\"", p.read_text(encoding="utf-8")), encoding="utf-8"); '
        f'm = pathlib.Path("packaging/flatpak/{FLATPAK_APP_ID}.metainfo.xml"); '
        f'm.write_text(re.sub(r"<release version=\\"[^\\"]*\\" date=\\"[^\\"]*\\"", '
        f'"<release version=\\"{version}\\" date=\\"{rel_date}\\"", '
        f'm.read_text(encoding="utf-8"), count=1), encoding="utf-8")\'\n'
    )
    marker = "      - python3 build_native.py --abi3\n"
    if marker not in text:
        raise ValueError("Manifest template is missing the build_native.py step.")
    text = text.replace(marker, stamp_cmd + marker, 1)

    dir_source_block = re.compile(
        r"    sources:\n      - type: dir\n        path: \.\./\.\.\n(?:        skip:\n(?:          - .*\n)+)?",
        re.MULTILINE,
    )
    git_source_block = (
        "    sources:\n"
        "      - type: git\n"
        f"        url: {repo_url}\n"
        f"        tag: {tag}\n"
        f"        commit: {commit}\n"
    )
    updated, count = dir_source_block.subn(git_source_block, text, count=1)
    if count != 1:
        raise ValueError("Could not locate local dir source block in manifest template.")
    return updated


def build_flatpak_bundle(
    *,
    version: str = APP_VERSION,
    output_dir: Path = DIST_DIR,
    install_deps_from: str = "flathub",
    state_dir: Path | None = None,
) -> tuple[Path, Path]:
    """Build the Flatpak and export a single-file .flatpak bundle + .sha256."""
    if not shutil.which("flatpak-builder") or not shutil.which("flatpak"):
        raise RuntimeError(
            "Both 'flatpak' and 'flatpak-builder' are required to build the Flatpak."
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    bundle_name = f"LineagePlus-{version}-Linux-x86_64.flatpak"
    bundle_path = output_dir / bundle_name
    sha_path = output_dir / f"{bundle_name}.sha256"

    with tempfile.TemporaryDirectory(prefix="lineage-flatpak-") as tmp:
        tmp_path = Path(tmp)
        build_dir = tmp_path / "build-dir"
        repo_dir = tmp_path / "repo"
        builder_cmd = [
            "flatpak-builder",
            "--user",
            f"--install-deps-from={install_deps_from}",
            f"--repo={repo_dir}",
            "--force-clean",
        ]
        if state_dir is not None:
            builder_cmd.append(f"--state-dir={state_dir}")
        builder_cmd.extend([str(build_dir), str(MANIFEST_TEMPLATE)])
        subprocess.run(builder_cmd, cwd=ROOT, check=True)

        subprocess.run(
            [
                "flatpak",
                "build-bundle",
                str(repo_dir),
                str(bundle_path),
                FLATPAK_APP_ID,
                "master",
                f"--runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo",
            ],
            cwd=ROOT,
            check=True,
        )

    digest = hashlib.sha256(bundle_path.read_bytes()).hexdigest()
    sha_path.write_text(f"{digest}  {bundle_name}\n", encoding="utf-8")
    return bundle_path, sha_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Build or render Lineage+ Flatpak.")
    parser.add_argument("--version", default=APP_VERSION, help="Application version.")
    parser.add_argument(
        "--render-manifest",
        action="store_true",
        help="Render a git-pinned Flatpak manifest for dobiasovsky-apps instead of building.",
    )
    parser.add_argument("--tag", help="Git tag for --render-manifest (e.g. v0.0.14).")
    parser.add_argument("--commit", help="Git commit SHA for --render-manifest.")
    parser.add_argument("--output", type=Path, help="Output path for --render-manifest.")
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=None,
        help="Optional flatpak-builder cache state directory.",
    )
    args = parser.parse_args()

    if args.render_manifest:
        if not args.tag or not args.commit:
            parser.error("--render-manifest requires both --tag and --commit.")
        rendered = render_git_manifest(
            version=args.version,
            tag=args.tag,
            commit=args.commit,
        )
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(rendered, encoding="utf-8")
            print(f"Wrote {args.output}")
        else:
            print(rendered, end="")
        return

    bundle_path, sha_path = build_flatpak_bundle(
        version=args.version, state_dir=args.state_dir
    )
    print(f"Built {bundle_path}")
    print(f"SHA-256: {sha_path}")


if __name__ == "__main__":
    main()
