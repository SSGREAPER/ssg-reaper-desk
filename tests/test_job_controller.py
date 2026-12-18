import sys
import unittest
import tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from job_controller import Desk

class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=Path(self.tmp.name)/"desk.db"
        self.d=Desk(self.db)
        self.addCleanup(self.d.close)
        self.j=self.d.create("Fixture","news","youtube","Reviewed output")
        self.id=self.j["id"]
        self.fact={"id":"F1","claim":"Fixture","source":"https://example.org/source","source_sentence":"Fixture only","label":"unknown","event_date":"unknown","upload_date":"unknown","locator":"paragraph 1","context":"test data","limitations":"not production evidence"}
        self.asset=Path(self.tmp.name)/"fixture.dat"
        self.asset.write_bytes(b"test only")
    def act(self,a,b,c):
        return self.d.act(self.id,a,b,c)
    def research(self):
        self.act("Scout","research",{"facts":[self.fact]})
    def draft(self):
        self.act("Writer","draft",{"draft":{"text":"Fixture only","claims":[{"claim":"Fixture","fact_ids":["F1"]}]}})
    def render(self):
        self.act("Clip","render",{"paths":[str(self.asset)]})
    def proof(self):
        return self.act("Proof","proof",{"verdict":"PASS","reason":"fixture test","checks":dict.fromkeys(["facts","context","brand","rights","technical"],"PASS")})
    def to_proof(self):
        self.research();self.draft();self.render()
    def test_happy_path_persists_and_no_automatic_publish(self):
        self.to_proof();self.proof()
        self.act("Owner","authorize",{})
        j=self.act("Ship","package",{})
        self.assertEqual(j["state"],"handoff")
        self.assertNotIn("publication",j)
        db2=Desk(self.db)
        try:
            self.assertEqual(db2.get(self.id),j)
            self.assertEqual(len(db2.events(self.id)),7)
        finally: db2.close()
    def test_wrong_actor_cannot_bypass(self):
        with self.assertRaises(ValueError):self.act("Ship","package",{})
        self.assertEqual(self.d.get(self.id)["state"],"research")
    def test_bad_label(self):
        self.fact["label"]="verified"
        with self.assertRaises(ValueError):self.research()
    def test_unmapped_fact(self):
        self.research()
        with self.assertRaises(ValueError):self.act("Writer","draft",{"draft":{"text":"test","claims":[{"claim":"test","fact_ids":["other"]}]}})
    def test_missing_media(self):
        self.research();self.draft();self.asset.unlink()
        with self.assertRaises(ValueError):self.render()
    def test_worker_receipt_mismatch_cannot_enter_proof(self):
        self.research();self.draft()
        wrong={"path":str(self.asset),"sha256":"0"*64,"bytes":len(b"test only")}
        with self.assertRaises(ValueError):
            self.act("Clip","render",{"paths":[str(self.asset)],"expected_receipts":[wrong]})
        self.assertEqual(self.d.get(self.id)["state"],"production")
    def test_stale_worker_revision_blocked(self):
        from job_controller import fingerprint
        old=fingerprint(self.d.get(self.id))
        self.research()
        with self.assertRaisesRegex(ValueError,"job changed"):
            self.d.act(self.id,"Writer","draft",{},expected_job_hash=old)
        self.assertEqual(self.d.get(self.id)["state"],"writing")
    def test_changed_media_blocks_authorization(self):
        self.to_proof();self.proof();self.asset.write_text("changed")
        with self.assertRaises(ValueError):self.act("Owner","authorize",{})
    def test_changed_media_blocks_handoff(self):
        self.to_proof();self.proof();self.act("Owner","authorize",{})
        self.asset.write_text("changed")
        with self.assertRaises(ValueError):self.act("Ship","package",{})
    def test_skipped_check_blocks(self):
        self.to_proof()
        with self.assertRaises(ValueError):self.act("Proof","proof",{"verdict":"PASS","reason":"fixture","checks":{"facts":"SKIPPED"}})
    def test_two_failures_escalate(self):
        self.to_proof()
        self.act("Proof","proof",{"verdict":"FAIL","reason":"fixture"})
        self.draft();self.render()
        j=self.act("Proof","proof",{"verdict":"FAIL","reason":"fixture"})
        self.assertEqual(j["state"],"escalated")
        with self.assertRaises(ValueError):self.draft()
        self.assertEqual(self.act("CEO","reopen",{"reason":"fixture"})["state"],"writing")
    def test_publication_requires_adapter_receipt(self):
        self.to_proof();self.proof();self.act("Owner","authorize",{});self.act("Ship","package",{})
        with self.assertRaises(ValueError): self.act("Ship","record_publication",{"url":"https://youtube.com/watch?v=example","external_id":"fixture"})
        with self.assertRaises(ValueError): self.act("Ship","record_publication",{"url":"https://example.org/fake","external_id":"fixture","verified_by_adapter":True,"verification_reference":"fixture"})
    def test_reject_old_platform(self):
        with self.assertRaises(ValueError):self.d.create("Fixture","news","kick","done")

if __name__=="__main__":unittest.main()
