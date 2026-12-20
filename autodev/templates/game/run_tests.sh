#!/bin/sh
# Runs the tests in tests/ without a window. The test framework (GUT) is fetched on the first
# run, a fixed version; it is not committed and not exported with the game.
set -eu
cd "$(dirname "$0")"

gut=9.7.1
if [ ! -d addons/gut ]; then
  mkdir -p addons
  curl -fsSL --retry 3 "https://github.com/bitwes/Gut/archive/refs/tags/v$gut.tar.gz" |
    tar -xz -C addons --strip-components=2 "Gut-$gut/addons/gut"
fi

# The import registers GUT's classes; its own output is noise.
./godot.sh --headless --import >/dev/null 2>&1 || true
./godot.sh --headless -s addons/gut/gut_cmdln.gd -gdir=res://tests -gexit
