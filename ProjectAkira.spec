# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller one-folder build for Project Akira on Windows."""

from __future__ import annotations

import os
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
    copy_metadata,
)

ROOT = Path(SPECPATH).resolve()
CONSOLE = os.environ.get("AKIRA_BUILD_CONSOLE", "0") == "1"


def optional_collect(function, package: str):
    try:
        return function(package)
    except Exception:
        return []


def collect_numba_runtime_submodules(package: str):
    """Collect Numba runtime modules without its large test suites."""

    return collect_submodules(
        package,
        filter=lambda name: not (
            name == "numba.tests"
            or name.startswith("numba.tests.")
            or name == "numba.cuda.tests"
            or name.startswith("numba.cuda.tests.")
        ),
    )


datas = [
    (str(ROOT / "web"), "web"),
    (str(ROOT / "LICENSE"), "."),
    (str(ROOT / "NOTICE"), "."),
]
datas += optional_collect(collect_data_files, "webview")
datas += optional_collect(copy_metadata, "pywebview")
# Required by the speech detector on both final and preview passes.
datas += collect_data_files("faster_whisper", includes=["assets/*.onnx"])
datas += optional_collect(copy_metadata, "faster-whisper")
datas += optional_collect(copy_metadata, "ctranslate2")


# Internal RVC is imported through importlib only when enabled, so PyInstaller
# cannot discover its runtime or metadata from the normal static import graph.
for distribution in (
    "infer-rvc-python",
    "torch",
    "torchaudio",
    "fairseq",
    "faiss-cpu",
    "librosa",
    "torchcrepe",
    "praat-parselmouth",
    "pyworld",
    "soundfile",
    "omegaconf",
    "hydra-core",
):
    datas += optional_collect(copy_metadata, distribution)

binaries = []
# Do not collect nvidia.* or torch explicitly here. On Windows, the CUDA
# libraries needed by PyTorch are already bundled under torch/lib and the
# maintained PyInstaller torch hook collects them. Explicit collection
# creates multi-gigabyte duplicate copies in the release folder.
for package in (
    "ctranslate2",
    "av",
    "onnxruntime",

    # Native libraries used by the optional in-process RVC runtime.
    "torchaudio",
    "faiss",
    "parselmouth",
    "pyworld",
    "soundfile",
    "llvmlite",):
    binaries += optional_collect(collect_dynamic_libs, package)

hiddenimports = [
    # The desktop launcher gives Uvicorn this module as the dynamic import
    # string ``app.api:app``, so PyInstaller cannot discover it statically.
    "app.api",
    # Uvicorn selects these implementations dynamically.
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    # Windows desktop integrations selected at runtime.
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "pystray._win32",
    "pyttsx3.drivers.sapi5",
    "PIL.Image",
    "PIL.ImageDraw",
    # Imported dynamically by packaged PyTorch/RVC code.
    "torch.testing",
]
for package in (
    "webview",
    "faster_whisper",
    "ctranslate2",
    "huggingface_hub",
    "tokenizers",
    "pythonosc",

    # RVC and Fairseq contain conditional and function-local imports that are
    # invisible to PyInstaller unless their submodules are collected explicitly.
    "infer_rvc_python",
    "fairseq",
    "hydra",
    "omegaconf",
    "torchcrepe",
    "librosa",
):
    hiddenimports += optional_collect(collect_submodules, package)

# Librosa and the RVC pitch pipeline use Numba modules that are imported
# dynamically. Keep the runtime modules, but exclude Numba's large test trees.
hiddenimports += optional_collect(collect_numba_runtime_submodules, "numba")

# pywebview can see multiple optional GUI toolkits in a developer environment.
# Project Akira uses the native Windows backend, so avoid bundling unused Qt,
# GTK, Cocoa, and CEF runtimes if they happen to be installed.
excludes = [
    "tkinter",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "qtpy",
    "gi",
    "cocoa",
    "cefpython3",
    "numba.tests",
    "numba.cuda.tests",
    "fairseq.examples",
    "fairseq.test_utils",
    "torch.utils.tensorboard",
]

a = Analysis(
    [str(ROOT / "desktop.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=sorted(set(hiddenimports)),
    hookspath=["pyinstaller_hooks"],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ProjectAkira",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=CONSOLE,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ProjectAkira",
)
