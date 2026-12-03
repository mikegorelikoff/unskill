#!/bin/sh
set -eu
[ "$(uname -sm)" = "Darwin arm64" ] || { echo 'macOS arm64 required' >&2; exit 1; }
release=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
archive="$release/skill-sdk-macos-arm64.zip"
[ "$(shasum -a 256 "$archive" | cut -d' ' -f1)" = '90f024c3bb422d6dc7cf028b2c7754750f196302b3ff535ef94e0404a96fbf2a' ] || { echo 'Archive checksum mismatch' >&2; exit 1; }
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
unzip -qq "$archive" 'python/*' 'sdk/*' -d "$stage"
chmod +x "$stage/python/bin/python3.13"
"$stage/python/bin/python3.13" -IB -c 'import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); from skill_sdk.pack import install; print(install(Path(sys.argv[2]),Path(sys.argv[3])))' "$stage/sdk" "$archive" "${1:-.}"
