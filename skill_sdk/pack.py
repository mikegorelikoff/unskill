"""Build and install an offline, content-checked macOS arm64 release."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import platform
import re
import stat
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

from .entrypoint import LEGACY_SHELL_ENTRY
from .kdl import read
from .workflow import load as load_workflow

PYTHON_VERSION = "3.13.14"
RUNTIME_DIGEST = "2f0f7ad75577e2b9caeeb8ee34e87d0c39cea86abf7d4497d1571da643504bb1"
DEFAULT_PYTHON = Path.home() / ".local/share/uv/python/cpython-3.13.14-macos-aarch64-none"
SOURCE_DIRS = {"steps", "scripts", "references", "point-of-view", "templates", "wheels"}
SOURCE_FILES = {"SKILL.md", "config.kdl", "customization.kdl", "requirements.lock", "workflow.kdl"}
LINK = re.compile(r"\[[^\]]*\]\((?:<([^>]+)>|([^\s)]+))(?:\s+[\"'][^\"']*[\"'])?\)")
LOCK = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*==[A-Za-z0-9][A-Za-z0-9.!+_-]*\s+--hash=sha256:[a-f0-9]{64}")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else digest(stream.read())


def tree_digest(entries):
    data = "".join(f"{key}\0{value}\n" for key, value in sorted(entries.items()))
    return digest(data.encode())


def _component(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,100}", value):
        raise ValueError(f"Invalid skill name or version: {value!r}")
    return value


def resolve(project: Path, name: str, version: str | None = None) -> Path:
    base = Path(project) / ".skill-sdk"
    name = _component(name)
    if version is None:
        version = (base / "active" / name).readlink().name
    path = base / "packs" / name / _component(version)
    if not (path / "config.kdl").is_file():
        raise ValueError(f"Missing installed skill {name} {version}")
    return path


def _runtime(root):
    if root is None:
        running = Path(sys.executable).resolve().parent.parent
        root = running if (running / "BUILD").is_file() and (running / "bin/python3.13").is_file() else DEFAULT_PYTHON
    root = Path(root).resolve()
    if root.is_file():
        root = root.parent.parent
    if not (root / "bin/python3.13").is_file():
        raise ValueError(f"Missing standalone CPython {PYTHON_VERSION} macOS arm64 at {root}")
    files = {p.relative_to(root).as_posix(): p for p in (root / "lib").rglob("*")
             if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"}
    files.update({name: root / name for name in ("bin/python3.13", "BUILD")})
    if tree_digest({k: file_digest(v) for k, v in files.items()}) != RUNTIME_DIGEST:
        raise ValueError("Bundled CPython tree differs from the pinned macOS arm64 distribution")
    return root, files


def _identity(source):
    nodes = read(source / "config.kdl")
    def single(key):
        hits = [n for n in nodes if n.name == key]
        if len(hits) != 1 or len(hits[0].args) != 1:
            raise ValueError(f"{source}/config.kdl requires one {key}")
        return _component(hits[0].args[0])
    dependencies = []
    for node in nodes:
        if node.name == "dependency":
            if len(node.args) != 2:
                raise ValueError("dependency requires a skill name and an exact version")
            dependencies.append(tuple(_component(x) for x in node.args))
    return (single("name"), single("version")), dependencies


def _graph(source, snapshot=None):
    found, visiting = {}, set()
    def visit(folder, expected=None):
        local = snapshot(folder) if snapshot else folder
        pair, dependencies = _identity(local)
        if expected and pair != expected:
            raise ValueError(f"Expected nested skill {expected}, found {pair} in {folder}")
        if pair in visiting:
            raise ValueError(f"Cyclic skill dependency at {pair}")
        if pair in found:
            return
        visiting.add(pair)
        found[pair] = local
        for name, version in dependencies:
            dep = source.parent / name
            if (dep / version / "config.kdl").is_file():
                dep = dep / version
            if not (dep / "config.kdl").is_file():
                raise ValueError(f"{pair} requires missing skill {name} {version}")
            visit(dep, (name, version))
        visiting.remove(pair)
    visit(source)
    return found


def _source_files(folder, validate_links=True):
    files = {}
    for entry in folder.iterdir():
        if entry.name in SOURCE_FILES:
            paths = [entry]
        elif entry.name in SOURCE_DIRS:
            if entry.is_symlink():
                raise ValueError(f"Unsupported skill directory link: {entry}")
            paths = entry.rglob("*")
        else:
            continue
        for path in paths:
            if path.is_symlink():
                raise ValueError(f"Unsupported skill file link: {path}")
            if path.is_file() and _ships(path.relative_to(folder).as_posix()):
                files[path.relative_to(folder).as_posix()] = path
    for name in ("SKILL.md", "config.kdl"):
        if name not in files:
            raise ValueError(f"Missing {folder / name}")
    if not validate_links:
        return files
    for name, path in files.items():
        if path.suffix.lower() != ".md":
            continue
        for match in LINK.finditer(path.read_text()):
            ref = urlsplit(match.group(1) or match.group(2))
            if ref.scheme in ("https", "http", "mailto") or not ref.path:
                continue
            target = (path.parent / unquote(ref.path)).resolve()
            if not target.is_relative_to(folder) or target.relative_to(folder).as_posix() not in files:
                raise ValueError(f"{name} refers to missing packaged material {ref.path}")
    return files


def _install_wheels(python, source, target):
    lock = source / "requirements.lock"
    if not lock.is_file():
        if (source / "wheels").exists():
            raise ValueError(f"{source} has wheels but no requirements.lock")
        return
    lines = [line.strip() for line in lock.read_text().splitlines() if line.strip() and not line.startswith("#")]
    if not lines:
        return
    if any(not LOCK.fullmatch(line) for line in lines):
        raise ValueError(f"{lock} requires exact versions and a SHA-256 per wheel")
    cmd = [str(python), "-I", "-B", "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
           "--no-index", "--no-cache-dir", "--no-deps", "--no-compile", "--only-binary=:all:", "--require-hashes",
           "--target", str(target), "--find-links", str(source / "wheels"), "-r", str(lock)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode:
        raise ValueError(f"Invalid macOS arm64 wheel bundle for {source.name}: {result.stderr.strip()}")
    # Evaluate dependency markers using the actual target interpreter.
    verify = Path(__file__).with_name("wheel_check.py")
    check = subprocess.run([str(python), "-I", "-B", str(verify), str(target)], capture_output=True, text=True)
    if check.returncode:
        raise ValueError(f"Invalid offline dependencies for {source.name}: {check.stderr.strip()}")


def _members_base(name):
    path = PurePosixPath(name)
    if path.is_absolute() or path.as_posix() != name or ".." in path.parts or "\\" in name:
        raise ValueError(f"Unsafe archive path {name!r}")
    return path.parts[0]


def _write_member(archive, name, data):
    info = zipfile.ZipInfo(name)
    info.external_attr = (stat.S_IFREG | 0o644) << 16
    archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=1)


def build(source: Path, output: Path, python: Path | None = None, *,
          expected_inventories=None, expected_root=None) -> Path:
    if not expected_inventories or expected_root is None or any(v is None for v in expected_inventories.values()):
        raise ValueError("Build requires the approved author handoff for each skill. Run the build command in the author project.")
    return _build(Path(source).resolve(), Path(output), python, expected_inventories, expected_root)


def build_sdk(output: Path, python: Path | None = None) -> Path:
    return _build(None, Path(output), python)


def _ships(relative):
    path = PurePosixPath(relative)
    return (relative in SOURCE_FILES or path.parts[0] in SOURCE_DIRS) and not any(
        p.startswith(".") or p == "__pycache__" for p in path.parts) and path.suffix != ".pyc"


def _build(source, output, python, expected_inventories=None, expected_root=None):
    runtime, runtime_files = _runtime(python)
    files = {"python/" + k: v for k, v in runtime_files.items()}
    files["sdk/LICENSE"] = Path(__file__).resolve().parents[1] / "LICENSE"
    for path in Path(__file__).parent.glob("*.py"):
        files["sdk/skill_sdk/" + path.name] = path
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as temp:
        stage = Path(temp)
        def snapshot(folder):
            dest = Path(tempfile.mkdtemp(dir=stage))
            for relative, original in _source_files(folder, validate_links=False).items():
                path = dest / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(original.read_bytes())
            return dest

        graph = _graph(source, snapshot) if source else {}
        root = next(iter(graph), None)
        if expected_root is not None and root != expected_root:
            raise ValueError(f"Root skill identity differs from checked source: expected {expected_root}, got {root}")
        if expected_inventories is not None and graph.keys() != expected_inventories.keys():
            raise ValueError("Skill dependency graph differs from checked versions")
        label = "-".join(root) if root else "skill-sdk"
        archive_path = output / f"{label}-macos-arm64.zip"
        checked_hashes = {}
        for (name, version), folder in graph.items():
            source_files = _source_files(folder)
            inventory = (expected_inventories or {}).get((name, version))
            if inventory is not None:
                approved = {k: v for k, v in inventory.items() if _ships(k)}
                if approved.keys() != source_files.keys():
                    raise ValueError(f"Packaged files differ from approved inventory for {name} {version}")
                checked_hashes.update({f"packs/{name}/{version}/{k}": value for k, value in approved.items()})
            load_workflow(folder, authoring=True)
            if not any(f"scripts/{name}.{ext}" in source_files for ext in ("sh","py")):
                raise ValueError(f"Missing skill entry scripts/{name}.sh")
            _install_wheels(runtime / "bin/python3.13", folder, stage / "vendor" / name / version)
            files.update({f"packs/{name}/{version}/{k}": v for k, v in source_files.items()})
        manifest = {"standalone": bool(root), "schema": 1, "platform": "macos-arm64", "python": PYTHON_VERSION, "root": root,
                    "skills": list(graph), "files": {}}
        with zipfile.ZipFile(stage / "archive.zip", "w") as archive:
            for name, path in sorted(files.items()):
                data = path.read_bytes()
                sha = digest(data)
                if name in checked_hashes and checked_hashes[name] != sha:
                    raise ValueError(f"Packaged bytes differ from approved inventory: {name}")
                manifest["files"][name] = sha
                _write_member(archive, name, data)
            runtime_manifest = {k.removeprefix("python/"): v for k, v in manifest["files"].items()
                                if k.startswith("python/")}
            if tree_digest(runtime_manifest) != RUNTIME_DIGEST:
                raise ValueError("Archived Python runtime differs from the pinned distribution")
            _write_member(archive, "manifest.json", json.dumps(manifest, sort_keys=True).encode())
        archive_hash = file_digest(stage / "archive.zip")
        os.replace(stage / "archive.zip", archive_path)
        installer = stage / "install.sh"
        installer.write_text(_INSTALLER.replace("@ARCHIVE@", archive_path.name).replace("@DIGEST@", archive_hash))
        installer.chmod(0o755)
        os.replace(installer, output / "install.sh")
        prompt = stage / "INSTALL.md"
        prompt.write_text(f"Verify {archive_path.name} has SHA-256 `{archive_hash}`. "
                          "From the release directory run `./install.sh /absolute/path/to/project`.\n\n"
                          + handoff(root))
        os.replace(prompt, output / "INSTALL.md")
    return archive_path


def handoff(root):
    if root:
        name, version = root
        return (f"Installed skill: {name}, version {version}. Open `.agents/skills/{name}/SKILL.md`. "
                "From the receiving project's root run the following command using the user's task title.\n\n"
                f'```sh\n./.agents/skills/{name}/scripts/{name}.sh activate --task "Task title"\n```\n'
                "Show each returned question and resume the indicated run.\n")
    return ("From the project root run `.skill-sdk/bin/sdk init`, passing any project values already supplied. "
            "For a needs_input result, show only the returned field's question. Use the project name with "
            "`--name`, the artifact directory with `--artifacts` (default `_outdir_arfiracts/`), "
            "and each allowed model with `--model`. Repeat init with all accumulated answers until ready. "
            "Read back the values using `.skill-sdk/bin/sdk settings`. "
            "Offer to start the brief or exit. For the brief run `.skill-sdk/bin/sdk author guide` "
            "and present its first question.\n")


_INSTALLER = """#!/bin/sh
set -eu
[ "$(uname -sm)" = "Darwin arm64" ] || { echo 'macOS arm64 required' >&2; exit 1; }
release=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
archive="$release/@ARCHIVE@"
[ "$(shasum -a 256 "$archive" | cut -d' ' -f1)" = '@DIGEST@' ] || { echo 'Archive checksum mismatch' >&2; exit 1; }
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
unzip -qq "$archive" 'python/*' 'sdk/*' -d "$stage"
chmod +x "$stage/python/bin/python3.13"
"$stage/python/bin/python3.13" -IB -c 'import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); from skill_sdk.pack import install; print(install(Path(sys.argv[2]),Path(sys.argv[3])))' "$stage/sdk" "$archive" "${1:-.}"
"""


def _atomic(path, text, executable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        out.write(text.encode())
    tmp.chmod(0o755 if executable else 0o644)
    os.replace(tmp, path)


def _verify_existing(folder, hashes):
    for name, expected in hashes.items():
        path = folder / name
        if not path.is_file() or file_digest(path) != expected:
            raise ValueError(f"Installed immutable file differs: {path}")


def _install_locked(archive, project, base, stage):
    if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
        raise ValueError("The release requires macOS arm64")
    with zipfile.ZipFile(archive) as src:
        manifest = json.loads(src.read("manifest.json"))
        if (manifest["schema"], manifest["platform"], manifest["python"]) != (1, "macos-arm64", PYTHON_VERSION):
            raise ValueError("Unsupported release manifest")
        hashes = manifest["files"]
        names = src.namelist()
        if len(names) != len(set(names)) or set(names) != set(hashes) | {"manifest.json"}:
            raise ValueError("Manifest and archive entries differ")
        for name, expected in hashes.items():
            if _members_base(name) not in ("packs", "python", "sdk"):
                raise ValueError(f"Unsupported archive path {name}")
            data = src.read(name)
            if digest(data) != expected:
                raise ValueError(f"Checksum mismatch: {name}")
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    def subset(prefix):
        return {k[len(prefix):]: v for k, v in hashes.items() if k.startswith(prefix)}
    runtime_hashes = subset("python/")
    if tree_digest(runtime_hashes) != RUNTIME_DIGEST:
        raise ValueError("Python runtime does not match the pinned distribution")
    python = stage / "python/bin/python3.13"
    python.chmod(0o755)
    (python.parent / "python3").symlink_to(python.name)
    (python.parent / "python").symlink_to(python.name)
    probe = subprocess.check_output([str(python), "-IB", "-c",
        "import platform, sqlite3, ssl; print(platform.python_version(), platform.machine())"], text=True).strip()
    if probe != PYTHON_VERSION + " arm64":
        raise ValueError(f"Unexpected runtime: {probe}")
    sdk_hashes = subset("sdk/")
    sdk_id = tree_digest(sdk_hashes)
    sdk_target = base / "sdk" / sdk_id
    root = manifest["root"]
    skills = [tuple(_component(x) for x in item) for item in manifest["skills"]]
    if root is not None and tuple(root) not in skills:
        raise ValueError("Root skill missing in release")
    if root:
        link = project / ".agents/skills" / root[0]
        active = base / "active" / root[0]
        if link.is_symlink():
            if link.readlink() != Path(os.path.relpath(active, link.parent)):
                raise ValueError(f"Unmanaged agent skill link at {link}")
        elif link.exists():
            raise ValueError(f"Existing agent skill at {link}")
    standalone = bool(root and manifest.get("standalone"))
    prepared = []
    for name, version in skills:
        folder = stage / "packs" / name / version
        pair, dependencies = _identity(folder)
        if pair != (name, version) or any(dep not in skills for dep in dependencies):
            raise ValueError(f"Unresolved skill identity or dependency in {folder}")
        target = base / "packs" / name / version
        expected = subset(f"packs/{name}/{version}/")
        if target.exists():
            if (target / ".content-sha256").read_text().strip() != tree_digest(expected):
                raise ValueError(f"Version {name} {version} already has different contents")
            # The entry point is wrapped at install, so compare its preserved source.
            if f"scripts/{name}.py" in expected and (target / "scripts/.source.py").exists():
                expected["scripts/.source.py"] = expected.pop(f"scripts/{name}.py")
            _verify_existing(target, expected)
            shell_entry = target / "scripts" / (name + ".sh")
            if not shell_entry.exists() and (target / "scripts/.source.py").is_file():
                _atomic(shell_entry, LEGACY_SHELL_ENTRY, executable=True)
            continue
        _install_wheels(python, folder, folder / ".vendor")
        (folder / ".content-sha256").write_text(tree_digest(expected))
        entry = folder / "scripts" / (name + ".py")
        shell_entry = folder / "scripts" / (name + ".sh")
        portable = standalone
        if portable:
            shutil.copytree(stage / "python", folder / ".runtime", copy_function=os.link, symlinks=True)
        if entry.is_file() and not portable:
            entry.rename(entry.parent / ".source.py")
            entry.write_text("import runpy, sys\nfrom pathlib import Path\n"
                             "skill = Path(__file__).resolve().parents[1]\n"
                             f"sys.path[:0] = [str(skill.parents[2] / 'sdk' / '{sdk_id}'), str(skill / '.vendor')]\n"
                             "runpy.run_path(str(skill / 'scripts/.source.py'), run_name='__main__')\n")
        shell_entry = folder / "scripts" / (name + ".sh")
        if not shell_entry.exists():
            shell_entry.write_text(LEGACY_SHELL_ENTRY)
        if not portable:
            (folder / ".sdk-revision").write_text(sdk_id)
        for script in (folder / "scripts").rglob("*.sh"):
            script.chmod(0o755)
        prepared.append((folder, target))
    if root and len(skills) > 1:
        root_folder = stage / "packs" / root[0] / root[1]
        if (root_folder / ".runtime").is_dir():
            for child, revision in skills:
                if [child, revision] == root:
                    continue
                folder = base / "packs" / child / revision
                if not folder.exists():
                    folder = stage / "packs" / child / revision
                shutil.copytree(folder, root_folder / "dependencies" / child / revision,
                                copy_function=os.link, symlinks=True, ignore=shutil.ignore_patterns("dependencies"))
    for folder, target in prepared:
        target.parent.mkdir(parents=True, exist_ok=True)
        folder.rename(target)
    launcher = ("""#!/bin/sh
set -eu
base=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
exec "$base/python/bin/python3" -IB -c 'import sys; sys.path.insert(0,sys.argv.pop(1)); from skill_sdk.@MODULE@ import main; raise SystemExit(main())' "$base/sdk/@SDK@" "$@"
""").replace("@SDK@", sdk_id)
    if not standalone:
        sdk_target.parent.mkdir(exist_ok=True)
        if (base / "python").exists():
            _verify_existing(base / "python", runtime_hashes)
        else:
            (stage / "python").rename(base / "python")
        if sdk_target.exists():
            _verify_existing(sdk_target, sdk_hashes)
        else:
            (stage / "sdk").rename(sdk_target)
        for command, module in (("sdk", "cli"), ("review-host", "review_host")):
            _atomic(base / "bin" / command, launcher.replace("@MODULE@", module), executable=True)
    if root:
        name, version = root
        target = base / "packs" / name / version
        link.parent.mkdir(parents=True, exist_ok=True)
        if not link.is_symlink():
            link.symlink_to(os.path.relpath(active, link.parent))
        active.parent.mkdir(exist_ok=True)
        pointer = stage / "active-link"
        pointer.symlink_to(os.path.relpath(target, active.parent))
        os.replace(pointer, active)
        return {"name": name, "version": version, "path": str(target)}
    return {"name": "skill-sdk", "version": sdk_id, "path": str(base / "bin/sdk")}


def install(archive: Path, project: Path) -> dict:
    project = Path(project).resolve()
    base = project / ".skill-sdk"
    base.mkdir(parents=True, exist_ok=True)
    with (base / "install.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with tempfile.TemporaryDirectory(dir=base) as temp:
            return _install_locked(Path(archive), project, base, Path(temp))
