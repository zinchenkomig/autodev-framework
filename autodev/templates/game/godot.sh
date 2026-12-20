#!/bin/sh
# Runs the Godot this project is pinned to (.godot-version). The first call downloads it, with
# the Web export templates, into ~/.cache/godot-pinned; the Dockerfile and CI use the same script,
# so the game is built by one version everywhere. Linux x86_64 only: on your own machine use the
# editor of the same version.
set -eu

version=$(cat "$(dirname "$0")/.godot-version")
release=https://github.com/godotengine/godot/releases/download/$version-stable
bin=$HOME/.cache/godot-pinned/$version/godot
templates=${XDG_DATA_HOME:-$HOME/.local/share}/godot/export_templates/$version.stable

# unzip <archive> <member> <directory>: one member, without its path inside the archive
extract() {
  if command -v unzip >/dev/null; then
    unzip -qjo "$1" "$2" -d "$3"
  else
    python3 -c 'import sys, zipfile
z = zipfile.ZipFile(sys.argv[1]); name = sys.argv[2]
open(sys.argv[3] + "/" + name.rsplit("/", 1)[-1], "wb").write(z.read(name))' "$1" "$2" "$3"
  fi
}

# Downloads go to a temporary directory and are moved into place whole, so two runs at once
# (agents working in parallel) never see half a file.
if [ ! -x "$bin" ] || [ ! -f "$templates/web_nothreads_release.zip" ]; then
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  if [ ! -x "$bin" ]; then
    echo "Downloading Godot $version…" >&2
    curl -fsSL --retry 3 -o "$tmp/godot.zip" "$release/Godot_v$version-stable_linux.x86_64.zip"
    extract "$tmp/godot.zip" "Godot_v$version-stable_linux.x86_64" "$tmp"
    chmod +x "$tmp/Godot_v$version-stable_linux.x86_64"
    mkdir -p "$(dirname "$bin")"
    mv "$tmp/Godot_v$version-stable_linux.x86_64" "$bin"
  fi
  if [ ! -f "$templates/web_nothreads_release.zip" ]; then
    echo "Downloading the Web export templates of Godot $version (1.3 GB, once)…" >&2
    curl -fsSL --retry 3 -o "$tmp/templates.tpz" "$release/Godot_v$version-stable_export_templates.tpz"
    extract "$tmp/templates.tpz" templates/web_nothreads_debug.zip "$tmp"
    extract "$tmp/templates.tpz" templates/web_nothreads_release.zip "$tmp"
    mkdir -p "$templates"
    mv "$tmp/web_nothreads_debug.zip" "$templates/"
    mv "$tmp/web_nothreads_release.zip" "$templates/"
  fi
  rm -rf "$tmp"
  trap - EXIT
fi

exec "$bin" "$@"
