@echo off
setlocal EnableDelayedExpansion
title Voice Assistant — Build

echo.
echo ================================================
echo   Voice Assistant — Build Script (Emergency Fix)
echo ================================================
echo.

REM ── 0. Kill running instances ────────────────────
echo [*] Closing running instances of Voice Assistant...
taskkill /F /IM VoiceAssistant.exe >nul 2>&1
taskkill /F /IM VoiceAssistant_v2.exe >nul 2>&1
timeout /t 1 /nobreak >nul

REM ── 1. Install / check PyInstaller ───────────────
pip show pyinstaller >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [*] Installing PyInstaller...
    pip install pyinstaller
    if %ERRORLEVEL% neq 0 ( echo [FAIL] pip install failed & pause & exit /b 1 )
)
echo [OK] PyInstaller found

REM ── 2. Generate exe icon ─────────────────────────
echo [*] Generating icon.ico...
python make_icon.py
if %ERRORLEVEL% neq 0 ( echo [FAIL] make_icon.py failed & pause & exit /b 1 )

REM ── 3. Resolve package paths ─────────────────────
for /f "tokens=*" %%P in ('python -c "import customtkinter,os;print(os.path.dirname(customtkinter.__file__))"') do set CTK_PATH=%%P
for /f "tokens=*" %%P in ('python -c "import edge_tts,os;print(os.path.dirname(edge_tts.__file__))"') do set EDGETTS_PATH=%%P

echo [OK] customtkinter : %CTK_PATH%
echo [OK] edge_tts      : %EDGETTS_PATH%

REM ── 4. Clean previous build ──────────────────────
if exist build   rmdir /s /q build
if exist VoiceAssistant.spec del VoiceAssistant.spec

REM ── 5. Run PyInstaller ───────────────────────────
echo.
echo [*] Building...
echo.

python -m PyInstaller ^
    --onefile ^
    --noconsole ^
    --name VoiceAssistant_v2 ^
    --icon icon.ico ^
    --add-data "%CTK_PATH%;customtkinter" ^
    --add-data "%EDGETTS_PATH%;edge_tts" ^
    --hidden-import pynput.keyboard._win32 ^
    --hidden-import pynput.mouse._win32 ^
    --hidden-import pyperclip ^
    --hidden-import tkinter ^
    --hidden-import tkinter.ttk ^
    main.py

REM ── 6. Result ─────────────────────────────────────
if %ERRORLEVEL% == 0 (
    echo.
    echo ================================================
    echo   Build successful!
    echo   dist\VoiceAssistant_v2.exe
    echo ================================================
    echo.
    dir dist\VoiceAssistant_v2.exe
) else (
    echo.
    echo ================================================
    echo   Build FAILED — see output above
    echo ================================================
)

endlocal
pause
