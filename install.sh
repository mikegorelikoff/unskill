#!/bin/sh
set -eu
[ "$(uname -sm)" = "Darwin arm64" ] || { echo 'macOS arm64 required' >&2; exit 1; }
release=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
archive="$release/skill-sdk-macos-arm64.zip"
[ "$(shasum -a 256 "$archive" | cut -d' ' -f1)" = 'd6041b56c8c23944fc434369a1088759f7b39be091cba0567d5a399d7dce1fee' ] || { echo 'Archive checksum mismatch' >&2; exit 1; }
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
unzip -qq "$archive" 'python/*' 'sdk/*' -d "$stage"
chmod +x "$stage/python/bin/python3.13"
"$stage/python/bin/python3.13" -IB -c 'import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); from skill_sdk.pack import install; print(install(Path(sys.argv[2]),Path(sys.argv[3])))' "$stage/sdk" "$archive" "${1:-.}"
