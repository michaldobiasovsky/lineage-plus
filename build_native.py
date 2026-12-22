"""Compile the _graph_routing_cpp C++17 extension in-place."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "_graph_routing_cpp.cpp"


def build_with_setuptools() -> bool:
    try:
        import setuptools  # noqa: F401
    except ImportError:
        return False
    subprocess.run(
        [sys.executable, str(ROOT / "setup.py"), "build_ext", "--inplace"],
        cwd=ROOT,
        check=True,
    )
    return True


def build_with_unix_compiler(*, stable_abi: bool = True) -> Path:
    compiler = (
        shutil.which("c++")
        or shutil.which("g++")
        or shutil.which("clang++")
        or ("/usr/bin/g++" if Path("/usr/bin/g++").exists() else None)
    )
    if not compiler:
        raise RuntimeError("No C++ compiler found (g++ / clang++).")
    include_dir = sysconfig.get_path("include")
    if stable_abi and sys.platform.startswith("linux"):
        output = ROOT / "_graph_routing_cpp.abi3.so"
    else:
        ext_suffix = sysconfig.get_config_var("EXT_SUFFIX") or ".so"
        output = ROOT / f"_graph_routing_cpp{ext_suffix}"
    cmd = [
        compiler,
        "-O3",
        "-std=c++17",
        "-shared",
        "-fPIC",
        "-fvisibility=hidden",
        f"-I{include_dir}",
    ]
    if stable_abi and sys.platform.startswith("linux"):
        cmd.append("-DPy_LIMITED_API=0x030B0000")
    cmd.extend([str(SOURCE), "-o", str(output)])
    if sys.platform == "darwin":
        cmd.extend(["-undefined", "dynamic_lookup"])
    subprocess.run(cmd, cwd=ROOT, check=True)
    print(f"Built {output.name}")
    return output


def main() -> None:
    if sys.platform.startswith("linux") and "--abi3" in sys.argv:
        build_with_unix_compiler(stable_abi=True)
        return
    if sys.platform.startswith("linux"):
        build_with_unix_compiler(stable_abi=True)
        return
    if build_with_setuptools():
        return
    if sys.platform == "win32":
        raise RuntimeError(
            "Pro kompilaci na Windows nainstalujte setuptools: pip install setuptools"
        )
    build_with_unix_compiler(stable_abi=False)


if __name__ == "__main__":
    main()
