"""Read-only view of host approval receipts. The agent cannot vote via this socket."""
import hashlib
import json
import os
import socket
from pathlib import Path
import stat


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


HOST_POLICY = Path("/etc/skill-sdk/review-host.json")


def trusted_socket(requested):
    """The machine owner pins the endpoint outside the project's configuration."""
    if not HOST_POLICY.is_file():
        raise ValueError(f"Trusted review endpoint is not provisioned in {HOST_POLICY}")
    for path in (HOST_POLICY, HOST_POLICY.parent):
        info = path.lstat()
        if info.st_uid != 0 or stat.S_ISLNK(info.st_mode) or info.st_mode & 0o022:
            raise ValueError("Review endpoint policy must be root-owned and protected")
    pinned = json.loads(HOST_POLICY.read_bytes())["socket"]
    if not Path(pinned).is_absolute() or str(requested) != pinned:
        raise ValueError("Requested endpoint differs from the machine's trusted review socket")
    return pinned


def current(subject):
    return query_receipt(subject, None, required=True)


def lookup(subject, sha256):
    return query_receipt(subject, sha256)


def query_receipt(subject, sha256, required=False):
    path = os.environ.get("SKILL_SDK_REVIEW_SOCKET") or os.environ.get("SKILL_SDK_RUN_SOCKET")
    if not path:
        if required:
            raise ValueError("Reconnect the trusted host before revising an existing document")
        return None
    path = trusted_socket(path)
    with socket.socket(socket.AF_UNIX) as channel:
        channel.settimeout(3)
        channel.connect(path)
        message = json.dumps({"subject": subject, "sha256": sha256}) + "\n"
        channel.sendall(message.encode())
        with channel.makefile("rb") as stream:
            response = json.loads(stream.readline(8192))
    if response.get("error"):
        raise ValueError(response["error"])
    receipt = response.get("receipt")
    if receipt and (receipt.get("subject") != subject or (sha256 is not None and receipt.get("sha256") != sha256)):
        raise ValueError("Host replied about a different section or version")
    return receipt


def run_query(path, operation, *args, **kwargs):
    with socket.socket(socket.AF_UNIX) as channel:
        channel.settimeout(15)
        channel.connect(str(path))
        message = json.dumps({"operation": operation, "args": args, "kwargs": kwargs}) + "\n"
        channel.sendall(message.encode())
        with channel.makefile("rb") as stream:
            response = json.loads(stream.readline(8_000_000))
    if "error" in response:
        raise ValueError(response["error"])
    return response["result"]


class HostStateClient:
    """Proxy ordinary workflow operations; human decisions stay on the MCP transport."""

    def __init__(self, path=None):
        self.path = trusted_socket(path or os.environ["SKILL_SDK_RUN_SOCKET"])

    def __getattr__(self, name):
        if name not in RUN_OPERATIONS:
            raise AttributeError(name)
        return lambda *args, **kwargs: run_query(self.path, name, *args, **kwargs)


RUN_OPERATIONS = frozenset({
    "start", "snapshot", "runs", "set_input", "submit", "review", "journal",
    "sections", "final", "frozen", "prepare_final", "flag_conflict", "conflicts"
})
