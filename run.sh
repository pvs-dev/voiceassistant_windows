#!/bin/bash
export GDK_BACKEND=x11
export DISPLAY=:0
export WAYLAND_DISPLAY=wayland-0

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/main.py" 2>&1 | tee /tmp/voice-assistant.log
