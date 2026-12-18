import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from desk_api import (
    ACTION_ROLES, authenticate, create_auth_file, dispatch, load_auth_file, serve,
    token_digest,
)


class DeskApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "desk.sqlite"
        self.tokens_path = self.root / "private" / "role-tokens.json"
        self.tokens = create_auth_file(self.tokens_path)
        self.hashes = load_auth_file(self.tokens_path)

    def test_auth_file_contains_only_hashes_and_owner_only_permissions(self):
        stored = json.loads(self.tokens_path.read_text(encoding="utf-8"))
        self.assertEqual(set(stored["tokens"]), set(ACTION_ROLES.values()) | {"CEO", "Comms", "Coach"})
        self.assertNotIn(next(iter(self.tokens.values())), self.tokens_path.read_text(encoding="utf-8"))
        self.assertEqual(stored["tokens"]["CEO"], token_digest(self.tokens["CEO"]))
        if os.name == "posix":
            self.assertEqual(self.tokens_path.stat().st_mode & 0o777, 0o600)

    def test_authentication_requires_valid_unique_bearer(self):
        self.assertEqual(authenticate("Bearer " + self.tokens["CEO"], self.hashes), "CEO")
        for header in (None, "", "Basic abc", "Bearer invalid"):
            with self.assertRaises(PermissionError):
                authenticate(header, self.hashes)

    def test_role_boundaries_and_job_creation(self):
        body = {"title": "Fixture", "pillar": "news", "platform": "youtube", "done_when": "Reviewed output"}
        status, _ = dispatch(str(self.db), "Scout", "POST", "/v1/jobs", body)
        self.assertEqual(status, 403)
        status, result = dispatch(str(self.db), "CEO", "POST", "/v1/jobs", body)
        self.assertEqual(status, 201)
        job_id = result["job"]["id"]
        status, _ = dispatch(str(self.db), "Comms", "GET", f"/v1/jobs/{job_id}")
        self.assertEqual(status, 403)
        status, _ = dispatch(str(self.db), "Scout", "GET", f"/v1/jobs/{job_id}/events")
        self.assertEqual(status, 403)
        status, result = dispatch(str(self.db), "CEO", "GET", f"/v1/jobs/{job_id}")
        self.assertEqual(status, 200)
        self.assertEqual(result["job"]["state"], "research")

    def test_api_uses_authenticated_role_not_client_actor(self):
        body = {"title": "Fixture", "pillar": "news", "platform": "youtube", "done_when": "Reviewed output"}
        _, result = dispatch(str(self.db), "CEO", "POST", "/v1/jobs", body)
        job_id = result["job"]["id"]
        wrong_role = {"facts": [], "actor": "Scout"}
        status, _ = dispatch(str(self.db), "Writer", "POST", f"/v1/jobs/{job_id}/actions/research", wrong_role)
        self.assertEqual(status, 403)
        status, _ = dispatch(str(self.db), "Scout", "POST", f"/v1/jobs/{job_id}/actions/research", {"facts": []})
        self.assertEqual(status, 400)
        status, _ = dispatch(str(self.db), "Owner", "POST", f"/v1/jobs/{job_id}/actions/authorize", {})
        self.assertEqual(status, 400)  # Valid role; workflow state blocks premature approval.

    def test_api_rejects_non_loopback_bind(self):
        with self.assertRaisesRegex(ValueError, "loopback"):
            serve(str(self.db), str(self.tokens_path), "0.0.0.0", 8765)

    def test_auth_file_refuses_overwrite(self):
        with self.assertRaises(FileExistsError):
            create_auth_file(self.tokens_path)


if __name__ == "__main__":
    unittest.main()
