import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gateway


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.private = self.root / "audit"
        self.private.mkdir(mode=0o700)
        self.audit = self.private / "events.jsonl"

    def call(self, raw):
        return gateway.handle(raw, self.root, self.audit)

    def test_health(self):
        r = self.call(b'{"operation":"health"}')
        self.assertEqual(r["data"], {"mode": "read_only", "network": False})
        self.assertEqual(self.audit.stat().st_mode & 0o777, 0o600)
        record = json.loads(self.audit.read_text())
        self.assertEqual(record["request_id"], r["request_id"])

    def test_invalid(self):
        for raw in (b'null', b'[]', b'{', b'{"operation":"shell"}',
                    b'{"operation":"health","path":"secret"}',
                    b'{"operation":"health","operation":"checkout"}',
                    b' ' * (gateway.MAX_REQUEST + 1)):
            self.assertEqual(self.call(raw)["error"], "invalid_request")
        self.assertNotIn("secret", self.audit.read_text())

    def test_audit_fail_closed(self):
        self.private.chmod(0o755)
        self.assertEqual(self.call(b'{"operation":"hardware"}')["error"], "audit_unavailable")

    def test_symlink(self):
        target = self.root / "target"
        target.write_text("untouched")
        self.audit.symlink_to(target)
        self.assertEqual(self.call(b'{"operation":"health"}')["error"], "audit_unavailable")
        self.assertEqual(target.read_text(), "untouched")

    def test_capacity(self):
        with patch.object(gateway, "MAX_AUDIT", 1):
            self.assertEqual(self.call(b'{"operation":"health"}')["error"], "audit_unavailable")

    def test_checkout(self):
        (self.root / ".git").mkdir()
        result = subprocess.CompletedProcess([], 0, b"a" * 40 + b"\n")
        with patch.object(gateway.subprocess, "run", return_value=result) as run:
            r = self.call(b'{"operation":"checkout"}')
        self.assertEqual(r["data"]["revision"], "a" * 40)
        self.assertIsNone(r["data"]["dirty"])
        self.assertEqual(run.call_args.args[0][-3:], ["rev-parse", "--verify", "HEAD"])
        self.assertNotIn("HOME", run.call_args.kwargs["env"])

    def test_failure_redacted(self):
        (self.root / ".git").mkdir()
        with patch.object(gateway.subprocess, "run", side_effect=subprocess.TimeoutExpired("private", 3)):
            r = self.call(b'{"operation":"checkout"}')
        self.assertEqual(r["error"], "diagnostic_failed")
        self.assertNotIn("private", json.dumps(r))

    def test_hardware(self):
        with patch.object(gateway, "hardware", return_value={"memory_bytes": 123}):
            self.assertEqual(self.call(b'{"operation":"hardware"}')["data"], {"memory_bytes": 123})


if __name__ == "__main__":
    unittest.main()
