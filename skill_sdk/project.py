"""Project settings and repeatable skill scaffolding."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile, TemporaryDirectory


from .kdl import Node, dumps, read

START = "<!-- skill-sdk:start -->"
END = "<!-- skill-sdk:end -->"
GUIDE = f"""{START}
## Skill SDK

Run `.skill-sdk/bin/sdk author guide` when someone wants to create a skill.
Drive the conversation in the user's language. After each answer or approval,
perform the available work immediately, in the same turn. Keep going until
you reach an unanswered question, a required human review, a blocker, or the
final result. Ask the actual question in chat. Never wait for an "OK" to
start the next step. Use details already supplied and ask one question at a time.
Confirm the project-prefixed name, then use `author start`. On return, use
`author status` and `author show` to recover the exact pending version.
Draft brief sections and assemble the complete text with author assemble.
An explicit approval of the complete displayed brief covers all included section
versions. Record the original reply if that exact complete text was already
approved in the conversation. Do not poll for approvals again to backfill a log.
If coverage or text differs, show the change and ask about that difference. Write UX and architecture from that version. Link selected
stories to both. Write the full author source (about 12,000 words), review
each proposed placeholder independently and record the personalization review.
Agree on the map, record the decomposition using author guide decomposition, then review step contracts,
final response contract and package inventory. Use `author guide KEY` for the
current stage. Cite the conflicting excerpts and request reconciliation when
two requirements disagree. For human decisions, show the full version in this chat and wait for the user.
When they explicitly approve it, execute the returned after_explicit_reply arguments
with their actual words. For edits, revise the draft and show the new version.
Use action unfreeze with the user's explicit permission to reopen accepted text.
When a host is explicitly configured, use its returned review tool.

Write the actual output layout in templates/*.md. Use named placeholders
for every variable value (including localized headings), and #each for repeated
sections or list items. Put authoring instructions in steps/ and source facts
in references/. Bind each output template to a step. When a required option
selects a format, use a template path such as templates/{{{{platform}}}}.md.
Set submission="data" on output steps and submit their placeholder values via --data.

Keep the full author source in the artifact directory. Distill its rules into a separate
English steps/<step-id>.md for each configured step, including inputs, decisions,
checks and handoff. Keep localized examples and questions in the requested language.
Generate the packaged SKILL.md with sdk entry SOURCE --description DESCRIPTION.
Use sdk launcher SOURCE to export a standalone executable under scripts/<name>.py.
Remove any old wrapper that imports the author CLI before packaging.
Write skill instructions in English and localize user-facing content as requested.
Use the skill-local Python 3 script for all runtime commands in generated instructions.
For installed workflows, open the skill's SKILL.md, activate a task and read
the current step. Show the question followed by `menu_markdown` verbatim, including
the current page, each `- [A] - description` choice and the available page links.
Resolve the selected letter against the current page’s structured options. Submit
the result and resume the pending handoff. Show an outstanding review verbatim.
Deliver the exact Markdown returned by `final`.
{END}"""
DEFAULT_ARTIFACTS = "_outdir_arfiracts"


def slug(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[a-z0-9]+(?:-[a-z0-9]+)*", value
    ):
        raise ValueError(f"Expected lowercase hyphenated identifier, got {value!r}")
    return value


def inside(root, relative):
    root = Path(root).resolve()
    relative = Path(relative)
    path = (root / relative).resolve()
    if relative.is_absolute() or path == root or not path.is_relative_to(root):
        raise ValueError(f"Expected a path within {root}: {relative}")
    return path


def atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = tmp.name
        try:
            tmp.write(content.encode())
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            os.unlink(name)
            raise
    try:
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


@contextmanager
def locked(project, lock_name="settings"):
    path = private_path(project, f"{slug(lock_name)}.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def private_path(project, relative):
    return inside(project, Path(".skill-sdk") / relative)


def check_launcher_text(text):
    if ".skill-sdk/bin/sdk" in text or ".skill-sdk/python/bin/python" in text:
        raise ValueError("SKILL.md must invoke the skill-local scripts/<name>.py entry point")


def check_scripts(root, name):
    if (root / "scripts" / (name + ".sh")).exists():
        raise ValueError(f"Remove the obsolete scripts/{name}.sh wrapper. Launch the skill directly with python3.")
    if not (root / "scripts" / (name + ".py")).is_file():
        raise ValueError(f"Missing standalone Python script scripts/{name}.py")
    for path in (root / "scripts").rglob("*"):
        if path.is_file() and path.suffix in (".sh", ".py"):
            text = path.read_text()
            if re.search(r"\bskill_sdk\b|\.skill-sdk(?:/|\b)|\.sdk-revision\b", text):
                raise ValueError(f"{path.name} depends on the author SDK. Export a standalone launcher with sdk launcher SOURCE and remove obsolete wrapper scripts.")


def settings(project):
    out = {}
    for n in read(inside(project, "sdk.kdl")):
        if (
            n.name in out
            or n.name not in ("name", "artifacts", "models")
            or n.props
            or n.children
            or not n.args
        ):
            raise ValueError(f"Unexpected project setting {n.name}")
        if n.name != "models" and len(n.args) != 1:
            raise ValueError(f"{n.name} requires one value")
        out[n.name] = n.args if n.name == "models" else n.args[0]
    validate(project, out)
    return out


def validate(project, config):
    for key in ("name", "artifacts", "models"):
        if not config.get(key):
            raise ValueError(f"Missing project setting {key}")
    slug(config["name"])
    inside(project, config["artifacts"])
    if any(not isinstance(m, str) or not m.strip() for m in config["models"]):
        raise ValueError("Models must be nonempty names")


def initialize(project, name=None, artifacts=None, models=None, update=False):
    with locked(project):
        path = inside(project, "sdk.kdl")
        draft = inside(project, ".skill-sdk/setup.json")
        config = (
            settings(project)
            if path.exists()
            else (json.loads(draft.read_bytes()) if draft.is_file() else {})
        )
        for k, v in [("name", name), ("artifacts", artifacts), ("models", models)]:
            if v is not None and (update or not path.exists()):
                config[k] = v
        questions = [
            ("name", "What is your project called?", project.name),
            ("artifacts", "Where should working documents be stored?", DEFAULT_ARTIFACTS),
            ("models", "Which models may this project use?", None),
        ]
        for field, question, default in questions:
            if not config.get(field):
                atomic(draft, json.dumps(config, ensure_ascii=False))
                return dict(
                    status="needs_input",
                    field=field,
                    question=question,
                    default=default,
                    provided=config,
                )
        validate(project, config)
        agents = inside(project, "AGENTS.md")
        previous = agents.read_bytes().decode() if agents.exists() else ""
        if START in previous or END in previous:
            if (
                previous.count(START) != 1
                or previous.count(END) != 1
                or previous.index(START) >= previous.index(END)
            ):
                raise ValueError("Ambiguous SDK markers in AGENTS.md")
            left = previous.index(START)
            right = previous.index(END) + len(END)
            merged = previous[:left] + GUIDE + previous[right:]
        else:
            merged = previous + ("\n\n" if previous else "") + GUIDE + "\n"
        inside(project, config["artifacts"]).mkdir(parents=True, exist_ok=True)
        if not path.exists() or update:
            atomic(
                path,
                dumps(
                    [
                        Node(k, config[k] if k == "models" else [config[k]])
                        for k in ("name", "artifacts", "models")
                    ]
                ),
            )
        if merged != previous:
            atomic(agents, merged)
        draft.unlink(missing_ok=True)
        return dict(status="ready", **settings(project), next="author guide")


def entry_document(name, description, steps):
    """Render the published router from the workflow's ordered identifiers."""
    if not description.strip() or len(description.splitlines()) != 1:
        raise ValueError("Supply a one-line English skill description")
    links = "\n".join(f"- [{step}](steps/{step}.md)" for step in steps)
    return f"""---
name: {name}
description: {json.dumps(description, ensure_ascii=False)}
---

Run the launcher relative to this file with the user's request:

```sh
python3 scripts/{name}.py activate --task "<user request>"
```

Continue the returned run. Read the active step, ask its outstanding question,
and use the same launcher for the next operation. Deliver the final Markdown.

## Workflow steps

{links}
"""


def scaffold(project, suffix, version, recipient, params=None):
    params = params or {}
    fields = re.findall(r"{{([a-z][a-z0-9_]*)}}", suffix)
    if set(fields) != set(params):
        raise ValueError(
            f"Name template requires these parameters: {', '.join(sorted(set(fields)))}"
        )
    suffix = re.sub(
        r"{{([a-z][a-z0-9_]*)}}", lambda match: slug(params[match[1]]), suffix
    )
    name = f"{settings(project)['name']}-{slug(suffix)}"
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Version must be major.minor.patch")
    dest = inside(project, f"skills/{name}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with locked(project), TemporaryDirectory(dir=dest.parent) as temp:
        if dest.exists():
            raise ValueError(f"Skill already exists: {name}")
        root = Path(temp) / name
        config = [
            Node("name", [name]),
            Node("version", [version]),
            Node("limit", [5]),
            Node(
                "field",
                ["audience"],
                {"question": "Who is the audience?", "change": "confirm"},
                [
                    Node("option", ["clients", "Clients"], {"alias": "for clients"}),
                    Node(
                        "option",
                        ["investors", "Investors"],
                        {"alias": "for investors"},
                    ),
                ],
            ),
            Node(
                "step",
                ["draft"],
                {
                    "recipient": recipient,
                    "instructions": "steps/draft.md",
                    "template": "templates/result.md",
                    "submission": "data",
                    "hook": "writer-submit-structure",
                    "question": "Accept this version of the result?",
                },
                [
                    Node("require", ["audience"]),
                    Node("length", ["words"], {"min": 2}),
                ],
            ),
            Node("final", [], {}, [Node("include", ["draft"])]),
        ]
        atomic(root / "config.kdl", dumps(config))
        atomic(
            root / "customization.kdl",
            "// Optional personal defaults. Leave a field unset to ask at run time.\n"
            '// Example after the user chooses a default: field "audience" active="clients"\n',
        )
        atomic(
            root / "steps/draft.md",
            "Prepare the result for {{audience}}. Supply a title and an ordered list of sections, each with a heading and a list of points. Submit those values with --data.\n",
        )
        atomic(root / "templates/result.md",
               "# {{title}}\n{{#each sections}}\n## {{item.heading}}\n\n"
               "{{#each item.points}}- {{item}}\n{{/each}}{{/each}}")
        atomic(root / "SKILL.md", entry_document(name, "Prepare a reviewed task result for the selected audience.", ["draft"]))
        entry = root / f"scripts/{name}.py"
        from .standalone import launcher
        atomic(entry, launcher(name, settings(project)))
        entry.chmod(0o755)
        root.rename(dest)
    return dict(name=name, version=version, source=str(dest))
