"""Shell entry point for a packaged skill. The installer records its runtime pin."""
from pathlib import Path


# A package authored with the original Python interface keeps its own behavior.
LEGACY_SHELL_ENTRY = """#!/bin/sh
set -eu
skill=$(CDPATH= cd -P -- "$(dirname -- "$0")/.." && pwd -P)
base=$(CDPATH= cd -P -- "$skill/../../.." && pwd -P)
name=$(basename "$(dirname "$skill")")
exec "$base/python/bin/python3" -IB "$skill/scripts/$name.py" --project "$(dirname "$base")" "$@"
"""


def command(root, name, project):
    shell = root / "scripts" / (name + ".sh")
    if shell.is_file():
        return ["/bin/sh", str(shell)]
    return [str(Path(project) / ".skill-sdk/python/bin/python3"), "-IB",
            str(root / "scripts" / (name + ".py"))]
