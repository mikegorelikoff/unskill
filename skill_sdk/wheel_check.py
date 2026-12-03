"""Check an offline target's entire installed requirement closure."""
import sys
from importlib.metadata import distributions

from pip._vendor.packaging.requirements import Requirement
from pip._vendor.packaging.utils import canonicalize_name


def main(directory):
    installed = {canonicalize_name(dist.metadata["Name"]): dist for dist in distributions(path=[directory])}
    pending = [(name, "") for name in installed]
    seen = set()
    while pending:
        name, extra = pending.pop()
        if (name, extra) in seen:
            continue
        seen.add((name, extra))
        for raw in installed[name].requires or ():
            req = Requirement(raw)
            if req.marker and not req.marker.evaluate({"extra": extra}):
                continue
            dep = canonicalize_name(req.name)
            if req.url or dep not in installed or not req.specifier.contains(installed[dep].version, prereleases=True):
                raise SystemExit(f"{name} requires missing or incompatible offline dependency {raw}")
            pending.extend((dep, e) for e in req.extras)


if __name__ == "__main__":
    main(sys.argv[1])
