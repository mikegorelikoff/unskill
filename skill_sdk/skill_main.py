"""Private runtime bridge for installed skill-local shell scripts."""
from pathlib import Path
import sys


def run():
    skill = Path(sys.argv[1]).resolve()
    sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(skill / ".vendor")]
    from skill_sdk.cli import main
    return main(["--project", str(skill.parents[3]), *sys.argv[2:]], default_skill=skill.parent.name)


if __name__ == "__main__":
    raise SystemExit(run())
