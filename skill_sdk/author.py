"""Version-bound OKF authoring. Local frontmatter is a projection of host decisions."""
from hashlib import sha256
import json
import os
import uuid
from pathlib import Path
import re
import sys

from . import decomposition
from .project import atomic, inside, locked, settings, slug
from .review_client import current, digest, lookup
from .review_host import ReviewLedger


KINDS = {
    "brief": "Product Brief", "ux": "UX Scenario", "architecture": "Architecture",
    "story": "User Story", "section": "Brief Section", "source": "Author Source",
    "personalization": "Source Personalization Review", "decomposition": "Workflow Decomposition",
    "map": "Workflow Map", "step": "Step Contract", "final": "Final Contract",
    "proposal": "Personalization Proposal", "package": "Package Inventory", "conflict":"Reconciliation",
}
SINGLES = {"brief", "ux", "architecture", "source", "personalization", "map", "decomposition", "final", "package"}
GUIDE = {
    "section": "Ask for one missing detail. Show the complete section again after each edit.",
    "brief": "Assemble the accepted sections in order. Resolve discrepancies before requesting approval.",
    "ux": "Describe a concrete request, user action, observable outcome and return path.",
    "architecture": "Link each decision to the brief and explain how it supports the user experience.",
    "story": "Specify the actor, outcome, acceptance criteria and supporting evidence.",
    "source": "Write the full author SKILL.md, aiming for 12,000 words. Present one replacement at a time with the original passage, value source and effect.",
    "decomposition": decomposition.GUIDE,
    "personalization": "Review the full author source with the user. For each candidate show its original passage, replacement, value source and effect. Apply accepted proposals to the source with author apply. Record retained literals and why. If there are no candidates, explain why and review that conclusion.",
    "map": "Show the complete route including branches, dependencies, revisions and handoffs.",
    "conflict": "Check both excerpts and the decision for these exact versions.",
    "package": "Compare the package inventory with the approved contracts.",
    "proposal": "Show one replacement with its value source and expected effect.",
    "final": "Specify the order, structure and delivery rules for the final document.",
    "step": "Write the executable instructions in English in steps/<step-id>.md. Agree on the input, expected output version, recipient, hook and acceptance criteria for one step.",
}


def kind(key):
    first, sep, suffix = key.partition(":")
    if first not in KINDS or (first in SINGLES and sep) or (first not in SINGLES and not sep):
        raise ValueError(f"Unknown document identifier: {key}")
    if sep:
        slug(suffix)
    return first


def filename(key):
    return "SKILL.md" if key == "source" else key.replace(":", "-") + ".md"


def resource(project, skill):
    config = settings(project)
    if not slug(skill).startswith(config["name"] + "-"):
        raise ValueError("Skill must use the project prefix")
    return inside(project, Path(config["artifacts"]) / skill)


def load(root, key):
    kind(key)
    path = inside(root, filename(key))
    if not path.exists():
        raise ValueError(f"Missing document: {key}")
    raw = path.read_bytes().decode()
    front, sep, body = raw.removeprefix("---\n").partition("\n---\n")
    if not raw.startswith("---\n") or not sep:
        raise ValueError(f"Invalid document: {key}")
    meta = {}
    for line in front.splitlines():
        field, _, value = line.partition(": ")
        meta[field] = json.loads(value)
    if meta["type"] != KINDS[kind(key)]:
        raise ValueError(f"Unexpected document type: {key}")
    return meta, body


def write(root, key, meta, body):
    header = "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in meta.items())
    atomic(inside(root, filename(key)), f"---\n{header}\n---\n{body}")


def subject(root, key):
    namespace = digest(str(root.resolve()))[:24]
    return f"author/{namespace}/{key.replace(':', '/')}"


def presentation(key, meta, body):
    # Include the dependency pins in the text the human actually sees.
    refs = meta.get("inputs", [])
    parts = [f"# {meta['title']}\n\nDocument: {key} · v{meta['revision']}"]
    if refs:
        parts.append("Based on:\n" + "\n".join(
            f"- [{r['key']}]({filename(r['key'])}) @ {r['sha256']} ({r['event']})" for r in refs))
    parts.append(body)
    return "\n\n".join(parts)


def hosted():
    return bool(os.environ.get("SKILL_SDK_REVIEW_SOCKET") or os.environ.get("SKILL_SDK_RUN_SOCKET"))


def ledger(root):
    root.mkdir(parents=True, exist_ok=True)
    return ReviewLedger(inside(root, ".chat-reviews.sqlite3"))


def receipt(root, key, sha):
    ref = subject(root, key)
    if hosted():
        return current(ref) if sha is None else lookup(ref, sha)
    return ledger(root).receipt(ref, sha)


def review_prompt(skill, key, subject_id, display, action):
    if hosted():
        return {"mcp_tool":"skill_review", "arguments":{"action":action,
                "subject":subject_id, "text":display}}
    return {"text":display, "review_in":"chat",
            "question": (f"Approve this version of {key}, or what should change?" if action == "approve"
                         else f"Reopen this version of {key}? What needs to change?"),
            "after_explicit_reply":["author","chat-review",skill,key,action,
                                    "--sha256",digest(display),"--reply","<user reply>"]}


AFTER_APPROVAL = {
    "section": "Draft the next brief section from the conversation. Ask for the first missing detail if needed. If all sections are ready, assemble and present the complete brief.",
    "brief": "Use the approved brief to draft or resume the UX scenario and architecture. Present the first outstanding design for review.",
    "ux": "Check the architecture. Draft and present it if outstanding; when both designs are approved, start the first selected story.",
    "architecture": "Check the UX scenario. Draft and present it if outstanding; when both designs are approved, start the first selected story.",
    "story": "Draft the next selected story. When the selected stories are approved, start the full author source.",
    "proposal": "Apply the approved replacement and present the updated source for review.",
    "source": "Review the source personalization decisions and present the personalization record.",
    "personalization": "Draft and present the workflow map from the reviewed source.",
    "decomposition": "Present the first outstanding step contract from the approved decomposition.",
    "map": "Use author guide decomposition. Break down the selected stories and review the step order, returns and template bindings.",
    "step": "Draft the next outstanding step contract or, after the last step, present the final response contract.",
    "final": "Generate the short package router with sdk entry, verify every English step file, and run author handoff to present the inventory.",
    "package": "Build the approved package and deliver the installer and installation prompt.",
    "conflict": "Resume the blocked document using the approved resolution.",
}


def approved(root, key, seen=None, verified=None):
    verified = {} if verified is None else verified
    seen = set() if seen is None else seen
    if key in seen:
        raise ValueError("Circular document link")
    if key in verified:
        return verified[key]
    meta, text = load(root, key)
    display = presentation(key, meta, text)
    proof = receipt(root, key, digest(display))
    if not proof:
        raise ValueError(f"Waiting for user approval of {key} v{meta['revision']}")
    keys = [r["key"] for r in meta.get("inputs", [])]
    if reconciliation_refs(root,key,dependencies(key, keys)) != keys:
        raise ValueError(f"Incomplete dependency pins for {key}")
    for parent in meta.get("inputs", []):
        current = approved(root, parent["key"], seen | {key}, verified)
        if (parent["event"], parent["sha256"]) != (current["message_id"], current["sha256"]):
            raise ValueError(f"Changed basis {parent['key']}: reconcile {key} again")
    verified[key] = proof
    return proof


def dependencies(key, refs):
    typ = kind(key)
    required = {
        "section": [], "ux": ["brief"], "architecture": ["brief"],
        "story": ["brief", "ux", "architecture"], "personalization": ["source"], "decomposition": ["map"], "map": ["source"], "step": ["map"],
        "brief": [], "source": [], "proposal": [], "conflict": [], "final": ["map"], "package": ["source", "map", "final"],
    }[typ]
    refs = list(dict.fromkeys([*required, *refs]))
    types = {kind(r) for r in refs}
    if typ == "brief" and ("section" not in types or types - {"section", "conflict"}):
        raise ValueError("Assemble a brief from its ordered section identifiers")
    if typ == "source" and "story" not in types:
        raise ValueError("Select the approved release stories with --basis story:<id>")
    if typ == "conflict" and len(refs) != 2:
        raise ValueError("Conflict requires two version pins")
    if key in refs:
        raise ValueError("Self dependency")
    return refs


def reconciliation_refs(root,key,refs):
    refs = list(refs)
    if kind(key) not in ("conflict","section","proposal"):
        for path in sorted(root.glob("conflict-*.md")):
            conflict = "conflict:" + path.stem[len("conflict-"):]
            conflict_meta, _ = load(root,conflict)
            pair = {r["key"] for r in conflict_meta["inputs"]}
            if pair.issubset(refs) and conflict not in refs:
                refs.append(conflict)
    return refs


def draft(root, key, title, body, refs, *, whole_brief=False):
    if not title.strip() or not body.strip():
        raise ValueError("Title and content required")
    old_meta = None
    if inside(root, filename(key)).exists():
        old_meta, old_body = load(root, key)

    if key == "map":
        refs = [*refs, "personalization"]
    if kind(key) in ("step", "final"):
        refs = [*refs, "decomposition"]
        if key == "final":
            approved(root, "decomposition")
            refs.extend("step:" + name for name in read_plan(root)[0])
    refs = dependencies(key,refs)
    refs = reconciliation_refs(root,key,refs)
    inputs = []
    prior = {r["key"]: r for r in (old_meta or {}).get("inputs", [])}
    for ref in refs:
        if whole_brief and kind(ref) == "section" and not receipt(root,ref,None):
            meta, section = load(root,ref)
            if meta["inputs"] or meta["status"] == "stable":
                raise ValueError(f"{ref} requires review of its existing dependencies or receipt")
            sha = digest(presentation(ref,meta,section))
            pin = prior.get(ref, {})
            event = pin.get("event") if pin.get("sha256") == sha else None
            if not event or not event.startswith("brief-section-"):
                event = "brief-section-" + str(uuid.uuid4())
            inputs.append({"key":ref,"sha256":sha,"event":event})
            continue
        proof = approved(root, ref)
        inputs.append({"key": ref, "sha256": proof["sha256"], "event": proof["message_id"]})
    if key == "personalization":
        source_meta, _ = load(root, "source")
        applied = {r["key"] for r in source_meta["inputs"]}
        for path in sorted(root.glob("proposal-*.md")):
            proposal = "proposal:" + path.stem[len("proposal-"):]
            if receipt(root, proposal, None) and proposal not in applied:
                raise ValueError(f"Apply the approved {proposal} before reviewing personalization")
    if key == "decomposition" or kind(key) == "step":
        plan = read_plan(root, body if key == "decomposition" else None)
        if kind(key) == "step" and key.split(":", 1)[1] not in plan[0]:
            raise ValueError(f"{key} is absent from the approved decomposition")
    unchanged = old_meta and (title, body, inputs) == (old_meta["title"], old_body, old_meta["inputs"])
    if whole_brief and unchanged:
        return old_meta
    if old_meta and (receipt(root,key,None) or (not hosted() and old_meta.get("status") == "stable")):
        raise ValueError("Explicit unfreeze is required before editing an approved document")
    if unchanged:
        return old_meta
    meta = dict(type=KINDS[kind(key)], title=title, revision=(old_meta or {}).get("revision", 0)+1,
                status="draft", inputs=inputs)
    if old_meta:
        history = inside(root, Path(".history") / key.replace(":", "-") / str(old_meta["revision"]))
        write(history, key, old_meta, old_body)
    write(root, key, meta, body)
    log_event(root, ".changelog", key, meta, {"action":"draft", "sha256":digest(presentation(key,meta,body))})
    return meta


def log_event(root, name, key, meta, fields):
    from datetime import datetime, timezone
    path = inside(root, name)
    previous = path.read_text() if path.exists() else ""
    payload = dict(key=key, revision=meta["revision"], **fields)
    if any(all(entry.get(k) == v for k,v in payload.items()) for entry in
           (json.loads(row) for row in previous.splitlines())):
        return
    payload["at"] = datetime.now(timezone.utc).isoformat()
    atomic(path, previous + json.dumps(payload, ensure_ascii=False) + "\n")


def handle(args):
    op = args.author_action
    if op == "guide":
        if not args.key:
            return {"status": "needs_input", "question": "What should this skill help someone do? Give one example of what they start with and what they should get back.",
                    "next": "After understanding the outcome, propose a project-prefixed skill name and start section:purpose."}
        return {"instruction": GUIDE[kind(args.key)], "key": args.key}
    root = resource(args.project, args.skill)
    if op == "start":
        with locked(args.project):
            if not (root / "brief.md").exists():
                write(root, "brief", {"type":KINDS["brief"], "title":args.title, "revision":0,
                      "status":"draft","inputs":[]}, args.example)
        return {"skill":args.skill,"path":str(root / "brief.md"),"status":"draft",
                "next":"Write section:purpose and ask for approval of its exact text"}
    if op == "status":
        docs = []
        for path in sorted(root.glob("*.md")):
            key = path.stem
            if key == "SKILL":
                key = "source"
            for prefix in ("proposal","section","story","step","conflict"):
                if key.startswith(prefix+"-"):
                    key = prefix+":"+key[len(prefix)+1:]
                    break
            meta, body = load(root, key)
            try:
                proof = approved(root,key)
                state = "approved"
            except ValueError as exc:
                proof, state = None, str(exc)
            docs.append({"key":key, "revision":meta["revision"], "status":state,
                         "event":proof["message_id"] if proof else None})
        states = {d["key"]: d["status"] for d in docs}
        stages = ["brief", "ux", "architecture"]
        stories = [key for key in states if kind(key) == "story"]
        if states.get("source") == "approved":
            source, _ = load(root, "source")
            stories = [r["key"] for r in source["inputs"] if kind(r["key"]) == "story"]
        stages.extend(stories or ["story:<id>"])
        stages.extend(["source", "personalization", "map", "decomposition"])
        if states.get("decomposition") == "approved":
            stages.extend("step:" + name for name in read_plan(root)[0])
        stages.extend(["final", "package"])
        pending = next((key for key in stages if states.get(key) != "approved"), None)
        return {"documents":docs, "next_stage":pending or "build",
                "instruction":GUIDE[kind(pending)] if pending and pending != "story:<id>" else
                              GUIDE["story"] if pending else "Build the approved package."}
    if op == "handoff":
        return build_handoff(args.project, inside(args.project, Path("skills") / args.skill))
    key = args.key
    if op == "reconcile":
        key = "conflict:" + slug(key)
    if op not in ("propose", "apply"):
        kind(key)
    with locked(args.project):
        if op == "reconcile":
            if args.left == args.right:
                raise ValueError("Select two distinct versions")
            excerpts = []
            for doc, excerpt in ((args.left,args.left_excerpt),(args.right,args.right_excerpt)):
                meta, body = load(root, doc)
                if not excerpt.strip() or excerpt not in body:
                    raise ValueError(f"Excerpt missing from {doc}")
                excerpts.append(f"{doc} v{meta['revision']}\n{excerpt}")
            draft(root,key,"Resolve "+args.key,"\n\n".join([*excerpts,args.reason,args.resolution]),[args.left,args.right])
        elif op in ("propose", "apply"):
            key = "proposal:" + slug(args.key)
            source, original = load(root, "source")
            if op == "propose":
                if original.count(args.before) != 1 or not args.before.strip():
                    raise ValueError("Select one unique source passage")
                if not re.search(r"{{[a-zA-Z_][\w.]*}}", args.after):
                    raise ValueError("Replacement must contain a named placeholder")
                proposal = dict(source=digest(original), before=args.before, after=args.after,
                                value_source=args.value_source, effect=args.effect)
                draft(root, key, "Personalization · " + args.key,
                      json.dumps(proposal, ensure_ascii=False, indent=2), [])
            else:
                approved(root, key)
                _, payload = load(root, key)
                proposal = json.loads(payload)
                refs = [row["key"] for row in source["inputs"]]
                if key not in refs:
                    if digest(original) != proposal["source"] or original.count(proposal["before"]) != 1:
                        raise ValueError("Source changed; review a new proposal")
                    draft(root, "source", source["title"], original.replace(proposal["before"], proposal["after"], 1), [*refs, key])
                key = "source"
        elif op == "assemble":
            if key != "brief":
                raise ValueError("assemble builds a brief from approved sections")
            refs = dependencies(key, args.basis)
            blocks = []
            for ref in refs:
                meta, text = load(root, ref)
                blocks.append(f"## {meta['title']}\n\n{text}")
            draft(root, key, args.title, "\n\n".join(blocks), refs, whole_brief=not hosted())
        elif op == "draft":
            if kind(key) == "conflict":
                raise ValueError("Use reconcile to register the precise versions")
            if key == "package":
                raise ValueError("Use handoff to derive the package inventory")
            if kind(key) == "proposal":
                raise ValueError("Use propose to prepare a personalization edit")
            if key == "brief":
                raise ValueError("Use assemble to include the reviewed sections")
            text = sys.stdin.read() if args.file == "-" else Path(args.file).read_bytes().decode()
            draft(root, key, args.title, text, args.basis)
        meta, text = load(root, key)
        display = presentation(key, meta, text)
        keyref = subject(root, key)
        proof = receipt(root, key, digest(display))
        action = "unfreeze" if op == "unfreeze" else "approve"
        if op == "chat-review":
            if hosted():
                raise ValueError("This project is using hosted review")
            if args.sha256 != digest(display) or not args.reply.strip():
                raise ValueError("Present the current version and collect an explicit reply")
            action = args.decision
            store = ledger(root)
            if not proof and meta.get("status") == "stable" and meta.get("verified",{}).get("by") != "human:chat":
                raise ValueError("This version already has an external approval; preserve its original record")
            decisions = []
            if action == "approve":
                keys = [r["key"] for r in meta["inputs"]]
                if reconciliation_refs(root,key,dependencies(key,keys)) != keys:
                    raise ValueError("Reconcile all dependencies first")
                for ref in meta["inputs"]:
                    if key == "brief" and kind(ref["key"]) == "section" and ref["event"].startswith("brief-section-") and not receipt(root,ref["key"],None):
                        child, content = load(root,ref["key"])
                        exact = presentation(ref["key"],child,content)
                        if digest(exact) != ref["sha256"] or child["inputs"] or child["status"] == "stable" or proof:
                            raise ValueError("Included section changed; assemble the current brief")
                        candidate = store.prepare(subject(root,ref["key"]),exact,"approve")
                        decisions.append((candidate,"approve",ref["event"]))
                        continue
                    parent = approved(root,ref["key"])
                    if (parent["message_id"],parent["sha256"]) != (ref["event"],ref["sha256"]):
                        raise ValueError("Basis changed; update the draft before approval")
            if action == "unfreeze" or not proof:
                candidate = store.prepare(keyref,display,action)
                decisions.append((candidate,action,str(uuid.uuid4())))
                store.decide_batch(decisions,"chat",args.reply)
            if action == "unfreeze":
                history = inside(root, Path(".history") / key.replace(":", "-") / str(meta["revision"]))
                write(history,key,meta,text)
                meta.update(status="draft",revision=meta["revision"]+1)
                display = presentation(key,meta,text)
                meta.pop("verified",None)
                meta.pop("receipt",None)
                write(root,key,meta,text)
                log_event(root,".decision-log",key,meta,{"action":"unfreeze","reply":args.reply})
            proof = receipt(root,key,digest(display))
        if op == "finalize" or (op == "chat-review" and action == "approve"):
            proof = approved(root, key)
            meta.update(status="stable", verified={"by": "human:" + proof["client"], "at": proof["at"]},
                        receipt=proof["message_id"])
            if key == "brief":
                for ref in meta["inputs"]:
                    if not ref["event"].startswith("brief-section-"):
                        continue
                    child, content = load(root,ref["key"])
                    record = approved(root,ref["key"])
                    child.update(status="stable",receipt=record["message_id"],
                                 verified={"by":"human:chat","at":record["at"]})
                    write(root,ref["key"],child,content)
                    log_event(root,".decision-log",ref["key"],child,{"action":"approved_in_brief",
                              "receipt":ref["event"],"brief_receipt":proof["message_id"]})
            write(root, key, meta, text)
            log_event(root, ".decision-log", key, meta, {"action":"approved", "receipt":proof["message_id"]})
        result = {"key":key, "revision":meta["revision"], "status":"frozen" if proof else "pending",
                  "path":str(root / filename(key)), "words":len(text.split()), "sha256":digest(display)}
        if op == "chat-review" and action == "unfreeze":
            return dict(result, next="Apply the requested change now and present the revised text.")
        if proof and op != "unfreeze":
            return dict(result, text=display, next=AFTER_APPROVAL[kind(key)])
        return dict(result, **review_prompt(args.skill,key,keyref,display,action))


def register(commands):
    author = commands.add_parser("author", help="Author and review versioned workflow documents")
    sub = author.add_subparsers(dest="author_action", required=True)
    guide = sub.add_parser("guide")
    guide.add_argument("key", nargs="?")
    guide.set_defaults(handler=handle)
    p = sub.add_parser("reconcile")
    p.add_argument("skill")
    p.add_argument("key")
    for field in ("left","left-excerpt","right","right-excerpt","reason","resolution"):
        p.add_argument("--"+field,required=True)
    p.set_defaults(handler=handle)
    for name in ("start","status","propose", "apply", "handoff"):
        p = sub.add_parser(name)
        p.add_argument("skill")
        if name == "start":
            p.add_argument("--title",required=True)
            p.add_argument("--example",required=True)
        if name in ("propose","apply"):
            p.add_argument("key", help="Unique proposal slug")
        if name == "propose":
            for field in ("before", "after", "value-source", "effect"):
                p.add_argument("--"+field, required=True)
        p.set_defaults(handler=handle)
    chat = sub.add_parser("chat-review")
    chat.add_argument("skill")
    chat.add_argument("key")
    chat.add_argument("decision",choices=("approve","unfreeze"))
    chat.add_argument("--sha256",required=True)
    chat.add_argument("--reply",required=True)
    chat.set_defaults(handler=handle)
    for name in ("draft", "assemble", "show", "finalize", "unfreeze"):
        p = sub.add_parser(name)
        p.add_argument("skill")
        p.add_argument("key", help="section:<slug>, brief, ux, architecture, story:<slug>, source, map, step:<slug>")
        if name in ("draft", "assemble"):
            p.add_argument("--title", required=True)
            p.add_argument("--basis", action="append", default=[])
        if name == "draft":
            p.add_argument("--file", default="-", help="Markdown body or - for stdin")
        p.set_defaults(handler=handle)


def read_plan(root, body=None):
    source, _ = load(root, "source")
    stories = {r["key"] for r in source["inputs"] if kind(r["key"]) == "story"}
    return decomposition.parse(body if body is not None else load(root, "decomposition")[1], stories)


def build_handoff(project, source, required=True):
    """Match the author-approved package inventory with today's source bytes."""
    from . import workflow
    spec = workflow.load(source, authoring=True)
    if not inside(project, "sdk.kdl").is_file():
        raise ValueError("Build from the initialized author project containing sdk.kdl")
    root = resource(project, spec["name"])
    approved(root, "brief")
    approved(root, "decomposition")
    decomposition.compare(read_plan(root), spec, source)
    refs = ["source", "personalization", "map", "decomposition", *("step:" + name for name in spec["steps"]), "final"]
    records = {key: approved(root, key)["message_id"] for key in refs}
    inventory = {}
    for path in sorted(source.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and not path.name.endswith(".pyc"):
            inventory[str(path.relative_to(source))] = sha256(path.read_bytes()).hexdigest()
    body = json.dumps(inventory, ensure_ascii=False, sort_keys=True, indent=2)
    key = "package"
    with locked(project):
        if not (root / filename(key)).exists() or load(root,key)[1] != body:
            draft(root,key,"Package file inventory",body,refs)
        inventory_meta, _ = load(root, key)
        if not set(refs).issubset({r["key"] for r in inventory_meta["inputs"]}):
            raise ValueError("Package receipt must pin all current step contracts")
        try:
            proof = approved(root,key)
        except ValueError as exc:
            if required and str(exc).startswith("Waiting for user approval of package"):
                return {"status":"pending", **review_prompt(spec["name"],key,subject(root,key),presentation(key,inventory_meta,body),"approve")}
            raise
    return {"package": spec["name"], "contracts": records, "files": inventory, "receipt": proof["message_id"]}
