"""Interpret installed KDL workflows and check their declared response contracts."""

from itertools import product
import re
from string import ascii_uppercase
from urllib.parse import quote

from . import kdl
from .constraints import check_contract, headings, verify
from .project import atomic, entry_document, inside, locked, slug, private_path, check_launcher_text, check_scripts


def of(nodes, name):
    return [n for n in nodes if n.name == name]


def unique(nodes, name, optional=False):
    found = of(nodes, name)
    if len(found) == 1:
        return found[0]
    if optional and not found:
        return None
    raise ValueError(f"Expected exactly one {name} node")


def arg(node):
    if len(node.args) != 1:
        raise ValueError(f"{node.name} requires exactly one argument")
    return node.args[0]


def index(nodes, name):
    result = {}
    for node in of(nodes, name):
        key = slug(arg(node))
        if key in result:
            raise ValueError(f"Duplicate {name} {key}")
        result[key] = node
    return result


def material(root, rel):
    path = inside(root, rel)
    if not path.is_file():
        raise ValueError(f"Missing workflow material: {rel}")
    return path.read_bytes().decode()


SELECTOR = re.compile(r"{{\s*([a-z0-9]+(?:-[a-z0-9]+)*)\s*}}")


def template_path(pattern, values):
    return SELECTOR.sub(lambda match: slug(values[match[1]]), pattern)


def template_variants(pattern, step, fields):
    keys = list(dict.fromkeys(SELECTOR.findall(pattern)))
    literal = SELECTOR.sub("", pattern)
    if "{{" in literal or "}}" in literal:
        raise ValueError(f"Invalid template path: {pattern}")
    choices = []
    for key in keys:
        if key not in fields or key not in [arg(n) for n in of(step.children,"require")]:
            raise ValueError(f"Template selector {key} must be a required field")
        options = [slug(n.args[0]) for n in of(fields[key].children,"option") if n.args]
        if not options:
            raise ValueError(f"Declare options for template selector {key}")
        choices.append(options)
    for values in product(*choices):
        yield template_path(pattern, dict(zip(keys,values)))


def load(root, *, authoring=False):
    if authoring and (root / "SKILL.md").is_file():
        instructions = material(root,"SKILL.md")
        check_launcher_text(instructions)
    nodes = kdl.read(root / "config.kdl")
    name = slug(arg(unique(nodes, "name")))
    if authoring:
        check_scripts(root, name)
    version = arg(unique(nodes, "version"))
    steps, fields = index(nodes, "step"), index(nodes, "field")
    allowed_nodes = {
        "name",
        "version",
        "step",
        "field",
        "limit",
        "final",
        "dependency",
        "hook",
    }
    unknown = {n.name for n in nodes} - allowed_nodes
    if unknown:
        raise ValueError(f"Unsupported configuration nodes: {sorted(unknown)}")
    hooks = index(nodes, "hook")
    for key, node in hooks.items():
        script = node.props.get("script", "")
        if not script.startswith("scripts/") or not script.endswith((".sh",".py")):
            raise ValueError(f"{key}: expected a shell or Python script in scripts/")
        material(root, script)
    if not steps:
        raise ValueError("Workflow requires a step")
    deps = {}
    for d in of(nodes, "dependency"):
        if len(d.args) != 2 or d.args[0] in deps:
            raise ValueError("Dependencies require a unique name and pinned version")
        deps[slug(d.args[0])] = d.args[1]
    final = unique(nodes, "final", True) or kdl.Node("final")
    used_templates = set()
    for s, step in steps.items():
        p = step.props
        unknown = set(p) - {
            "recipient",
            "instructions",
            "template",
            "submission",
            "hook",
            "question",
            "on_reject",
            "call",
        }
        if unknown:
            raise ValueError(f"{s}: unsupported step properties {sorted(unknown)}")
        unknown = {n.name for n in step.children} - {
            "require",
            "reference",
            "perspective",
            "pass",
            "heading",
            "length",
        }
        if unknown:
            raise ValueError(f"{s}: unsupported step rules {sorted(unknown)}")
        for rule in of(step.children, "pass"):
            if not p.get("call") or len(rule.args) != 2 or rule.args[1] not in fields:
                raise ValueError(
                    f"{s}: pass requires a child field and declared parent field"
                )
        if "submission" in p and (p["submission"] != "data" or not p.get("template")):
            raise ValueError(f"{s}: submission must be data and requires a template")
        if p.get("recipient") not in ("agent", "human"):
            raise ValueError(f"{s}: handoff requires an agent or human recipient")
        if p.get("on_reject", s) not in list(steps)[: list(steps).index(s) + 1]:
            raise ValueError(f"{s}: on_reject must target this or a preceding step")
        if p.get("call") and p["call"] not in deps:
            raise ValueError(f"{s}: undeclared dependency {p['call']}")
        if not p.get("instructions"):
            raise ValueError(f"{s}: instructions required")
        try:
            instructions = material(root,p["instructions"])
            if authoring:
                if p["instructions"] != f"steps/{s}.md":
                    raise ValueError(f"Put this step's English instructions in steps/{s}.md")
                prose = re.sub(r'`[^`\n]*`|«[^»]*»|“[^”]*”|"[^"\n]*"', "", instructions)
                if not prose.strip() or not re.search(r"[A-Za-z]{2,}", prose):
                    raise ValueError(f"Write the step instructions in English: {p['instructions']}")
                if len(re.findall(r"[А-Яа-яЁё]", prose)) > len(re.findall("[A-Za-z]", prose)):
                    raise ValueError(f"Write the step instructions in English: {p['instructions']}")
            if "template" in p:
                for path in template_variants(p["template"],step,fields):
                    content = material(root,path)
                    used_templates.add(inside(root,path))
                    if authoring:
                        validate_output_template(content,path)
            for ref in of(step.children, "reference") + of(
                step.children, "perspective"
            ):
                if not ref.props.get("optional"):
                    material(root, arg(ref))
                if "template" in ref.props:
                    content = material(root, ref.props["template"])
                    if authoring:
                        validate_output_template(content,ref.props["template"])
                    used_templates.add(inside(root,ref.props["template"]))
        except ValueError as exc:
            raise ValueError(f"{s}: {exc}") from exc
        for req in of(step.children, "require"):
            if arg(req) not in fields:
                raise ValueError(f"{s}: undefined required field {arg(req)}")
        check_contract(step)
    if authoring:
        router = material(root, "SKILL.md")
        _, sep, body = router.partition("\n---\n")
        expected = entry_document(name, "Description", steps).partition("\n---\n")[2]
        if not router.startswith("---\n") or not sep or body != expected:
            raise ValueError("Generate the compact SKILL.md with sdk entry SOURCE --description DESCRIPTION. Keep the full author source in artifacts and put executable instructions in steps/<step-id>.md")
        for path in sorted((root / "templates").rglob("*.md")):
            if path.resolve() not in used_templates:
                raise ValueError(f"Unconnected output template {path.relative_to(root)}. Bind it to a step with template=, or move instructions to steps/ and source material to references/.")
    check_contract(final)
    order = [arg(n) for n in of(final.children, "include")] or list(steps)
    if len(order) != len(set(order)) or set(order) - set(steps):
        raise ValueError("Final includes must refer to distinct workflow steps")
    return dict(
        name=name,
        version=version,
        steps=steps,
        fields=fields,
        hooks=hooks,
        nodes=nodes,
        final=final,
        order=order,
        deps=deps,
    )


TAGS = re.compile(r"{{\s*(#each\s+[\w.]+|/each|[\w.]+)\s*}}")


def parse_template(template):
    """Parse template first, so data that looks like template syntax stays literal."""
    root, stack = [], []
    target = root
    pos = 0
    for m in TAGS.finditer(template):
        target.append(template[pos : m.start()])
        tag = m[1]
        if tag.startswith("#each "):
            children = []
            target.append(("each", tag.split()[1], children))
            stack.append(target)
            target = children
        elif tag == "/each":
            if not stack:
                raise ValueError("Unexpected /each")
            target = stack.pop()
        else:
            target.append(("value", tag))
        pos = m.end()
    target.append(template[pos:])
    if stack:
        raise ValueError("Missing /each")

    return root


def validate_output_template(content, path):
    remainder = TAGS.sub("",content)
    if "{{" in remainder or "}}" in remainder:
        raise ValueError(f"{path}: invalid placeholder")
    parts = parse_template(content)
    if not any(not isinstance(part,str) for part in parts):
        raise ValueError(f"{path}: declare the output structure with placeholders such as {{{{title}}}} and loops for lists")


def render(template, values):
    def visit(parts, scope):
        output = []
        for part in parts:
            if isinstance(part, str):
                output.append(part)
                continue
            value = scope
            for key in part[1].split("."):
                if not isinstance(value, dict) or key not in value:
                    raise ValueError(f"Missing template value {part[1]}")
                value = value[key]
            if part[0] == "each":
                if not isinstance(value, list):
                    raise ValueError(f"{part[1]} must be a list")
                for item in value:
                    output.append(visit(part[2], dict(scope, item=item)))
            elif isinstance(value, (str, int, float)):
                output.append(str(value))
            else:
                raise ValueError(f"{part[1]} must be a scalar")
        return "".join(output)

    return visit(parse_template(template), values)


def customization(project, root, spec):
    fields = {k: dict(n.props) for k, n in spec["fields"].items()}
    options = {k: {} for k in fields}

    def add_options(key, nodes):
        for opt in of(nodes, "option"):
            if len(opt.args) != 2 or not all(isinstance(v, str) for v in opt.args):
                raise ValueError(f"{key}: option requires identifier and description")
            option = slug(opt.args[0])
            options[key][option] = opt.args[1]
            if "alias" in opt.props:
                fields[key].setdefault("aliases", {})[option] = opt.props["alias"]

    for k, n in spec["fields"].items():
        add_options(k, n.children)
    limit = unique(spec["nodes"], "limit", True)
    limit = arg(limit) if limit else 5
    path = private_path(project, f"customization/{spec['name']}.kdl")
    for f in (root / "customization.kdl", path):
        if not f.exists():
            continue
        for node in kdl.read(f):
            if node.name == "limit":
                limit = arg(node)
            elif node.name == "field":
                key = slug(arg(node))
                fields.setdefault(key, {}).update(node.props)
                options.setdefault(key, {})
                add_options(key, node.children)
            else:
                raise ValueError(f"Unsupported customization {node.name}")
    if type(limit) != int or limit < 1:
        raise ValueError("Page size must be a positive integer")
    for key, field in fields.items():
        if options[key] and "active" in field and field["active"] not in options[key]:
            raise ValueError(f"{key}: unknown active option {field['active']}")
    return fields, options, limit


def customize(project, name, field, value=None, option=None, description=None):
    with locked(project, "customization-" + slug(name)):
        return _save_customization(project, name, field, value, option, description)


def _save_customization(project, name, field, value, option, description):
    path = private_path(project, f"customization/{slug(name)}.kdl")
    nodes = kdl.read(path) if path.exists() else []
    if field == "limit":
        if not str(value).isdigit() or int(value) < 1:
            raise ValueError("Page size must be a positive integer")
        nodes = [n for n in nodes if n.name != "limit"] + [
            kdl.Node("limit", [int(value)])
        ]
    else:
        f = index(nodes, "field").get(slug(field))
        if not f:
            f = kdl.Node("field", [field])
            nodes.append(f)
        if option:
            if not description:
                raise ValueError("An option needs a description")
            f.children = [c for c in f.children if c.args[0] != option]
            f.children.append(kdl.Node("option", [slug(option), description]))
        if value is not None:
            f.props["active"] = value
    atomic(path, kdl.dumps(nodes))
    return dict(path=str(path), field=field)


def letter(index):
    label = ""
    index += 1
    while index:
        index, digit = divmod(index - 1, 26)
        label = ascii_uppercase[digit] + label
    return label


def page_options(options, page, limit):
    pages = max(1, (len(options) + limit - 1) // limit)
    if not 1 <= page <= pages:
        raise ValueError(f"Page must be between 1 and {pages}")
    return dict(
        page=page,
        pages=pages,
        limit=limit,
        options=[
            dict(letter=letter(i), id=key, description=label)
            for i, (key, label) in enumerate(
                list(options.items())[(page - 1) * limit : page * limit]
            )
        ],
    )


def selection_letter(answer):
    value = answer.strip().upper()
    return {"А": "A", "В": "B", "С": "C"}.get(value, value)


def match_option(options, answer, menu):
    letter = next(
        (o["id"] for o in menu["options"] if selection_letter(answer) == o["letter"]),
        None,
    )
    if letter:
        return [letter]

    def normalize(s):
        return s.casefold().strip().removeprefix("for ").removeprefix("для ")

    needle = normalize(answer)
    exact = [
        k
        for k, v in options.items()
        if needle
        in (normalize(k), normalize(v), normalize(menu.get("aliases", {}).get(k, "")))
    ]
    return exact or [
        k
        for k, v in options.items()
        if needle and any(needle in normalize(x) for x in (k, v))
    ]


def assembled_markdown(spec, sections):
    final = spec["final"]
    text = final.props.get("separator", "\n\n").join(sections[k] for k in spec["order"])
    if final.props.get("toc"):
        used = {}
        links = []
        for level, title in headings(text):
            anchor = re.sub(r"[^\w -]", "", title.casefold()).replace(" ", "-")
            index = used.get(anchor, 0)
            used[anchor] = index + 1
            links.append(
                "  " * (level - 1)
                + f"- [{title}](#{quote(anchor)}"
                + (f"-{index}" if index else "")
                + ")"
            )
        text = "\n".join(links) + "\n\n" + text
    return text


def final_text(spec, sections):
    final = spec["final"]
    if final.props.get("approval") in ("human", True):
        raise ValueError("Final document requires a separate trusted host review")
    text = assembled_markdown(spec, sections)
    issues = verify(text, final)
    if issues:
        raise ValueError("\n".join(issues))
    return text
