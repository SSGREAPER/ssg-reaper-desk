"""Local, persistent creator-desk workflow. Never sends posts or calls models.

Role labels are workflow assertions, not authentication. Integrations must
authenticate callers and verify external platform responses independently.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

PLATFORMS = {"youtube", "tiktok", "x", "instagram"}
PILLARS = {"men's mental health", "veteran mental health", "news", "gaming", "streamers", "drama"}
LABELS = {"confirmed", "disputed", "alleged", "developing", "inferred", "unknown"}
MAX_FAILURES = 2

def require(condition, message):
    if not condition:
        raise ValueError(message)

def nonempty(value):
    return isinstance(value, str) and bool(value.strip())

def web_url(value):
    if not nonempty(value):
        return False
    parsed = urlsplit(value)
    return parsed.scheme == "https" and bool(parsed.hostname) and not parsed.username

def media_receipt(path):
    p = Path(path).resolve()
    require(p.is_file() and p.stat().st_size > 0, "media must be an existing nonempty file")
    with p.open("rb") as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(1024*1024), b""):
            h.update(block)
    return {"path": str(p), "sha256": h.hexdigest(), "bytes": p.stat().st_size}

def validate_facts(facts):
    require(isinstance(facts, list) and facts, "facts must contain at least one receipt")
    ids = set()
    for fact in facts:
        require(isinstance(fact, dict), "receipt must be an object")
        for name in ("id", "claim", "source", "source_sentence", "event_date", "upload_date", "locator", "context", "limitations"):
            require(nonempty(fact.get(name)), f"missing receipt field {name}")
        require(fact.get("label") in LABELS, "invalid evidence label")
        require(web_url(fact["source"]), "source must be HTTPS URL")
        require(fact["id"] not in ids, "duplicate receipt ID")
        ids.add(fact["id"])
    return ids

def validate_draft(draft, facts):
    require(isinstance(draft, dict) and nonempty(draft.get("text")), "draft requires text")
    ids = validate_facts(facts)
    mappings = draft.get("claims")
    require(isinstance(mappings, list) and mappings, "draft requires claim mapping")
    for item in mappings:
        require(isinstance(item, dict) and nonempty(item.get("claim")), "invalid claim mapping")
        refs = item.get("fact_ids")
        require(isinstance(refs, list) and refs and all(isinstance(x, str) and x in ids for x in refs), "unmapped receipt")
    # Proof must independently inspect completeness and meaning; code cannot establish truth.

def fingerprint(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

def current_package(job):
    return {k: job.get(k) for k in ("platform", "pillar", "facts", "draft", "media")}

def verify_media(job):
    for m in job.get("media", []):
        require(media_receipt(m["path"]) == m, "media changed after packaging")

def transition(job, actor, action, data):
    state = job["state"]
    if action == "research":
        require(actor == "Scout" and state == "research", "research requires Scout and research state")
        validate_facts(data["facts"])
        job["facts"] = data["facts"]
        job["state"] = "writing"
    elif action == "draft":
        require(actor == "Writer" and state == "writing", "draft requires Writer and writing state")
        validate_draft(data["draft"], job["facts"])
        job["draft"] = data["draft"]
        job.pop("media", None)
        job["state"] = "production" if job["requires_media"] else "proof"
    elif action == "render":
        require(actor == "Clip" and state == "production", "render requires Clip and production state")
        paths = data.get("paths")
        require(isinstance(paths, list) and paths, "at least one actual media asset is required")
        media = [media_receipt(p) for p in paths]
        if "expected_receipts" in data:
            require(data["expected_receipts"] == media, "render receipt mismatch")
        job["media"] = media
        job["state"] = "proof"
    elif action == "proof":
        require(actor == "Proof" and state == "proof", "proof requires independent Proof agent")
        require(data.get("verdict") in {"PASS", "FAIL"}, "verdict must be PASS or FAIL")
        require(nonempty(data.get("reason")), "proof requires reason")
        if data["verdict"] == "PASS":
            checks = data.get("checks")
            required = {"facts", "context", "brand", "rights", "technical"}
            require(isinstance(checks, dict) and all(checks.get(k) == "PASS" for k in required), "all proof checks must PASS")
            verify_media(job)
            job["approved_hash"] = fingerprint(current_package(job))
            job["state"] = "approved"
        else:
            job["failures"] += 1
            job["state"] = "escalated" if job["failures"] >= MAX_FAILURES else "writing"
            job.pop("approved_hash", None)
    elif action == "reopen":
        require(actor == "CEO" and state == "escalated", "only CEO may reopen escalated work")
        require(nonempty(data.get("reason")), "CEO must explain reopening")
        job["state"] = "writing"
        job["failures"] = 0
    elif action == "authorize":
        require(actor == "Owner" and state == "approved", "owner authorization required")
        verify_media(job)
        require(job["approved_hash"] == fingerprint(current_package(job)), "package changed after proof")
        job["authorized_hash"] = job["approved_hash"]
        job["state"] = "ready"
    elif action == "package":
        require(actor == "Ship" and state == "ready", "Ship requires authorized package")
        verify_media(job)
        require(job["authorized_hash"] == fingerprint(current_package(job)), "package changed after authorization")
        # This does not authorize a network request. The platform adapter must
        # run platform controls including post_gate at actual send time.
        job["state"] = "handoff"
    elif action == "record_publication":
        require(actor == "Ship" and state == "handoff", "publication requires Ship handoff")
        require(web_url(data.get("url")) and nonempty(data.get("external_id")), "external publication receipt is required")
        domains = {"youtube": {"youtube.com", "www.youtube.com", "youtu.be"}, "tiktok": {"tiktok.com", "www.tiktok.com"}, "x": {"x.com", "www.x.com"}, "instagram": {"instagram.com", "www.instagram.com"}}
        require(urlsplit(data["url"]).hostname in domains[job["platform"]], "URL platform mismatch")
        require(data.get("verified_by_adapter") is True, "adapter must attest verified publication")
        require(nonempty(data.get("verification_reference")), "adapter verification reference needed")
        job["publication"] = data
        job["state"] = "reported_published"
    else:
        raise ValueError("unknown action")
    return job

class Desk:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, job_id TEXT NOT NULL, ts TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, data TEXT NOT NULL)")
        self.db.commit()
    def close(self):
        self.db.close()
    def _event(self, id, actor, action, data):
        self.db.execute("INSERT INTO events(job_id,ts,actor,action,data) VALUES (?,?,?,?,?)", (id,datetime.now(timezone.utc).isoformat(),actor,action,json.dumps(data)))
    def create(self, title, pillar, platform, done_when, requires_media=True):
        require(nonempty(title) and nonempty(done_when), "title and done-when required")
        require(pillar in PILLARS and platform in PLATFORMS, "unknown pillar or platform")
        require(type(requires_media) is bool, "requires_media must be boolean")
        require(platform not in {"x","youtube","tiktok","instagram"} or requires_media, "current original publishing workflow requires media")
        id = uuid4().hex
        job = {"id":id,"title":title,"pillar":pillar,"platform":platform,"done_when":done_when,"requires_media":requires_media,"failures":0,"state":"research"}
        with self.db:
            self.db.execute("INSERT INTO jobs VALUES (?,?)",(id,json.dumps(job)))
            self._event(id,"CEO","create",job)
        return job
    def get(self,id):
        row = self.db.execute("SELECT payload FROM jobs WHERE id=?",(id,)).fetchone()
        require(row is not None, "unknown job")
        return json.loads(row[0])
    def list(self):
        return [json.loads(row[0]) for row in self.db.execute("SELECT payload FROM jobs ORDER BY rowid")]
    def events(self,id):
        self.get(id)
        return [{"ts":ts,"actor":actor,"action":action,"data":json.loads(data)} for ts,actor,action,data in self.db.execute("SELECT ts,actor,action,data FROM events WHERE job_id=? ORDER BY seq",(id,))]
    def act(self,id,actor,action,data,expected_job_hash=None):
        require(isinstance(data,dict), "event data must be an object")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            current = self.get(id)
            if expected_job_hash is not None:
                require(fingerprint(current) == expected_job_hash, "job changed while worker was running")
            job = transition(current,actor,action,data)
            self.db.execute("UPDATE jobs SET payload=? WHERE id=?",(json.dumps(job),id))
            self._event(id,actor,action,data)
        return job

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db",required=True)
    sub=parser.add_subparsers(dest="command",required=True)
    c=sub.add_parser("create")
    c.add_argument("--title",required=True)
    c.add_argument("--pillar",choices=sorted(PILLARS),required=True)
    c.add_argument("--platform",choices=sorted(PLATFORMS),required=True)
    c.add_argument("--done-when",required=True)
    a=sub.add_parser("act")
    a.add_argument("id"); a.add_argument("actor"); a.add_argument("action"); a.add_argument("--json",required=True)
    for cmd in ("get","events"):
        sub.add_parser(cmd).add_argument("id")
    sub.add_parser("list")
    args=parser.parse_args()
    desk=Desk(args.db)
    try:
        if args.command=="create":
            result=desk.create(args.title,args.pillar,args.platform,args.done_when)
        elif args.command=="act":
            result=desk.act(args.id,args.actor,args.action,json.loads(Path(args.json).read_text(encoding="utf-8")))
        elif args.command=="list":
            result=desk.list()
        else:
            result=getattr(desk,args.command)(args.id)
        print(json.dumps(result,indent=2))
    except (ValueError,KeyError,OSError,TypeError) as exc:
        parser.exit(1,f"BLOCK: {exc}\n")
    finally:
        desk.close()

if __name__ == "__main__":
    main()
