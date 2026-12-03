"""Filesystem conventions embedded in a standalone skill."""
import os
from pathlib import Path
import sys

from . import kdl
from .project import private_path, slug
from .state import State


def open_state(project):
    return State(private_path(project, "runs.sqlite3"), chat_owned=True)


def resolve(project, name, version):
    slug(name)
    current = Path(os.environ["ACTIVE_SKILL_DIRECTORY"])
    library = Path(os.environ["ACTIVE_SKILL_LIBRARY"])
    candidates = [current]
    for base in (library / "dependencies", library.parent, library.parent.parent):
        if version:
            if not isinstance(version, str) or not version or Path(version).name != version or version in (".", ".."):
                raise ValueError("Invalid skill version")
            candidates.append(base / name / version)
        candidates.append(base / name)
    for folder in candidates:
        if (folder / "config.kdl").is_file():
            nodes = kdl.read(folder / "config.kdl")
            identity = {n.name: n.args[0] for n in nodes if n.name in ("name", "version") and n.args}
            if identity.get("name") == name and (not version or version == identity.get("version")):
                return folder
    raise ValueError(f"Cannot locate skill {name} {version or ''} in this distribution")


def command(root, name, project):
    return [sys.executable, str(root / "scripts" / (slug(name) + ".py"))]


def python(project):
    return sys.executable


def child_env():
    return os.environ.copy()
