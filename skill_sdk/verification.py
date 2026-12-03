"""Verify the exact local release using its ordinary offline installer."""
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import zipfile
from urllib.parse import urlsplit

from . import pack


def register(commands):
    cmd = commands.add_parser("verify-pack", help="verify a pinned release in a fresh project")
    cmd.add_argument("archive", type=Path)
    cmd.add_argument("--sha256", required=True, help="expected SHA-256 from the release owner")
    cmd.set_defaults(handler=verify_command)
    prompt = commands.add_parser("release-prompt", help="render a pinned Gist body and installation prompt locally")
    prompt.add_argument("archive", type=Path)
    prompt.add_argument("--sha256", required=True, help="independently expected archive SHA-256")
    prompt.add_argument("--repository", required=True, help="https://github.com/OWNER/REPOSITORY")
    prompt.add_argument("--commit", required=True, help="full repository commit SHA")
    prompt.add_argument("--gist", required=True, help="https://gist.github.com/OWNER/GIST_ID")
    prompt.add_argument("--gist-commit", required=True, help="full Gist revision SHA")
    prompt.add_argument("--release-dir", default="", help="directory in the pinned repository, default repository root")
    prompt.set_defaults(handler=release_prompt_command)


def _github_pair(url, host, trailing):
    parsed = urlsplit(url)
    pattern = r"/([A-Za-z0-9][A-Za-z0-9-]{0,38})/(" + trailing + r")/?"
    match = re.fullmatch(pattern, parsed.path)
    if parsed.scheme != "https" or parsed.netloc != host or parsed.query or parsed.fragment or not match:
        raise ValueError(f"Expected a canonical HTTPS {host} URL")
    return match.groups()


def release_prompt_command(args):
    archive = args.archive if args.archive.is_absolute() else args.project / args.archive
    return release_prompt(archive, args.sha256, args.repository, args.commit, args.gist, args.gist_commit, args.release_dir)


def release_prompt(archive, expected, repository, commit, gist, gist_commit, release_dir=""):
    owner, repo = _github_pair(repository, "github.com", r"[A-Za-z0-9_-][A-Za-z0-9_.-]*")
    gist_owner, gist_id = _github_pair(gist, "gist.github.com", r"[a-f0-9]{20,40}")
    for value in (commit, gist_commit):
        if not re.fullmatch(r"[a-f0-9]{40}", value):
            raise ValueError("Provide immutable repository and Gist revisions as full 40-character commit SHAs")
    if release_dir and not all(re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", part)
                               for part in release_dir.split("/")):
        raise ValueError("Expected a relative repository release directory")
    checksum = pack.file_digest(archive)
    if not re.fullmatch(r"[0-9a-fA-F]{64}", expected) or checksum != expected.lower():
        raise ValueError("Release SHA-256 does not match the supplied digest")
    with zipfile.ZipFile(archive) as zipped:
        root = json.loads(zipped.read("manifest.json"))["root"]
    if root is not None:
        if not isinstance(root, list) or len(root) != 2:
            raise ValueError("Invalid archive skill identity")
        root = [pack._component(value) for value in root]
    label = "-".join(root) if root else "skill-sdk"
    if archive.name != label + "-macos-arm64.zip":
        raise ValueError("Expected original release archive filename")
    installer = archive.parent / "install.sh"
    script = pack._INSTALLER.replace("@ARCHIVE@", archive.name).replace("@DIGEST@", checksum)
    if installer.read_bytes() != script.encode():
        raise ValueError("Installer differs from the expected pinned bootstrap")
    directory = (release_dir + "/") if release_dir else ""
    raw = f"https://raw.githubusercontent.com/{owner}/{repo}/{commit}/{directory}"
    gist_raw = f"https://gist.githubusercontent.com/{gist_owner}/{gist_id}/raw/{gist_commit}/INSTALL.md"
    body = (f"# Install {label} on macOS arm64\n\n"
            f"Download `{raw}{archive.name}` and `{raw}install.sh` into a fresh temporary directory. "
            "Keep both filenames. Before execution verify these SHA-256 values with `shasum -a 256`. "
            f"Archive: `{checksum}`. Installer: `{pack.digest(script.encode())}`. "
            "Stop on any mismatch. Run `/bin/sh install.sh /absolute/path/to/the/current/project` "
            "from that temporary directory.\n\n" + pack.handoff(root))
    return {"status": "generated_locally", "gist_filename": "INSTALL.md", "gist_body": body,
            "user_prompt": f"In the current project, read and follow the installation instructions at {gist_raw}",
            "unverified": ["remote_repository_contents", "remote_gist_contents", "installation_from_published_urls"]}


def verify_command(args):
    path = args.archive if args.archive.is_absolute() else args.project / args.archive
    return verify(path, args.sha256)


def _run(args, cwd):
    try:
        result = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"{args[0]} timed out") from exc
    if result.returncode:
        raise ValueError(f"{args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def verify(archive: Path, expected: str) -> dict:
    if not re.fullmatch(r"[a-fA-F0-9]{64}", expected):
        raise ValueError("Provide the complete expected SHA-256")
    expected = expected.lower()
    with TemporaryDirectory() as temp:
        release = Path(temp) / "release"
        project = Path(temp) / "client"
        release.mkdir()
        project.mkdir()
        local = release / archive.name
        shutil.copyfile(archive, local)
        if pack.file_digest(local) != expected:
            raise ValueError("Release SHA-256 does not match the supplied digest")
        with zipfile.ZipFile(local) as zipped:
            manifest = json.loads(zipped.read("manifest.json"))
            root = manifest["root"]
        if not isinstance(root, list) or len(root) != 2:
            raise ValueError("verify-pack requires a skill release")
        name, version = map(pack._component, root)
        if archive.name != f"{name}-{version}-macos-arm64.zip":
            raise ValueError("Release filename differs from the declared identity")
        installer = release / "install.sh"
        content = (archive.parent / installer.name).read_bytes()
        pinned = pack._INSTALLER.replace("@ARCHIVE@", local.name).replace("@DIGEST@", expected)
        if content != pinned.encode():
            raise ValueError("Installer differs from the expected pinned bootstrap")
        installer.write_bytes(content)
        installer.chmod(0o755)
        _run([installer, project], release)
        installed = pack.resolve(project, name)
        if installed != pack.resolve(project, name, version):
            raise ValueError("Installed active version differs from release manifest")
        checks = ["independent_digest", "pinned_installer", "native_clean_install", "active_version", "skill_cli_help"]
        if manifest.get("standalone"):
            detached = Path(temp) / "detached" / name
            shutil.copytree(installed, detached, symlinks=True)
            installed = detached
            shutil.rmtree(project)
            project.mkdir()
            checks.append("standalone_cli_after_removing_installation")
        from .entrypoint import command
        argv = command(installed,name,project)
        script = Path(argv[-1])
        output = _run([*argv, "--help"], project)
        if not all(word in output for word in ("activate", "resume", "submit")):
            raise ValueError(f"Installed skill entry did not expose the workflow commands: {script.name}")
        return {"status": "verified_local_install", "name": name, "version": version,
                "archive_sha256": expected, "checks": checks,
                "outstanding": ["published_repository_and_gist_revisions", "real_chat_workflow",
                                "human_approval_and_final_document_comparison"]}


if __name__ == "__main__":
    raise SystemExit("Use sdk verify-pack --help")
