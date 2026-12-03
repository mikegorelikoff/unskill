"""Client-side workflow orchestration. Privileged decisions belong to the host."""

import json
import os
import subprocess
import uuid

from . import workflow as wf
from .kdl import dumps
from .project import inside, settings
from .state import State, FINAL_STEP


class Runtime:
    def __init__(self, project):
        self.project = project
        if socket_path := os.environ.get("SKILL_SDK_RUN_SOCKET"):
            from .review_client import HostStateClient

            self.state = HostStateClient(socket_path)
        else:
            self.state = State(inside(project, ".skill-sdk/runs.sqlite3"), chat_owned=True)

    def pack(self, name, version=None):
        from .pack import resolve

        root = resolve(self.project, name, version)
        return root, wf.load(root)

    def start(self, name, task, version=None, initial=None, activation_key=None):
        if not task.strip():
            raise ValueError("Task must have a name")
        root, spec = self.pack(name, version)
        steps = [
            dict(n.props, id=k, contract=dumps([n])) for k, n in spec["steps"].items()
        ]
        if spec["final"].props.get("approval") in ("human", True):
            steps.append(
                dict(
                    id=FINAL_STEP,
                    recipient="human",
                    on_reject=steps[-1]["id"],
                    question="Approve this complete Markdown document?",
                    contract=dumps([spec["final"]]),
                )
            )
        fields, options, _ = wf.customization(self.project, root, spec)
        for k, v in (initial or {}).items():
            if k not in fields or (options[k] and v not in options[k]):
                raise ValueError(f"Unknown input or option {k}={v}")
        snap = self.state.start(
            name,
            spec["version"],
            task,
            steps,
            spec["deps"],
            activation_key=activation_key,
            initial=initial or {},
        )
        return snap["run_id"]

    def _save(self, snap, key, value):
        self.state.set_input(snap["run_id"], key, value, expected_step=snap["step_id"])
        snap["inputs"][key] = value

    def context(self, run, page=None):
        snap = self.state.snapshot(run)
        step_id = snap["step_id"]
        base = {
            k: snap[k]
            for k in ("run_id", "task", "skill", "version", "step_id", "status")
        }
        if snap["status"] == "complete":
            return dict(base, next="Retrieve the final Markdown and deliver it now.")
        step = next(s for s in snap["steps"] if s["id"] == step_id)
        if snap["status"] == "pending":
            c = snap["candidate"]
            base.update(candidate=c, recipient=step["recipient"], logs=f"journal {run}")
            if step["recipient"] == "human":
                base["question"] = c["question"]
            else:
                base["next"] = "Review this candidate against its contract now and record the decision."
            if step["recipient"] == "human" and not os.environ.get("SKILL_SDK_RUN_SOCKET"):
                base["review_in"] = "chat"
                base["after_explicit_reply"] = ["chat-review",run,step_id,str(c["revision"]),
                    "accept","--sha256",c["sha256"],"--reply","<user reply>"]
            elif step["recipient"] == "human":
                base["host_review"] = dict(
                    tool="skill_run_review",
                    arguments=dict(
                        run_id=run,
                        step_id=step_id,
                        revision=c["revision"],
                        sha256=c["sha256"],
                        action="accept",
                    ),
                    connected=bool(os.environ.get("SKILL_SDK_RUN_SOCKET")),
                )
            return base
        if step_id == FINAL_STEP:
            if snap["candidate"] and snap["candidate"]["state"] == "frozen":
                return dict(base, status="needs_unfreeze", candidate=snap["candidate"])
            self.state.prepare_final(run)
            return self.context(run)
        root, spec = self.pack(snap["skill"], snap["version"])
        step = spec["steps"][step_id]
        fields, options, limit = wf.customization(self.project, root, spec)
        inputs = snap["inputs"]
        view = inputs.get("@view") or {}
        if view.get("step_id") == step_id and view["status"] in (
            "choose_new",
            "choose_default",
            "confirm_change",
            "needs_input",
            "clarify",
        ):
            if page is not None and view["status"] in ("needs_input", "clarify"):
                view.update(
                    wf.page_options(view.get("choices", {}), page, view["limit"])
                )
                self._save(snap, "@view", view)
            return dict(base, **{k: v for k, v in view.items() if k != "choices"})
        changes = []
        previous = inputs.get("@settings") or {}
        values = {k: f["active"] for k, f in fields.items() if "active" in f}
        if previous.get("step_id") == step_id:
            saved = previous["values"]
            values = {k: v for k, v in saved.items() if k != "limit"}
            limit = saved.get("limit", limit)
        values.update({k: v for k, v in inputs.items() if not k.startswith("@")})
        current = dict(values, limit=limit)
        requirements = [wf.arg(n) for n in wf.of(step.children, "require")]
        for k in [*requirements, "limit"]:
            if (
                previous.get("step_id") != step_id
                and k in previous.get("values", {})
                and k in current
                and previous["values"][k] != current[k]
            ):
                change = dict(field=k, old=previous["values"][k], new=current[k])
                if (
                    fields.get(k, {}).get(
                        "change", "confirm" if k != "limit" else "notify"
                    )
                    == "confirm"
                ):
                    view = dict(
                        status="confirm_change",
                        step_id=step_id,
                        question=f"Use {current[k]} for {k} instead of {change['old']}?",
                        **change,
                    )
                    self._save(snap, "@view", view)
                    return {**base, **view}
                changes.append(change)
        for k in requirements:
            if k not in values:
                view = dict(
                    status="needs_input",
                    step_id=step_id,
                    field=k,
                    question=fields[k].get("question", k + "?"),
                    aliases=fields[k].get("aliases", {}),
                    choices=options[k],
                    **wf.page_options(options[k], page or 1, limit),
                )
                self._save(snap, "@view", view)
                return {
                    **base,
                    **{key: v for key, v in view.items() if key != "choices"},
                }
        self._save(snap, "@settings", dict(step_id=step_id, values=current))
        if (self.project / "sdk.kdl").exists():
            config = settings(self.project)
            values.setdefault("project", config["name"])
            values["allowed_models"] = config["models"]
        values.setdefault("task", snap["task"])
        if step.props.get("call"):
            dep = step.props["call"]
            key = "@child:" + step_id
            child = inputs.get(key)
            if not child:
                mapped = {
                    n.args[0]: values[n.args[1]] for n in wf.of(step.children, "pass")
                }
                dep_root, _ = self.pack(dep, snap["pins"][dep])
                python = self.project / ".skill-sdk/python/bin/python3"
                argv = [
                    str(python),
                    "-IB",
                    str(dep_root / f"scripts/{dep}.py"),
                    "--project",
                    str(self.project),
                    "activate",
                    "--version",
                    snap["pins"][dep],
                    "--activation-key",
                    f"{run}/{step_id}",
                    "--task",
                    snap["task"],
                ]
                for field, value in mapped.items():
                    argv.extend(["--set", field, str(value)])
                execution = subprocess.run(
                    argv, cwd=self.project, capture_output=True, text=True, timeout=60
                )
                if execution.returncode:
                    raise ValueError(
                        f"Nested skill {dep} failed: {execution.stderr.strip()}"
                    )
                reply = json.loads(execution.stdout)
                if (
                    reply.get("skill") != dep
                    or reply.get("version") != snap["pins"][dep]
                ):
                    raise ValueError(
                        f"Nested skill {dep} returned an unexpected identity"
                    )
                child = reply["run_id"]
                self._save(snap, key, child)
            if self.state.snapshot(child)["status"] != "complete":
                return dict(
                    base,
                    status="awaiting_dependency",
                    next="Resume the child now, ask its pending question or do its ready work, then resume the parent.",
                    child_run=child,
                    child_skill=dep,
                    child_version=snap["pins"][dep],
                )
            values["dependency_result"] = self.final(child)
        refs, issues = self.materials(root, step)
        instructions = wf.render(wf.material(root, step.props["instructions"]), values)
        result = dict(
            base,
            status="blocked" if issues else "ready",
            instructions=instructions,
            materials=refs,
            issues=issues,
            handoff=dict(step.props),
            contract=dumps(step.children),
            changes=changes,
            values=values,
        )
        if pattern := step.props.get("template"):
            path = wf.template_path(pattern, values)
            try:
                result["output_template"] = {"path":path, "text":wf.material(root,path),
                    "submit_with":"--data"}
            except ValueError as exc:
                result["issues"].append(str(exc))
                result["status"] = "blocked"
        if snap.get("candidate"):
            result["candidate"] = snap["candidate"]
        return result

    @staticmethod
    def materials(root, step):
        refs, issues = [], []
        for n in wf.of(step.children, "reference") + wf.of(
            step.children, "perspective"
        ):
            try:
                from .materials import resolve_material

                refs.append(resolve_material(root, n))
            except ValueError as err:
                if not n.props.get("optional"):
                    issues.append(str(err))
        return refs, issues

    def answer(self, run, answer):
        self.context(run)
        snap = self.state.snapshot(run)
        view = snap["inputs"].get("@view") or {}
        if view.get("step_id") != snap["step_id"] or snap["status"] not in (
            "active",
            "needs_revision",
        ):
            raise ValueError("No active question")
        field = view["field"]
        mode = view["status"]
        if mode in ("choose_new", "choose_default", "confirm_change"):
            decision = wf.selection_letter(answer).lower()
            if decision not in ("yes", "no", "a", "b", "да", "нет"):
                raise ValueError("Answer yes or no")
            yes = decision in ("yes", "a", "да")
            if mode == "confirm_change":
                if not yes:
                    self._save(snap, field, view["old"])
                else:
                    prev = snap["inputs"]["@settings"]
                    prev["values"][field] = view["new"]
                    self._save(snap, "@settings", prev)
            if mode == "choose_new":
                if yes:
                    wf.customize(
                        self.project,
                        snap["skill"],
                        field,
                        option=view["new_id"],
                        description=view["label"],
                    )
                    self._save(snap, field, view["new_id"])
                    view.update(
                        status="choose_default",
                        question="Make the new option the default?",
                    )
                    self._save(snap, "@view", view)
                    return self.context(run)
            if mode == "choose_default" and yes:
                wf.customize(self.project, snap["skill"], field, value=view["new_id"])
        elif mode in ("needs_input", "clarify"):
            choices = view["choices"]
            if not answer.strip():
                raise ValueError("Answer cannot be empty")
            matches = wf.match_option(choices, answer, view) if choices else []
            if choices and not matches:
                view.update(
                    status="choose_new",
                    label=answer,
                    new_id="option-" + uuid.uuid4().hex[:12],
                    question=f"Add “{answer}” to the list?",
                    options=[
                        dict(letter="A", description="Yes"),
                        dict(letter="B", description="No"),
                    ],
                )
                self._save(snap, "@view", view)
                return self.context(run)
            if len(matches) > 1:
                filtered = {k: choices[k] for k in matches}
                view.update(
                    status="clarify",
                    question="Which of these options did you mean?",
                    choices=filtered,
                    **wf.page_options(filtered, 1, view["limit"]),
                )
                self._save(snap, "@view", view)
                return self.context(run)
            self._save(snap, field, matches[0] if matches else answer)
        else:
            raise ValueError("No active question")
        self._save(snap, "@view", None)
        return self.context(run)

    def submit(self, run, expected_step, text=None, data=None):
        ctx = self.context(run)
        if ctx["step_id"] != expected_step:
            raise ValueError("Step changed; resume the current run")
        if ctx["status"] not in ("ready", "blocked"):
            raise ValueError(f"Cannot submit while {ctx['status']}")
        root, spec = self.pack(ctx["skill"], ctx["version"])
        step = spec["steps"][expected_step]
        if data is None and (step.props.get("submission") == "data" or wf.SELECTOR.search(step.props.get("template",""))):
            raise ValueError("This step selects an output template. Submit its placeholder values with --data")
        if data is not None:
            if not isinstance(data, dict) or "template" not in step.props:
                raise ValueError("Result data requires an object and a step template")
            if not ctx.get("output_template"):
                raise ValueError("Selected output template is unavailable")
            text = wf.render(ctx["output_template"]["text"], {**data, **ctx["values"]})
        issues = ctx["issues"] + wf.verify(text, step)
        hook_name = step.props.get("hook", "writer-submit-structure")
        if hook_name != "writer-submit-structure":
            hook = spec["hooks"].get(hook_name)
            if not hook:
                issues.append(f"Unavailable mandatory hook: {hook_name}")
            else:
                script = inside(root, hook.props["script"])
                python = self.project / ".skill-sdk/python/bin/python3"
                runner = (
                    "import runpy,sys; sys.path[:0]=[sys.argv[1]]; "
                    'runpy.run_path(sys.argv[2],run_name="__main__")'
                )
                payload = dict(
                    run_id=run,
                    step=expected_step,
                    text=text,
                    materials=ctx["materials"],
                    contract=ctx["contract"],
                )
                try:
                    proc = subprocess.run(
                        [
                            str(python),
                            "-IB",
                            "-c",
                            runner,
                            str(root / ".vendor"),
                            str(script),
                        ],
                        input=json.dumps(payload),
                        text=True,
                        cwd=root,
                        capture_output=True,
                        timeout=30,
                    )
                    if proc.returncode:
                        raise ValueError(
                            f"Exit {proc.returncode}: {proc.stderr.strip()}"
                        )
                    report = json.loads(proc.stdout)
                    findings = (
                        report.get("issues") if isinstance(report, dict) else None
                    )
                    if not isinstance(findings, list) or not all(
                        isinstance(s, str) for s in findings
                    ):
                        raise ValueError(
                            "Expected JSON with an issues array of strings"
                        )
                    issues.extend(findings)
                except (ValueError, OSError, subprocess.TimeoutExpired) as err:
                    issues.append(f"{hook_name} failed: {err}")
        self.state.submit(run, expected_step, text, issues)
        return self.context(run)

    def final(self, run):
        snap = self.state.snapshot(run)
        if any(s["id"] == FINAL_STEP for s in snap["steps"]):
            return self.state.final(run)
        _, spec = self.pack(snap["skill"], snap["version"])
        return wf.final_text(spec, self.state.sections(run))
