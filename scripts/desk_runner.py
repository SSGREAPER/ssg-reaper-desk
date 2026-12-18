"""Connect reviewed local render manifests to the persistent SSG REAPER desk.

Never uploads or publishes. Role labels are not authentication.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path

from job_controller import Desk, current_package, fingerprint, verify_media
from media_worker import render_clips


def render_job(desk, job_id, manifest, output, vertical=False):
    job=desk.get(job_id)
    if job["state"]!="production":
        raise ValueError("job must be in production after Scout and Writer handoffs")
    snapshot=fingerprint(job)
    rendered=render_clips(manifest["segments"],output,vertical,manifest.get("music"))
    # If a job changed while FFmpeg ran, keep the output for inspection but do
    # not attach it to a different job revision or overwrite anything.
    job=desk.act(job_id,"Clip","render",{"paths":[rendered["asset"]["path"]],"expected_receipts":[rendered["asset"]]},expected_job_hash=snapshot)
    if job["media"]!=[rendered["asset"]]:
        raise ValueError("render receipt mismatch; Proof must reject changed media")
    return {"job":job,"render":rendered,"network_sent":False}


def export_handoff(desk,job_id,output):
    job=desk.get(job_id)
    if job["state"]!="handoff":
        raise ValueError("requires Proof PASS, Owner authorization and Ship package transition")
    verify_media(job)
    payload=current_package(job)
    if fingerprint(payload)!=job.get("authorized_hash"):
        raise ValueError("package changed after authorization")
    result={"schema":"ssgreaper-offline-handoff-v1","job_id":job_id,"package":payload,
            "authorized_hash":job["authorized_hash"],"network_sent":False,
            "status":"local package only; platform adapter must independently verify gate and authorization"}
    path=Path(output);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("x",encoding="utf-8") as out:json.dump(result,out,indent=2)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--db",required=True)
    sub=p.add_subparsers(dest="command",required=True)
    a=sub.add_parser("render");a.add_argument("job");a.add_argument("manifest");a.add_argument("output");a.add_argument("--vertical",action="store_true")
    a=sub.add_parser("export");a.add_argument("job");a.add_argument("output")
    args=p.parse_args();desk=Desk(args.db)
    try:
        if args.command=="render":
            data=render_job(desk,args.job,json.loads(Path(args.manifest).read_text(encoding="utf-8")),args.output,args.vertical)
        else:data=export_handoff(desk,args.job,args.output)
        print(json.dumps(data,indent=2))
    finally:desk.close()


if __name__=="__main__":main()
