"""Export readable runtime sources inside a single executable shell script."""
import inspect
import json
from pathlib import Path

from . import project


BOOTSTRAP = '''import argparse
import importlib.abc
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys

class EmbeddedModules(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "skillrun" or fullname in sources:
            return importlib.util.spec_from_loader(fullname, self, is_package=fullname == "skillrun")
    def create_module(self, spec):
        return None
    def exec_module(self, module):
        source = sources.get(module.__name__, "")
        exec(compile(source, module.__name__, "exec"), module.__dict__)

sys.meta_path.insert(0, EmbeddedModules())
sys.path.insert(0, str(Path(os.environ["ACTIVE_SKILL_DIRECTORY"]) / ".vendor"))
from skillrun.run_cli import present, register_runtime, run_command
parser = argparse.ArgumentParser(prog=skill_name)
parser.add_argument("--project", type=Path, default=Path(os.environ["ACTIVE_SKILL_PROJECT"]))
register_runtime(parser.add_subparsers(dest="command", required=True), skill_name)
args = parser.parse_args()
try:
    result = present(run_command(args, args.project.resolve()))
    if result is not None:
        print(json.dumps(result, ensure_ascii=False, indent=2))
except (ValueError, KeyError, OSError, sqlite3.Error) as error:
    print(json.dumps({"status":"error","error":str(error)}, ensure_ascii=False), file=sys.stderr)
    sys.exit(1)
'''


def literal(source):
    # Keep module code directly readable, including backslashes and indentation.
    for delimiter in ("\x27\x27\x27", '"""'):
        if delimiter not in source:
            return "r" + delimiter + source + delimiter
    return repr(source)


def launcher(name, settings):
    root = Path(__file__).parent
    modules = {key: (root / (key + ".py")).read_text() for key in
               ("constraints", "conflicts", "state", "kdl", "workflow", "materials", "runtime", "run_cli")}
    helpers = (project.slug, project.inside, project.atomic, project.locked, project.entry_document)
    modules["project"] = """from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

def private_path(project, relative):
    return inside(project, Path(os.environ.get("ACTIVE_SKILL_STATE_DIR", ".skill-runs")) / relative)

def check_launcher_text(text):
    pass

def check_scripts(root, name):
    pass

""" + "\n\n".join(inspect.getsource(fn) for fn in helpers)
    modules["environment"] = (root / "portable_environment.py").read_text() + "\n\ndef project_settings(project):\n    return " + repr({k: settings[k] for k in ("name","models") if k in settings}) + "\n"
    modules["review_client"] = """def lookup(subject, digest):
    raise ValueError("This reference requires an external approval receipt. Distribute the reviewed current fragment with the skill.")
"""
    shell = """#!/bin/sh
set -eu
entry=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
ACTIVE_SKILL_DIRECTORY=$(CDPATH= cd -P -- "$entry" && pwd -P)
ACTIVE_SKILL_LIBRARY=${ACTIVE_SKILL_LIBRARY:-$ACTIVE_SKILL_DIRECTORY}
case "$entry" in
  */.agents/skills/*) project=$(CDPATH= cd -- "$entry/../../.." && pwd) ;;
  *) project=$PWD ;;
esac
ACTIVE_SKILL_PROJECT=${ACTIVE_SKILL_PROJECT:-$project}
export ACTIVE_SKILL_DIRECTORY ACTIVE_SKILL_LIBRARY ACTIVE_SKILL_PROJECT
python="$ACTIVE_SKILL_DIRECTORY/.runtime/bin/python3.13"
if [ ! -x "$python" ]; then python=python3; fi
exec "$python" -IB - "$@" <<'SKILL_RUNTIME_END'
"""
    sources = "".join(f'sources["skillrun.{key}"] = {literal(source)}\n' for key, source in modules.items())
    return shell + "sources = {}\nskill_name = " + json.dumps(name) + "\n" + sources + BOOTSTRAP + "SKILL_RUNTIME_END\n"
