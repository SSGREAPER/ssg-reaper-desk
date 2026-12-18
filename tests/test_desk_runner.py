import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from job_controller import Desk
from desk_runner import render_job, export_handoff

@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
class RunnerTests(unittest.TestCase):
    def test_real_render_to_review_then_authorized_handoff(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);db=Desk(root/"desk.sqlite")
            try:
                job=db.create("Test","news","youtube","verified handoff"); jid=job["id"]
                source=root/"fixture.mp4";out=root/"render.mp4"
                subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=c=black:s=160x90:r=30:d=1","-c:v","libx264",str(source)],check=True)
                manifest={"segments":[{"source":str(source),"start":0,"end":.5,"rights":"synthetic","provenance":"test fixture"}]}
                with self.assertRaises(ValueError):render_job(db,jid,manifest,out)
                self.assertFalse(out.exists())
                fact={"id":"f1","claim":"fixture","label":"confirmed","source":"https://example.com/test","source_sentence":"fixture","event_date":"unknown","upload_date":"unknown","locator":"test","context":"fixture","limitations":"not documentary evidence"}
                db.act(jid,"Scout","research",{"facts":[fact]})
                db.act(jid,"Writer","draft",{"draft":{"text":"Fixture test","claims":[{"claim":"fixture","fact_ids":["f1"]}]}})
                result=render_job(db,jid,manifest,out)
                self.assertEqual(result["job"]["state"],"proof")
                self.assertEqual(result["render"]["technical_decode"],"PASS")
                with self.assertRaises(ValueError):export_handoff(db,jid,root/"handoff.json")
                db.act(jid,"Proof","proof",{"verdict":"PASS","reason":"test fixture","checks":dict.fromkeys(["facts","context","brand","rights","technical"],"PASS")})
                db.act(jid,"Owner","authorize",{})
                db.act(jid,"Ship","package",{})
                data=export_handoff(db,jid,root/"handoff.json")
                self.assertEqual(data["package"]["platform"],"youtube")
                self.assertFalse(data["network_sent"])
                self.assertEqual(json.loads((root/"handoff.json").read_text()),data)
                out.write_bytes(b"changed")
                with self.assertRaises(ValueError):export_handoff(db,jid,root/"new.json")
            finally:db.close()
