"""Public SDK and skill-local command line."""

import argparse
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import zipfile

from . import __version__, pack, workflow
from .project import entry_document, initialize, scaffold, settings
from .run_cli import local_path, present, register_runtime, run_command


def command_parser(default_skill):
    p = argparse.ArgumentParser(
        prog=default_skill or "sdk",
        description="Author, package and run reviewed skill workflows.",
    )
    p.add_argument("--version", action="version", version=f"unskill {__version__}")
    p.add_argument(
        "--project",
        type=Path,
        default=Path.cwd(),
        help="project root (default: current directory)",
    )
    cmds = p.add_subparsers(dest="command", required=True)
    for name in ("init", "settings"):
        sub = cmds.add_parser(
            name,
            help="initialize a project"
            if name == "init"
            else "read or update project settings",
        )
        sub.add_argument("--name")
        sub.add_argument("--artifacts")
        sub.add_argument("--model", action="append", dest="models")
    sub = cmds.add_parser(
        "create", help="create a skill source with a working step and result template"
    )
    sub.add_argument("suffix")
    sub.add_argument(
        "--param",
        nargs=2,
        metavar=("NAME", "VALUE"),
        action="append",
        default=[],
        help="resolve a skill-name placeholder",
    )
    sub.add_argument("--version", default="1.0.0")
    sub.add_argument("--recipient", choices=("agent", "human"), default="human")
    sub = cmds.add_parser(
        "check", help="validate a skill source and its material paths"
    )
    sub.add_argument("source", type=Path)
    sub = cmds.add_parser("launcher", help="Print a standalone Python 3 script with its workflow implementation")
    sub.add_argument("source", type=Path)
    sub = cmds.add_parser("entry", help="Print the English SKILL.md router for the configured steps")
    sub.add_argument("source", type=Path)
    sub.add_argument("--description", required=True)
    for name in ("build", "build-sdk"):
        sub = cmds.add_parser(
            name, help="build an offline release with the pinned Python runtime"
        )
        if name == "build":
            sub.add_argument("source", type=Path)
        sub.add_argument("--output", type=Path, default=Path("_outdir"))
        sub.add_argument(
            "--init-repo",
            action="store_true",
            help="initialize an independent Git repository in the release directory",
        )
        sub.add_argument(
            "--python", type=Path, help="pinned standalone distribution directory"
        )
    sub = cmds.add_parser("install", help="install a local release archive")
    sub.add_argument("archive", type=Path)
    register_runtime(cmds, default_skill)
    from . import author, verification

    author.register(cmds)
    verification.register(cmds)
    return p


def dispatch(a):
    return present(execute(a))


def execute(a):
    project = a.project.resolve()
    a.project = project
    cmd = a.command
    if hasattr(a, "handler"):
        return a.handler(a)
    if cmd == "settings" and not any((a.name, a.artifacts, a.models)):
        return settings(project)
    if cmd in ("init", "settings"):
        return initialize(
            project, a.name, a.artifacts, a.models, update=cmd == "settings"
        )
    if cmd == "create":
        return scaffold(project, a.suffix, a.version, a.recipient, dict(a.param))
    if cmd == "launcher":
        from .standalone import launcher
        spec = workflow.load(local_path(project, a.source))
        sys.stdout.write(launcher(spec["name"], settings(project)))
        return None
    if cmd == "entry":
        spec = workflow.load(local_path(project, a.source))
        sys.stdout.write(entry_document(spec["name"], a.description, spec["steps"]))
        return None
    if cmd == "check":
        spec = workflow.load(local_path(project, a.source), authoring=True)
        workflow.customization(project, local_path(project, a.source), spec)
        return dict(
            name=spec["name"],
            version=spec["version"],
            steps=list(spec["steps"]),
            dependencies=spec["deps"],
        )
    if cmd in ("build", "build-sdk"):
        output = local_path(project, a.output)
        if cmd == "build":
            from .author import build_handoff

            source = local_path(project, a.source)
            inventories = {}
            graph = pack._graph(source.resolve())
            for identity, folder in graph.items():
                receipt = build_handoff(project, folder, required=False)
                inventories[identity] = receipt["files"] if receipt else None
            archive = pack.build(
                source,
                output,
                a.python,
                expected_inventories=inventories,
                expected_root=next(iter(graph)),
            )
        else:
            archive = pack.build_sdk(output, a.python)
        if a.init_repo:
            initialized = subprocess.run(
                ["git", "-C", str(output), "init", "--quiet"],
                capture_output=True,
                text=True,
            )
            if initialized.returncode:
                raise ValueError(
                    f"Release built, Git initialization failed: {initialized.stderr.strip()}"
                )
        return dict(
            archive=str(archive),
            sha256=pack.file_digest(archive),
            installer=str(output / "install.sh"),
        )
    if cmd == "install":
        return pack.install(local_path(project, a.archive), project)
    return run_command(a, project)


def main(argv=None, default_skill=None):
    args = command_parser(default_skill).parse_args(argv)
    try:
        result = dispatch(args)
        if result is not None:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, KeyError, sqlite3.Error, zipfile.BadZipFile) as exc:
        print(
            json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
