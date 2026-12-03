"""Public SDK and skill-local command line."""

import argparse
import uuid
import json
from contextlib import nullcontext
from pathlib import Path
import sqlite3
import subprocess
import sys
import zipfile

from . import __version__, pack, workflow
from .project import atomic, initialize, locked, scaffold, settings
from .runtime import Runtime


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
    sub = cmds.add_parser(
        "activate", help="start a new task on the active skill version"
    )
    sub.add_argument("--skill", default=default_skill, required=not default_skill)
    sub.add_argument("--task", required=True)
    sub.add_argument("--version", help="activate an exact installed version")
    sub.add_argument(
        "--activation-key", help="stable request ID for retryable activation"
    )
    sub.add_argument(
        "--set", nargs=2, metavar=("FIELD", "VALUE"), action="append", default=[]
    )
    sub = cmds.add_parser(
        "customize", help="set a persistent field default or page size"
    )
    sub.add_argument("--skill", default=default_skill, required=not default_skill)
    sub.add_argument("field")
    sub.add_argument("value")
    sub = cmds.add_parser("resume", help="resume by run ID or find unfinished tasks")
    sub.add_argument("run", nargs="?")
    sub.add_argument("--skill", default=default_skill)
    sub.add_argument("--task")
    sub.add_argument("--page", type=int)
    sub = cmds.add_parser("answer", help="answer the outstanding input question")
    sub.add_argument("run")
    sub.add_argument("value")
    sub = cmds.add_parser(
        "submit", help="submit exact UTF-8 Markdown or render template data"
    )
    sub.add_argument("run")
    sub.add_argument("step")
    choice = sub.add_mutually_exclusive_group(required=True)
    choice.add_argument("--file", type=Path)
    choice.add_argument("--data", type=Path, help="JSON object with template fields")
    sub = cmds.add_parser(
        "review", help="record an agent recipient decision on one version"
    )
    sub.add_argument("run")
    sub.add_argument("step")
    sub.add_argument("revision", type=int)
    sub.add_argument("decision", choices=("accept", "reject"))
    sub.add_argument("--reason", default="")
    chat = cmds.add_parser("chat-review", help="record an explicit chat reply for the displayed revision")
    chat.add_argument("run")
    chat.add_argument("step")
    chat.add_argument("revision",type=int)
    chat.add_argument("decision",choices=("accept","reject","unfreeze"))
    chat.add_argument("--sha256",required=True)
    chat.add_argument("--reply",required=True)
    conflict = cmds.add_parser(
        "conflict", help="flag or inspect conflicts between frozen section versions"
    )
    ops = conflict.add_subparsers(dest="conflict_action", required=True)
    ops.add_parser("list").add_argument("run")
    resolve = ops.add_parser("resolve")
    resolve.add_argument("run")
    resolve.add_argument("conflict_id")
    resolve.add_argument("left_revision",type=int)
    resolve.add_argument("right_revision",type=int)
    resolve.add_argument("--reply",required=True)
    flag = ops.add_parser("flag")
    flag.add_argument("run")
    for side in ("left", "right"):
        flag.add_argument("--" + side + "-step", required=True)
        flag.add_argument("--" + side + "-revision", required=True, type=int)
        flag.add_argument("--" + side + "-excerpt", required=True)
    flag.add_argument("--reason", required=True)
    sub = cmds.add_parser(
        "journal", help="show timestamped decisions and changes for a task"
    )
    sub.add_argument("run")
    sub = cmds.add_parser(
        "final", help="emit the checked final Markdown as UTF-8 bytes"
    )
    sub.add_argument("run")
    sub.add_argument("--output", type=Path)
    from . import author, verification

    author.register(cmds)
    verification.register(cmds)
    return p


def local_path(project, path):
    return path if path.is_absolute() else project / path


def dispatch(a):
    result = execute(a)
    if not isinstance(result, dict):
        return result
    if result.get("status") in ("choose_new", "choose_default", "confirm_change"):
        result.update(
            page=1,
            pages=1,
            limit=2,
            options=[
                dict(letter="A", description="Yes"),
                dict(letter="B", description="No"),
            ],
        )
    if result.get("options"):
        page, pages = result.get("page", 1), result.get("pages", 1)
        lines = [f"Page {page} of {pages}"] if pages > 1 else []
        lines.extend(
            f"- [{row['letter']}] - {row['description']}" for row in result["options"]
        )
        if page > 1:
            lines.append(f"Previous page — {page - 1}")
        if page < pages:
            lines.append(f"Next page — {page + 1}")
        result["menu_markdown"] = "\n".join(lines)
    return result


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
    run = getattr(a, "run", None)
    guard = (
        locked(project, "run-" + run)
        if run
        else (locked(project) if cmd == "customize" else nullcontext())
    )
    with guard:
        rt = Runtime(project)
        if cmd == "activate":
            return rt.context(
                rt.start(
                    a.skill,
                    a.task,
                    version=a.version,
                    initial=dict(a.set),
                    activation_key=a.activation_key,
                )
            )
        if cmd == "customize":
            root, spec = rt.pack(a.skill)
            _, options, _ = workflow.customization(project, root, spec)
            if options.get(a.field) and a.value not in options[a.field]:
                raise ValueError(f"Unknown option {a.value} for {a.field}")
            return workflow.customize(project, a.skill, a.field, a.value)
        if cmd == "resume":
            if a.run:
                return rt.context(a.run, a.page)
            if not a.skill:
                raise ValueError("Provide a run ID or --skill")
            root, spec = rt.pack(a.skill)
            _, _, limit = workflow.customization(project, root, spec)
            results = rt.state.runs(a.skill, a.task, page=a.page or 1, limit=limit)
            if results["count"] == 1:
                return rt.context(results["runs"][0]["run_id"])
            rows = [
                {k: row[k] for k in ("run_id", "task", "step_id", "updated", "version")}
                for row in results.pop("runs")
            ]
            for i, row in enumerate(rows):
                row["letter"] = workflow.letter(i)
                row["description"] = (
                    f"{row['task']} · {row['step_id']} · {row['updated']}"
                )
            reply = dict(
                results,
                status="choose_run" if rows else "no_matching_run",
                options=rows,
            )
            if not rows and a.task:
                reply["other_unfinished"] = rt.state.runs(a.skill, limit=1)["count"]
            return reply
        if cmd == "answer":
            return rt.answer(a.run, a.value)
        if cmd == "submit":
            if a.file:
                return rt.submit(
                    a.run,
                    a.step,
                    text=local_path(project, a.file).read_bytes().decode(),
                )
            return rt.submit(
                a.run, a.step, data=json.loads(local_path(project, a.data).read_bytes())
            )
        if cmd == "chat-review":
            if not getattr(rt.state,"chat_owned",False) or not a.reply.strip():
                raise ValueError("An explicit reply in the local chat is required")
            event = uuid.uuid5(uuid.NAMESPACE_URL,json.dumps([a.run,a.step,a.revision,a.sha256,a.decision,a.reply]))
            rt.state.host_decide(a.run,a.step,a.revision,a.decision,message_id=str(event),
                                 client="chat",sha256=a.sha256,reason=a.reply)
            return rt.context(a.run)
        if cmd == "review":
            rt.state.review(a.run, a.step, a.revision, a.decision, a.reason)
            return rt.context(a.run)
        if cmd == "conflict":
            if a.conflict_action == "list":
                return rt.state.conflicts(a.run)
            if a.conflict_action == "resolve":
                if not getattr(rt.state,"chat_owned",False):
                    raise ValueError("Use the configured review host for this run")
                return rt.state.host_resolve_conflict(a.run,a.conflict_id,a.left_revision,a.right_revision,
                          a.reply,message_id=str(uuid.uuid4()),client="chat")
            return rt.state.flag_conflict(
                a.run,
                a.left_step,
                a.left_revision,
                a.left_excerpt,
                a.right_step,
                a.right_revision,
                a.right_excerpt,
                a.reason,
            )
        if cmd == "journal":
            return rt.state.journal(a.run)
        if cmd == "final":
            text = rt.final(a.run)
            if a.output:
                atomic(local_path(project, a.output), text)
                return dict(
                    path=str(local_path(project, a.output)), bytes=len(text.encode())
                )
            sys.stdout.buffer.write(text.encode())
            return None
    raise ValueError(f"Unknown command {cmd}")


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
