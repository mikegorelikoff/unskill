"""Resolve Markdown fragments against the exact referenced file revision."""

import hashlib
import re

from . import workflow as wf
from .review_client import lookup


BOUNDARY = re.compile(r"<!--\s*(?:fragment\s+([a-z0-9-]+)|(/fragment))\s*-->")
OUTDATED = re.compile(r"<outdated\b")


def fragments(text):
    spans = {}
    open_fragment = None
    for hit in BOUNDARY.finditer(text):
        if hit[1]:
            if open_fragment or hit[1] in spans:
                raise ValueError("Nested or duplicate reference fragment")
            open_fragment = (hit[1], hit.start(), hit.end())
        elif open_fragment:
            key, start, body = open_fragment
            spans[key] = (start, body, hit.start(), hit.end())
            open_fragment = None
        else:
            raise ValueError("Unmatched reference fragment end")
    if open_fragment:
        raise ValueError("Missing reference fragment end")
    return spans


def resolve_material(root, node):
    path = wf.arg(node)
    content = wf.material(root, path)
    if OUTDATED.search(content):
        raise ValueError(
            f"{path}: use a version-bound outdated directive with a fragment identifier"
        )
    sha = hashlib.sha256(content.encode()).hexdigest()
    spans = fragments(content)
    skip = set()
    for mark in node.children:
        if mark.name != "outdated":
            raise ValueError(f"{path}: unexpected {mark.name} rule")
        key = wf.arg(mark)
        expected = mark.props.get("sha256", "")
        if not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise ValueError(f"{path}#{key}: missing exact source digest")
        if expected != sha:
            continue
        if key not in spans:
            raise ValueError(f"{path}#{key}: fragment is missing in revision {sha}")
        if "subject" in mark.props or "receipt_sha256" in mark.props:
            subject, proof = mark.props.get("subject"), mark.props.get("receipt_sha256")
            if not subject or not proof or not lookup(subject, proof):
                raise ValueError(
                    f"{path}#{key}: waiting for host approval of outdated annotation"
                )
        skip.add(key)
    target = node.props.get("fragment")
    if target:
        if target not in spans or target in skip:
            raise ValueError(
                f"{path}#{target}: required current fragment unavailable at {sha}"
            )
        _, start, end, _ = spans[target]
        text = content[start:end]
    else:
        text_parts = []
        cursor = 0
        for key, (begin, start, end, after) in spans.items():
            text_parts.append(content[cursor:begin])
            if key not in skip:
                text_parts.append(content[start:end])
            cursor = after
        text = "".join(text_parts) + content[cursor:]
    if not text.strip():
        raise ValueError(f"{path}: current material is empty")
    result = dict(
        kind=node.name, path=path, text=text, sha256=sha, excluded=sorted(skip)
    )
    if node.props.get("template"):
        result["template"] = wf.material(root, node.props["template"])
    return result
