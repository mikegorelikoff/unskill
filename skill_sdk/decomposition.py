"""Compare the approved story breakdown with the executable workflow."""
import re

from . import kdl, workflow


GUIDE = """Walk each selected story from the agreed map, including revisions and returns.
For each step discuss its input, result, recipient, validation and return condition.
Record exactly one fenced kdl block in the Markdown document, for example:

```kdl
step "choose" "story:create" result="Selected audience" recipient="human"
step "write" "story:create" "story:revise" result="Completed document" recipient="agent" on_reject="choose" template="templates/{{audience}}.md"
binding "templates/clients.md" "title" source="User-approved title"
binding "templates/investors.md" "points[]" source="Confirmed facts"
```

List each step once in executable order. List each binding once per step instruction or actual template
file, including templates attached to references. Use sections[] for a loop and
sections[].heading for an item field. Declare the template pattern on the step.
Omit binding lines only for materials without substitutions. Show the complete plan
in chat for review before drafting individual step contracts."""


def parse(body, stories):
    blocks = re.findall(r"^```kdl\s*\n(.*?)^```[ \t]*$", body, re.M | re.S)
    if len(blocks) != 1:
        raise ValueError("Include one fenced kdl decomposition. See author guide decomposition")
    steps, bindings, covered = {}, set(), set()
    for node in kdl.parse(blocks[0]):
        args, props = node.args, node.props
        if node.children or not all(isinstance(a, str) and a.strip() for a in args):
            raise ValueError("Expected text identifiers in decomposition")
        if node.name == "step" and len(args) >= 2:
            name, *refs = args
            if (name in steps or not set(refs) <= stories or not isinstance(props.get("result"), str)
                    or not props["result"].strip() or props.get("recipient") not in ("agent", "human")
                    or props.keys() - {"result", "recipient", "on_reject", "template"}):
                raise ValueError(f"Invalid decomposition step {name}: check story, result and recipient")
            covered.update(refs)
            steps[name] = props
        elif node.name == "binding" and len(args) == 2 and set(props) == {"source"}:
            binding = tuple(args)
            if binding in bindings or not isinstance(props["source"], str) or not props["source"].strip():
                raise ValueError(f"Duplicate binding or missing source: {binding}")
            bindings.add(binding)
        else:
            raise ValueError("Expected step or binding declaration. See author guide decomposition")
    if not steps or covered != stories:
        raise ValueError(f"Decompose every selected story. Missing {sorted(stories - covered)}")
    return steps, bindings


def paths(parts, scope=""):
    for part in parts:
        if isinstance(part, str):
            continue
        name = part[1]
        if scope and (name == "item" or name.startswith("item.")):
            name = scope + name[4:]
        if part[0] == "each":
            name += "[]"
            yield from paths(part[2], name)
        yield name


def compare(plan, spec, folder):
    steps, bindings = plan
    if list(steps) != list(spec["steps"]):
        raise ValueError(f"Step order differs: approved {list(steps)}, config.kdl {list(spec['steps'])}")
    actual = set()
    for name, step in spec["steps"].items():
        for key in ("recipient", "on_reject", "template"):
            default = name if key == "on_reject" else None
            if steps[name].get(key, default) != step.props.get(key, default):
                raise ValueError(f"{name}: {key} differs from approved decomposition")
        files = [step.props["instructions"]]
        files += [r.props["template"] for r in step.children if "template" in r.props]
        if step.props.get("template"):
            files.extend(workflow.template_variants(step.props["template"], step, spec["fields"]))
        for file in files:
            parts = workflow.parse_template(workflow.material(folder, file))
            actual.update((file, path) for path in paths(parts))
    if actual != bindings:
        raise ValueError(f"Template bindings differ: missing {sorted(bindings-actual)}, unplanned {sorted(actual-bindings)}")
