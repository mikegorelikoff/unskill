"""Commands shared by the author console and exported skill scripts."""
from contextlib import nullcontext
import json
from pathlib import Path
import sys
import uuid

from . import workflow
from .project import atomic, locked
from .runtime import Runtime


def register_runtime(cmds, default_skill):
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


def local_path(project, path):
    return path if path.is_absolute() else project / path


def present(result):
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


def run_command(a, project):
    cmd = a.command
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


