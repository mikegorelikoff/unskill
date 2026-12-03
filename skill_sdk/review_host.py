"""Trusted stdio MCP peer. Install and launch outside the agent's file permissions."""
import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import socketserver
import sqlite3
import sys
import threading
import uuid

from .review_client import digest, RUN_OPERATIONS
from .state import State

MAX_TEXT = 256_000
SUBJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")


class ReviewLedger:
    def __init__(self, path):
        self.path = path
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sections(
                    subject TEXT PRIMARY KEY, version INTEGER NOT NULL,
                    sha256 TEXT NOT NULL, content TEXT NOT NULL, state TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reviewed_texts(
                    sha256 TEXT PRIMARY KEY, content TEXT NOT NULL);
                INSERT OR IGNORE INTO reviewed_texts SELECT sha256,content FROM sections;
                CREATE TABLE IF NOT EXISTS events(
                    message_id TEXT PRIMARY KEY, client TEXT NOT NULL, subject TEXT NOT NULL,
                    version INTEGER NOT NULL, sha256 TEXT NOT NULL, decision TEXT NOT NULL,
                    at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
            """)
            if "reason" not in {row["name"] for row in db.execute("PRAGMA table_info(events)")}:
                db.execute("ALTER TABLE events ADD COLUMN reason TEXT NOT NULL DEFAULT ''")

    @contextlib.contextmanager
    def connection(self, write=False):
        with contextlib.closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db

    def prepare(self, subject, text, action):
        sha = digest(text)
        with self.connection(write=True) as db:
            row = db.execute("SELECT * FROM sections WHERE subject=?", (subject,)).fetchone()
            if action == "unfreeze":
                if not row or row["state"] != "frozen" or row["sha256"] != sha:
                    raise ValueError("Select the exact frozen version to unfreeze")
                return dict(row)
            if row and row["sha256"] == sha:
                return dict(row)
            if row and row["state"] == "frozen":
                raise ValueError("Section is frozen. Request explicit unfreeze for its current text")
            version = row["version"] + 1 if row else 1
            db.execute("INSERT OR IGNORE INTO reviewed_texts VALUES (?,?)", (sha,text))
            db.execute("INSERT OR REPLACE INTO sections VALUES (?,?,?,?,?)",
                       (subject, version, sha, text, "pending"))
            return dict(subject=subject, version=version, sha256=sha, content=text, state="pending")

    def decide(self, candidate, action, msg_id, client, reason=""):
        self.decide_batch([(candidate, action, msg_id)], client, reason)

    def decide_batch(self, decisions, client, reason):
        with self.connection(write=True) as db:
            for candidate, action, msg_id in decisions:
                expected, new_state = ("pending", "frozen") if action == "approve" else ("frozen", "pending")
                fields = candidate["subject"], candidate["version"], candidate["sha256"]
                cursor = db.execute("UPDATE sections SET state=?, version=version+? "
                                    "WHERE subject=? AND version=? AND sha256=? AND state=?",
                                    (new_state, int(action == "unfreeze"), *fields, expected))
                if cursor.rowcount != 1:
                    raise ValueError("Review became stale. Present the current version again")
                db.execute("INSERT INTO events(message_id,client,subject,version,sha256,decision,reason) "
                           "VALUES(?,?,?,?,?,?,?)", (msg_id, client, *fields, action, reason))

    def receipt(self, subject, sha):
        with self.connection() as db:
            result = db.execute("""
                SELECT e.* FROM sections s JOIN events e
                ON e.subject=s.subject AND e.sha256=s.sha256 AND e.version=s.version
                WHERE s.subject=? AND (? IS NULL OR s.sha256=?) AND s.state='frozen' AND e.decision='approve'
            """, (subject, sha, sha)).fetchone()
            return dict(result) if result else None


class ReceiptQuery(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        try:
            q = json.loads(self.rfile.readline(2_000_000))
            if set(q) == {"operation", "args", "kwargs"} and q["operation"] in RUN_OPERATIONS:
                value = getattr(self.server.runs, q["operation"])(*q["args"], **q["kwargs"])
                self.wfile.write(json.dumps({"result": value}).encode() + b"\n")
                return
            if set(q) != {"subject", "sha256"}:
                raise ValueError("Only receipt lookups are available here")
            response = {"receipt": self.server.ledger.receipt(q["subject"], q["sha256"])}
        except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
            response = {"error": str(exc)}
        try:
            self.wfile.write(json.dumps(response).encode() + b"\n")
        except OSError:
            pass


class QueryServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


def reply(value):
    print(json.dumps({"jsonrpc": "2.0", **value}, ensure_ascii=False), flush=True)


def tool_result(req_id, payload, error=False):
    reply({"id": req_id, "result": {"isError": error, "content": [
        {"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]}})


def serve_mcp(ledger, runs):
    pending = {}
    supports_forms = False
    client = "uninitialized"
    tool = {
        "name": "skill_review", "description": "Show exact Markdown to the user for approval or unfreeze.",
        "inputSchema": {"type": "object", "properties": {
            "subject": {"type": "string"}, "text": {"type": "string"},
            "action": {"type": "string", "enum": ["approve", "unfreeze"]}},
            "required": ["subject", "text", "action"], "additionalProperties": False}}
    run_tool = {"name": "skill_run_review", "description": "Review a stored and checked workflow section.",
                "inputSchema": {"type": "object", "properties": {
                    "run_id": {"type": "string"}, "step_id": {"type": "string"},
                    "revision": {"type": "integer"}, "sha256": {"type": "string"},
                    "action": {"type": "string", "enum": ["accept", "reject", "unfreeze"]},
                    "reason": {"type": "string"}},
                    "required": ["run_id", "step_id", "revision", "sha256", "action"],
                    "additionalProperties": False}}
    reconciliation = {"name":"skill_run_reconcile", "description":"Resolve a reported conflict between two frozen sections.",
        "inputSchema":{"type":"object","properties":{"run_id":{"type":"string"}, "conflict_id":{"type":"string"}},
                       "required":["run_id","conflict_id"],"additionalProperties":False}}
    for line in sys.stdin:
        try:
            req = json.loads(line)
            if not isinstance(req, dict) or req.get("jsonrpc") != "2.0":
                raise ValueError("Invalid JSON-RPC envelope")
        except ValueError:
            reply({"id": None, "error": {"code": -32700, "message": "Invalid JSON-RPC message"}})
            continue
        method = req.get("method")
        req_id = req.get("id")
        params = req.get("params", {})
        try:
            if method == "initialize":
                cap = params.get("capabilities", {}).get("elicitation")
                supports_forms = isinstance(cap, dict) and (not cap or "form" in cap)
                info = params.get("clientInfo", {})
                client = f"{info.get('name', 'unknown')}/{info.get('version', 'unknown')}"
                protocol = params.get("protocolVersion")
                if protocol not in ("2025-11-25", "2025-06-18"):
                    protocol = "2025-11-25"
                reply({"id": req_id, "result": {"protocolVersion": protocol,
                      "capabilities": {"tools": {}}, "serverInfo": {"name": "skill-sdk-review", "version": "0.1.0"}}})
            elif method == "tools/list":
                reply({"id": req_id, "result": {"tools": [tool, run_tool, reconciliation]}})
            elif method == "ping":
                reply({"id": req_id, "result": {}})
            elif method == "tools/call":
                name = params.get("name")
                if name not in {"skill_review", "skill_run_review", "skill_run_reconcile"} or not supports_forms:
                    raise ValueError("This operation needs an MCP host with human form elicitation")
                args = params["arguments"]
                if name == "skill_run_reconcile":
                    if set(args) != {"run_id", "conflict_id"}:
                        raise ValueError("Expected run_id and conflict_id")
                    candidate = next((item for item in runs.conflicts(args["run_id"])
                                      if item["conflict_id"] == args["conflict_id"] and item["status"] == "open"), None)
                    if candidate is None:
                        raise ValueError("No current conflict with these versions")
                    prompt = [candidate["reason"]]
                    for side in ("left", "right"):
                        row = candidate[side]
                        prompt.append(f"{row['step_id']} v{row['revision']} · {row['excerpt']}\n\n{row['text']}")
                    request = str(uuid.uuid4())
                    pending[request] = (req_id, candidate, "resolve", name)
                    reply({"id":request,"method":"elicitation/create","params":{"message":"\n\n".join(prompt),
                           "requestedSchema":{"type":"object","properties":{"explanation":{"type":"string",
                           "title":"Explain how these versions agree"},"confirm":{"type":"boolean",
                           "title":"Resolve conflict for these versions"}},"required":["explanation","confirm"]}}})
                    continue
                action = args["action"]
                if name == "skill_review":
                    if set(args) != {"subject", "text", "action"} or action not in ("approve", "unfreeze"):
                        raise ValueError("Expected subject, text and action")
                    subject, text = args["subject"], args["text"]
                    if not SUBJECT.fullmatch(subject) or not text or len(text.encode()) > MAX_TEXT:
                        raise ValueError("Invalid subject or section size")
                    candidate = ledger.prepare(subject, text, action)
                    if action == "approve" and candidate["state"] == "frozen":
                        tool_result(req_id, ledger.receipt(subject, candidate["sha256"]))
                        continue
                    version, sha = candidate["version"], candidate["sha256"]
                else:
                    if set(args) - {"run_id", "step_id", "revision", "sha256", "action", "reason"}:
                        raise ValueError("Unexpected run review fields")
                    if action not in {"accept", "reject", "unfreeze"}:
                        raise ValueError("Unknown run decision")
                    run, step, version, sha = (args[k] for k in ("run_id", "step_id", "revision", "sha256"))
                    subject = f"{run}/{step}"
                    if action == "unfreeze":
                        text = runs.frozen(run, step, version)
                    else:
                        snap = runs.snapshot(run)
                        item = snap["candidate"]
                        if (not item or snap["status"] != "pending" or item["step_id"] != step
                                or item["revision"] != version):
                            raise ValueError("Presentation is stale; resume the current run")
                        text = item["text"]
                    if digest(text) != sha:
                        raise ValueError("Presentation digest differs from the stored candidate")
                    candidate = args
                request = str(uuid.uuid4())
                pending[request] = (req_id, candidate, action, name)
                prompt = f"{action.upper()} · {subject} · v{version} · SHA-256 {sha}\n\n{text}"
                if name == "skill_run_review" and args.get("reason"):
                    prompt += "\n\nReason: " + args["reason"]
                fields = {"confirm": {"type": "boolean", "title": f"Confirm {action} for this version"}}
                if action == "unfreeze":
                    fields["reason"] = {"type":"string","title":"Why should this exact version be reopened?"}
                reply({"id": request, "method": "elicitation/create", "params": {
                    "message": prompt, "requestedSchema": {"type": "object", "properties": fields,
                        "required": list(fields)}}})
            elif method is None and req_id in pending:
                call, candidate, action, name = pending.pop(req_id)
                result = req.get("result") or {}
                if result.get("action") != "accept" or result.get("content", {}).get("confirm") is not True:
                    tool_result(call, {"status": "awaiting_user", "decision_recorded": False})
                    continue
                try:
                    reason = result["content"].get("reason","").strip()
                    if action == "unfreeze" and not reason:
                        raise ValueError("A reason is required to reopen this version")
                    if name == "skill_run_reconcile":
                        resolution = result["content"].get("explanation", "").strip()
                        if not resolution:
                            raise ValueError("Explain the decision")
                        value = runs.host_resolve_conflict(candidate["run_id"], candidate["conflict_id"],
                                candidate["left"]["revision"], candidate["right"]["revision"], resolution,
                                message_id=req_id, client=client)
                        tool_result(call, value)
                        continue
                    if name == "skill_run_review":
                        snap = runs.host_decide(candidate["run_id"], candidate["step_id"],
                                  candidate["revision"], action, sha256=candidate["sha256"],
                                  message_id=req_id, client=client, reason=reason or candidate.get("reason", ""))
                        tool_result(call, {"run_id": snap["run_id"], "status": snap["status"],
                                           "host_event": req_id})
                        continue
                    ledger.decide(candidate, action, req_id, client, reason)
                    tool_result(call, {"status": "frozen" if action == "approve" else "unfrozen",
                                       "subject": candidate["subject"], "sha256": candidate["sha256"],
                                       "host_event": req_id})
                except (ValueError, sqlite3.Error) as exc:
                    tool_result(call, {"error": str(exc)}, True)
            elif method == "notifications/cancelled":
                for ident, (call, _, _, _) in list(pending.items()):
                    if call == params.get("requestId"):
                        del pending[ident]
            elif method and req_id is not None:
                reply({"id": req_id, "error": {"code": -32601, "message": "Unknown method"}})
        except (TypeError, KeyError, ValueError, sqlite3.Error) as exc:
            if req_id is not None:
                tool_result(req_id, {"error": str(exc)}, True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True, type=Path, help="host-private directory outside agent permissions")
    parser.add_argument("--socket", required=True, type=Path, help="read-only receipt lookup socket in a host-managed directory")
    args = parser.parse_args()
    os.umask(0o077)
    args.store.mkdir(mode=0o700, parents=True, exist_ok=True)
    if args.store.stat().st_mode & 0o077:
        parser.error("The host store directory must be private (mode 0700)")
    ledger = ReviewLedger(args.store / "review.sqlite3")
    with (args.socket.parent / (args.socket.name + ".lock")).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("Receipt socket is already served")
        if args.socket.is_socket():
            args.socket.unlink()
        with QueryServer(str(args.socket), ReceiptQuery) as server:
            server.ledger = ledger
            server.runs = State(args.store / "runs.sqlite3", host_owned=True)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                serve_mcp(ledger, server.runs)
            finally:
                server.shutdown()
                args.socket.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
