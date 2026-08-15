# -*- mode: python ; coding: utf-8 -*-
# Full build. Torch is bundled on purpose: without it RUPunct cannot load, and
# the "restore punctuation" switch in Settings becomes a control that saves its
# state and silently does nothing — worse than not offering it at all.
# Also includes local Whisper (faster-whisper), Parakeet (onnx-asr),
# Piper TTS + RUAccent stress (onnxruntime), and edge-tts.
from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = [], [], []

for pkg in [
    "customtkinter", "edge_tts", "faster_whisper", "ctranslate2",
    "onnxruntime", "onnx_asr", "piper", "ruaccent", "razdel",
    "sounddevice", "miniaudio", "rapidfuzz", "transformers", "tokenizers",
]:
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

# torch is only imported inside functions in punctuation.py, so name it here
# rather than relying on static analysis to spot it. PyInstaller's built-in
# torch hook then pulls in the DLLs and data files.
hiddenimports += ["torch", "pyperclip", "tkinter", "tkinter.ttk", "numpy", "winreg"]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # torch itself stays in; only the sibling packages nothing here imports go.
    excludes=["torchaudio", "torchvision"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="VoiceAssistant",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=["icon.ico"],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="VoiceAssistant",
)
