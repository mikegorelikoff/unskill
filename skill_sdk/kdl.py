"""Small strict KDL profile for SDK configuration (nodes, properties and blocks)."""

from dataclasses import dataclass, field
import json
from pathlib import Path
import re


@dataclass
class Node:
    name: str
    args: list = field(default_factory=list)
    props: dict = field(default_factory=dict)
    children: list = field(default_factory=list)


TOKEN = re.compile(
    r'(?P<space>[ \t]+|//[^\n]*)|(?P<end>[\n;])|(?P<quoted>"(?:[^"\\\n]|\\.)*")|(?P<symbol>[{}=])|(?P<word>[^\s{}=;"\\]+)'
)
IDENT = re.compile(r"[a-zA-Z_][\w.-]*\Z")


def parse(source):
    tokens = []
    pos = 0
    source = source.replace("\r\n", "\n")
    while pos < len(source):
        tok = TOKEN.match(source, pos)
        if not tok:
            raise ValueError(f"Invalid KDL near {source[pos : pos + 24]!r}")
        if tok.lastgroup != "space":
            tokens.append((tok.lastgroup, tok[0]))
        pos = tok.end()
    tokens.append(("eof", ""))
    index = 0

    def scalar():
        nonlocal index
        kind, raw = tokens[index]
        index += 1
        if kind == "quoted":
            return json.loads(raw)
        if kind == "word":
            if raw in ("#true", "#false"):
                return raw == "#true"
            if re.fullmatch(r"-?(0|[1-9]\d*)", raw):
                return int(raw)
            if IDENT.fullmatch(raw):
                return raw
        raise ValueError(f"Expected KDL value, got {raw!r}")

    def block(nested=False):
        nonlocal index
        nodes = []
        while True:
            while tokens[index][0] == "end":
                index += 1
            if nested and tokens[index][1] == "}":
                index += 1
                return nodes
            if tokens[index][0] == "eof" and not nested:
                return nodes
            name = scalar()
            if not isinstance(name, str) or not IDENT.fullmatch(name):
                raise ValueError(f"Invalid KDL node name {name!r}")
            node = Node(name)
            while tokens[index][0] not in ("end", "eof") and tokens[index][1] != "}":
                if tokens[index][1] == "{":
                    index += 1
                    node.children = block(True)
                    if (
                        tokens[index][0] not in ("end", "eof")
                        and tokens[index][1] != "}"
                    ):
                        raise ValueError("Expected newline after KDL block")
                    break
                val = scalar()
                if tokens[index][1] == "=":
                    if (
                        not isinstance(val, str)
                        or not IDENT.fullmatch(val)
                        or val in node.props
                    ):
                        raise ValueError(f"Invalid or repeated property {val!r}")
                    index += 1
                    node.props[val] = scalar()
                else:
                    node.args.append(val)
            nodes.append(node)

    return block()


def read(path: Path):
    return parse(path.read_text(encoding="utf-8"))


def dumps(nodes, indent=""):
    def quote(v):
        if isinstance(v, bool):
            return "#true" if v else "#false"
        return json.dumps(v, ensure_ascii=False)

    lines = []
    for node in nodes:
        line = indent + " ".join(
            [
                node.name,
                *(quote(v) for v in node.args),
                *(f"{k}={quote(v)}" for k, v in node.props.items()),
            ]
        )
        if node.children:
            line += " {\n" + dumps(node.children, indent + "    ") + indent + "}"
        lines.append(line)
    return "".join(line + "\n" for line in lines)
