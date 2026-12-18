"""Authenticated localhost API for the persistent SSG REAPER production desk.

Role tokens are generated locally and stored as SHA-256 digests outside the repo.
The server refuses non-loopback binds and never contacts platform APIs.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import stat
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from job_controller import Desk, PILLARS, PLATFORMS

SCHEMA = "ssgreaper-local-auth-v1"
ROLES = {"CEO", "Scout", "Writer", "Clip", "Proof", "Owner", "Ship", "Comms", "Coach"}
ACTION_ROLES = {
    "research": "Scout",
    "draft": "Writer",
    "render": "Clip",
    "proof": "Proof",
    "reopen": "CEO",
    "authorize": "Owner",
    "package": "Ship",
    "record_publication": "Ship",
}
MAX_BODY = 1_048_576


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_auth_file(path: str | Path) -> dict[str, str]:
    """Create a private role-token file; return one-time plaintext tokens."""
    target = Path(path).expanduser().resolve()
    repo_root = Path(__file__).resolve().parents[1]
    if target == repo_root or repo_root in target.parents:
        raise ValueError("authentication file must be outside the repository")
    target.parent.mkdir(parents=True, exist_ok=True)
    tokens = {role: secrets.token_urlsafe(36) for role in sorted(ROLES)}
    payload = {"schema": SCHEMA, "tokens": {role: token_digest(value) for role, value in tokens.items()}}
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(target, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2)
            stream.write("\n")
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return tokens


def load_auth_file(path: str | Path) -> dict[str, str]:
    target = Path(path).expanduser().resolve(strict=True)
    repo_root = Path(__file__).resolve().parents[1]
    if target == repo_root or repo_root in target.parents:
        raise ValueError("authentication file must be outside the repository")
    if not target.is_file():
        raise ValueError("authentication file must be a regular file")
    if os.name == "posix" and stat.S_IMODE(target.stat().st_mode) & 0o077:
        raise ValueError("authentication file permissions must be 600 (owner read/write only)")
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or not isinstance(data.get("tokens"), dict):
        raise ValueError("invalid authentication file schema")
    tokens = data["tokens"]
    if set(tokens) != ROLES or any(not isinstance(v, str) or len(v) != 64 for v in tokens.values()):
        raise ValueError("authentication file must contain one SHA-256 token digest per role")
    try:
        for value in tokens.values():
            int(value, 16)
    except ValueError:
        raise ValueError("invalid token digest") from None
    return tokens


def authenticate(header: str | None, token_hashes: dict[str, str]) -> str:
    if not isinstance(header, str) or not header.startswith("Bearer "):
        raise PermissionError("Bearer token required")
    token = header[7:]
    if not token or len(token) > 512:
        raise PermissionError("invalid bearer token")
    digest = token_digest(token)
    matches = [role for role, expected in token_hashes.items() if hmac.compare_digest(digest, expected)]
    if len(matches) != 1:
        raise PermissionError("invalid bearer token")
    return matches[0]


def dispatch(db_path: str, role: str, method: str, path: str, body: dict | None = None):
    """Execute one authenticated API operation. Returns (status, JSON data)."""
    if role not in ROLES:
        return 403, {"error": "unknown role"}
    body = body if body is not None else {}
    if not isinstance(body, dict):
        return 400, {"error": "JSON object required"}
    route = urlsplit(path).path.rstrip("/") or "/"
    desk = Desk(db_path)
    try:
        if method == "GET" and route == "/v1/jobs":
            if role not in {"CEO", "Owner", "Ship", "Coach"}:
                return 403, {"error": "role cannot list all jobs"}
            return 200, {"jobs": desk.list()}
        if method == "POST" and route == "/v1/jobs":
            if role != "CEO":
                return 403, {"error": "CEO role required to create jobs"}
            required = {"title", "pillar", "platform", "done_when"}
            if not required.issubset(body) or set(body) - required:
                return 400, {"error": "provide exactly title, pillar, platform and done_when"}
            job = desk.create(body["title"], body["pillar"], body["platform"], body["done_when"])
            return 201, {"job": job}
        parts = route.split("/")
        if len(parts) == 4 and parts[:2] == ["", "v1"] and parts[2] == "jobs":
            job_id = unquote(parts[3])
            if method == "GET":
                if role not in {"CEO", "Owner", "Scout", "Writer", "Clip", "Proof", "Ship", "Coach"}:
                    return 403, {"error": "role cannot view jobs"}
                return 200, {"job": desk.get(job_id)}
        if len(parts) == 5 and parts[:2] == ["", "v1"] and parts[2] == "jobs" and parts[4] == "events":
            if method != "GET":
                return 405, {"error": "method not allowed"}
            if role not in {"CEO", "Owner", "Proof", "Coach"}:
                return 403, {"error": "role cannot view audit events"}
            return 200, {"events": desk.events(unquote(parts[3]))}
        if len(parts) == 6 and parts[:2] == ["", "v1"] and parts[2] == "jobs" and parts[4] == "actions":
            if method != "POST":
                return 405, {"error": "method not allowed"}
            action = parts[5]
            if ACTION_ROLES.get(action) != role:
                return 403, {"error": "authenticated role is not authorized for this action"}
            expected = body.pop("expected_job_hash", None)
            job = desk.act(unquote(parts[3]), role, action, body, expected_job_hash=expected)
            return 200, {"job": job}
        return 404, {"error": "route not found"}
    except PermissionError as exc:
        return 403, {"error": str(exc)}
    except (ValueError, KeyError, OSError, TypeError, json.JSONDecodeError) as exc:
        return 400, {"error": str(exc)}
    finally:
        desk.close()


class DeskHandler(BaseHTTPRequestHandler):
    server_version = "SSGREAPERDesk/1"
    sys_version = ""

    def _reply(self, status: int, payload: dict):
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def _handle(self):
        if self.path == "/health" and self.command == "GET":
            self._reply(200, {"status": "ok", "network_send": False})
            return
        try:
            role = authenticate(self.headers.get("Authorization"), self.server.token_hashes)
        except PermissionError as exc:
            self._reply(401, {"error": str(exc)})
            return
        body = {}
        if self.command in {"POST", "PUT", "PATCH"}:
            if self.headers.get_content_type() != "application/json":
                self._reply(415, {"error": "application/json required"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._reply(400, {"error": "invalid content length"})
                return
            if length <= 0 or length > MAX_BODY:
                self._reply(413, {"error": "request body must be between 1 byte and 1 MiB"})
                return
            try:
                body = json.loads(self.rfile.read(length))
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._reply(400, {"error": "invalid JSON"})
                return
            if not isinstance(body, dict):
                self._reply(400, {"error": "JSON object required"})
                return
        status, payload = dispatch(self.server.db_path, role, self.command, self.path, body)
        self._reply(status, payload)

    do_GET = _handle
    do_POST = _handle
    do_PUT = _handle
    do_PATCH = _handle
    do_DELETE = _handle

    def log_message(self, fmt, *args):
        # Avoid recording bearer headers or user content in console logs.
        return


def serve(db_path: str, token_file: str, bind: str = "127.0.0.1", port: int = 8765):
    address = ipaddress.ip_address(bind)
    if not address.is_loopback:
        raise ValueError("the desk API only binds to a loopback address")
    if not 1 <= port <= 65535:
        raise ValueError("port must be between 1 and 65535")
    token_hashes = load_auth_file(token_file)
    server = ThreadingHTTPServer((str(address), port), DeskHandler)
    server.db_path = str(Path(db_path).expanduser().resolve())
    server.token_hashes = token_hashes
    try:
        print(f"SSG REAPER local API listening at http://{bind}:{port} (loopback only; no platform publishing)")
        server.serve_forever()
    finally:
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init-auth", help="generate role tokens in a private file")
    init.add_argument("--tokens", required=True)
    run = sub.add_parser("serve", help="start the authenticated localhost API")
    run.add_argument("--db", required=True)
    run.add_argument("--tokens", required=True)
    run.add_argument("--bind", default="127.0.0.1")
    run.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.command == "init-auth":
        tokens = create_auth_file(args.tokens)
        print("Store these role tokens securely. They are displayed once and cannot be recovered from the token file.")
        print(json.dumps(tokens, indent=2))
    else:
        serve(args.db, args.tokens, args.bind, args.port)


if __name__ == "__main__":
    main()
