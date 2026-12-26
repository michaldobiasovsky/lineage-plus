"""Build a Fedora RPM package for Lineage+ into dist/."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
from pathlib import Path
import platform
import shutil
import subprocess

from PIL import Image

from build_native import build_with_unix_compiler
from version import APP_VERSION

ROOT = Path(__file__).resolve().parent
PACKAGING_DIR = ROOT / "packaging" / "fedora"
APP_MODULES = (
    "main.py",
    "ui_icons.py",
    "ui_platform.py",
    "ui_graph_helpers.py",
    "ui_widgets.py",
    "ui_graph_view.py",
    "ui_person_editor.py",
    "ui_photos.py",
    "ui_dialogs.py",
    "genealogy.py",
    "graph_routing.py",
    "graph_cards.py",
    "pdf_export.py",
    "file_support.py",
    "i18n.py",
    "updater.py",
    "version.py",
)
VENDOR_PACKAGES = (
    "customtkinter",
    "darkdetect",
)


def _ignore_pycache(_directory: str, names: list[str]) -> list[str]:
    return [name for name in names if name == "__pycache__" or name.endswith((".pyc", ".pyo"))]


def _copy_vendor_package(package_name: str, vendor_dir: Path) -> None:
    spec = importlib.util.find_spec(package_name)
    if spec is None:
        raise RuntimeError(
            f'Package "{package_name}" is not installed in the current Python environment.'
        )
    if spec.submodule_search_locations:
        source_dir = Path(next(iter(spec.submodule_search_locations)))
        shutil.copytree(
            source_dir,
            vendor_dir / package_name,
            ignore=_ignore_pycache,
        )
    elif spec.origin:
        source_file = Path(spec.origin)
        shutil.copy2(source_file, vendor_dir / source_file.name)
    else:
        raise RuntimeError(f'Could not locate source files for package "{package_name}".')


def build_rpm(version: str = APP_VERSION) -> tuple[Path, Path]:
    if not shutil.which("rpmbuild"):
        raise RuntimeError(
            "rpmbuild was not found. Install it with: sudo dnf install rpm-build"
        )

    native_so = build_with_unix_compiler(stable_abi=True)
    if not native_so.is_file():
        raise RuntimeError("Failed to compile C++ module _graph_routing_cpp.abi3.so.")

    rpm_root = ROOT / "build" / "rpmbuild"
    stage_dir = rpm_root / "SOURCES" / "stage"
    if rpm_root.exists():
        shutil.rmtree(rpm_root)
    for sub in ("BUILD", "BUILDROOT", "RPMS", "SOURCES", "SPECS", "SRPMS", "TMP"):
        (rpm_root / sub).mkdir(parents=True, exist_ok=True)

    app_dir = stage_dir / "app"
    vendor_dir = app_dir / "vendor"
    desktop_dir = stage_dir / "desktop"
    app_dir.mkdir(parents=True, exist_ok=True)
    vendor_dir.mkdir(parents=True, exist_ok=True)
    desktop_dir.mkdir(parents=True, exist_ok=True)

    for filename in APP_MODULES:
        shutil.copy2(ROOT / filename, app_dir / filename)
    shutil.copy2(native_so, app_dir / native_so.name)
    shutil.copytree(ROOT / "assets", app_dir / "assets", ignore=_ignore_pycache)
    shutil.copytree(ROOT / "locales", app_dir / "locales", ignore=_ignore_pycache)

    for package_name in VENDOR_PACKAGES:
        _copy_vendor_package(package_name, vendor_dir)

    shutil.copy2(PACKAGING_DIR / "lineage-plus.desktop", desktop_dir / "lineage-plus.desktop")
    shutil.copy2(PACKAGING_DIR / "lineage-plus.xml", desktop_dir / "lineage-plus.xml")
    with Image.open(ROOT / "assets" / "lineage_plus.png") as icon_source:
        icon_256 = icon_source.convert("RGBA").resize((256, 256), Image.Resampling.LANCZOS)
        icon_256.save(desktop_dir / "lineage-plus.png", format="PNG")

    spec_file = PACKAGING_DIR / "lineage-plus.spec"
    rpm_version = version.lstrip("vV").replace("-", "~")
    subprocess.run(
        [
            "rpmbuild",
            "-bb",
            "--define",
            f"_topdir {rpm_root}",
            "--define",
            f"_tmppath {rpm_root / 'TMP'}",
            "--define",
            f"app_version {rpm_version}",
            "--define",
            f"stage_dir {stage_dir}",
            str(spec_file),
        ],
        cwd=ROOT,
        check=True,
    )

    built_rpms = sorted((rpm_root / "RPMS").rglob("*.rpm"))
    if not built_rpms:
        raise RuntimeError("rpmbuild did not produce an .rpm file.")
    built_rpm = built_rpms[0]

    dist_dir = ROOT / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    arch = platform.machine() or "x86_64"
    final_rpm = dist_dir / f"lineage-plus-{version}-1.{arch}.rpm"
    shutil.copy2(built_rpm, final_rpm)

    sha256 = hashlib.sha256(final_rpm.read_bytes()).hexdigest()
    checksum_file = final_rpm.with_name(final_rpm.name + ".sha256")
    checksum_file.write_text(f"{sha256}  {final_rpm.name}\n", encoding="ascii")
    print(f"Built {final_rpm}")
    print(f"SHA256: {sha256}")
    return final_rpm, checksum_file


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Fedora RPM package for Lineage+.")
    parser.add_argument("--version", default=APP_VERSION, help="Package version (default from version.py)")
    args = parser.parse_args()
    build_rpm(args.version)


if __name__ == "__main__":
    main()
