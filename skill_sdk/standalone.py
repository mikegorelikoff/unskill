"""Export readable runtime sources inside a single Python 3 script."""
import ast
import inspect
import json
from pathlib import Path

from . import project


MAIN = """
def main():
    entry = Path(__file__).absolute().parent.parent
    actual = entry.resolve()
    project = entry.parents[2] if entry.parent.name == "skills" and entry.parent.parent.name == ".agents" else Path.cwd()
    os.environ["ACTIVE_SKILL_DIRECTORY"] = str(actual)
    os.environ.setdefault("ACTIVE_SKILL_LIBRARY", str(actual))
    os.environ.setdefault("ACTIVE_SKILL_PROJECT", str(project))
    sys.path.insert(0, str(actual / ".vendor"))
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
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


def link_modules(modules):
    """Resolve local imports at export time, preserving readable Python source."""
    bodies = []
    aliases = {}
    definitions = set()
    for module, source in modules.items():
        tree = ast.parse(source)
        imports = {}
        changes = []
        lines = source.splitlines(keepends=True)
        for node in tree.body:
            names = [node.name] if isinstance(node, (ast.ClassDef, ast.FunctionDef)) else []
            if isinstance(node, ast.Assign):
                names.extend(t.id for t in node.targets if isinstance(t, ast.Name))
            for name in names:
                if name in definitions:
                    raise ValueError(f"Duplicate standalone runtime definition: {name}")
                definitions.add(name)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.level or node.module == "__future__"):
                for entry in node.names:
                    if node.level and not node.module:
                        imports[entry.asname or entry.name] = entry.name
                    elif node.level and entry.asname:
                        aliases[entry.asname] = entry.name
                changes.append((node, ""))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in imports:
                name = imports[node.value.id] + "_" + node.attr
                aliases[name] = node.attr
                changes.append((node, name))
        for node, replacement in sorted(changes, key=lambda x: (x[0].lineno, x[0].col_offset), reverse=True):
            if node.lineno != node.end_lineno:
                raise ValueError("Unsupported multiline local import or qualified name in standalone runtime")
            idx = node.lineno - 1
            raw = lines[idx].encode()
            lines[idx] = (raw[:node.col_offset] + replacement.encode() + raw[node.end_col_offset:]).decode()
        bodies.append("".join(lines).strip())
    for alias, original in sorted(aliases.items()):
        if original not in definitions or alias in definitions:
            raise ValueError(f"Unresolved standalone symbol {alias} = {original}")
        bodies.append(f"{alias} = {original}")
    return "\n\n".join(bodies)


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
    header = "#!/usr/bin/env python3\nfrom __future__ import annotations\nimport argparse\n"
    return header + "skill_name = " + json.dumps(name) + "\n\n" + link_modules(modules) + "\n" + MAIN
