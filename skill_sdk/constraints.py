"""Structural and inclusive length constraints for workflow Markdown."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Heading:
    level: int
    title: str
    start: int
    body_start: int


def _scan(text):
    """Locate ATX headings, preserving source offsets, whitespace and line endings."""
    found = []
    offset = 0
    fence = None
    for line in text.splitlines(keepends=True):
        content = line.rstrip('\r\n')
        fence_match = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', content)
        if fence_match:
            mark, rest = fence_match.groups()
            if fence is None and (mark[0] == '~' or '`' not in rest):
                fence = mark
            elif fence and mark.startswith(fence) and not rest.strip():
                fence = None
        elif fence is None:
            match = re.fullmatch(r' {0,3}(#{1,6})(?:[ \t]+(.*)|$)', content)
            if match:
                title = re.sub(r'(?:^|[ \t]+)#+[ \t]*$', '', match[2] or '').strip()
                found.append(Heading(len(match[1]), title, offset, offset + len(line)))
        offset += len(line)
    return found


def headings(text):
    return [(h.level, h.title) for h in _scan(text)]


def _only_arg(node):
    if len(node.args) != 1 or not isinstance(node.args[0], str) or not node.args[0]:
        raise ValueError(f'{node.name} requires one nonempty string argument')
    return node.args[0]


def _check_bound(bound):
    unit = _only_arg(bound)
    if unit not in ('words', 'characters', 'lines', 'bytes'):
        raise ValueError(f'Unknown length unit: {unit}')
    limits = bound.props
    if bound.children or not limits or limits.keys() - {'min', 'max'}:
        raise ValueError('Length accepts only min and max')
    if any(type(n) is not int or n < 0 for n in limits.values()):
        raise ValueError('Length requires a nonnegative integer min or max')
    if limits.get('min', 0) > limits.get('max', float('inf')):
        raise ValueError('Invalid length interval')


def check_contract(node):
    if node.name == 'final':
        unknown = set(node.props) - {'separator', 'approval', 'toc'}
        if unknown or node.args:
            raise ValueError(f'Unsupported final arguments or properties: {sorted(unknown)}')
        if not isinstance(node.props.get('separator', ''), str):
            raise ValueError('Final separator must be a string')
        if type(node.props.get('toc', False)) is not bool:
            raise ValueError('Final toc must be boolean')
        approval = node.props.get('approval', False)
        if type(approval) is not bool and approval not in ('human', 'agent'):
            raise ValueError('Final approval must be human, agent, or a boolean')
    for child in node.children:
        if child.name == 'length':
            _check_bound(child)
        elif child.name == 'heading':
            _only_arg(child)
            level = child.props.get('level', 2)
            if child.props.keys() - {'level'} or type(level) is not int or not 1 <= level <= 6:
                raise ValueError('Heading accepts a level from 1 to 6')
            for bound in child.children:
                if bound.name != 'length':
                    raise ValueError(f'Unsupported heading constraint: {bound.name}')
                _check_bound(bound)
        elif node.name == 'final':
            if child.name != 'include' or child.props or child.children:
                raise ValueError(f'Unsupported final directive: {child.name}')
            _only_arg(child)


def _length_issues(text, bounds, location):
    issues = []
    for bound in bounds:
        if bound.name != 'length':
            continue
        unit = _only_arg(bound)
        if unit == 'lines':
            count = len(text.splitlines())
        elif unit == 'words':
            count = len(text.split())
        elif unit == 'bytes':
            count = len(text.encode('utf-8'))
        elif unit == 'characters':
            count = len(text)
        else:
            raise ValueError(f'Unknown length unit: {unit}')
        lo, hi = bound.props.get('min', 0), bound.props.get('max')
        if count < lo or (hi is not None and count > hi):
            issues.append(f'{location}: Expected {unit} min={lo} max={hi}; actual {count}')
    return issues


def verify(text, node):
    location = f'{node.name} {" ".join(map(str, node.args))}'.strip()
    problems = _length_issues(text, node.children, location)
    found = _scan(text)
    cursor = 0
    for rule in node.children:
        if rule.name != 'heading':
            continue
        title, level = _only_arg(rule), rule.props.get('level', 2)
        matches = [i for i, h in enumerate(found) if (h.level, h.title) == (level, title)]
        choices = [i for i in matches if i >= cursor]
        if not choices:
            problems.append(f'{location}: Expected heading in order: {(level, title)}; '
                            f'actual {[(h.level,h.title) for h in found]}')
            continue
        if rule.children and len(matches) != 1:
            problems.append(f'{location}: Expected one level {level} heading {title!r}; actual {len(matches)}')
            continue
        index = choices[0]
        cursor = index + 1
        if rule.children:
            end = next((h.start for h in found[cursor:] if h.level <= level), len(text))
            body = text[found[index].body_start:end]
            problems.extend(_length_issues(body, rule.children, f'{location} / {title}'))
    return problems
