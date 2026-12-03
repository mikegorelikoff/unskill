"""Storage and executable locations for the author console."""
import os
from .entrypoint import command
from .project import inside, settings
from .state import State


def open_state(project):
    if path := os.environ.get("SKILL_SDK_RUN_SOCKET"):
        from .review_client import HostStateClient
        return HostStateClient(path)
    return State(inside(project, ".skill-sdk/runs.sqlite3"), chat_owned=True)


def resolve(project, name, version):
    from .pack import resolve as installed
    return installed(project, name, version)


def project_settings(project):
    return settings(project) if (project / "sdk.kdl").exists() else {}


def python(project):
    return project / ".skill-sdk/python/bin/python3"


def child_env():
    return dict(os.environ, ACTIVE_SKILL_STATE_DIR=".skill-sdk")
