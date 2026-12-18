#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
    python3 -m venv .venv
fi
source .venv/bin/activate
pip install -r requirements.txt pyinstaller

EXTRA_ARGS=()
if [ -f "bin/chdman" ]; then
    EXTRA_ARGS+=(--add-binary "bin/chdman:bin")
fi
if [ -f "bin/libSDL3.0.dylib" ]; then
    EXTRA_ARGS+=(--add-binary "bin/libSDL3.0.dylib:bin")
fi

pyinstaller --noconfirm --windowed --name "chdman++" \
    --collect-all customtkinter \
    "${EXTRA_ARGS[@]}" \
    main.py

echo "Build complete: dist/chdman++.app"
