"""Build configuration for the optional C++17 graph routing extension."""

from __future__ import annotations

import sys
from setuptools import Extension, setup


extra_compile_args = (
    ["/O2", "/std:c++17", "/EHsc"]
    if sys.platform == "win32"
    else ["-O3", "-std=c++17", "-fvisibility=hidden"]
)

setup(
    name="rodokmen-plus-native",
    version="1.0.0",
    ext_modules=[
        Extension(
            "_graph_routing_cpp",
            sources=["_graph_routing_cpp.cpp"],
            language="c++",
            extra_compile_args=extra_compile_args,
        )
    ],
)
