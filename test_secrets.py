# Copyright 2026 Infranet Technologies, PBC
# Author: Ashish Thakwani
# SPDX-License-Identifier: BUSL-1.1
# Change Date: Four years after first public distribution of this version under BUSL-1.1.
# Change License: MPL-2.0 (see LICENSE).

"""Verify the deployable AutoGPT manifests without starting Docker."""

import base64
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlsplit

from prepare import REPOSITORY, manifests


class StartupSecretsTest(unittest.TestCase):
    def test_generator_and_dependencies(self):
        blocks = {}
        for file in (REPOSITORY / ".block", *manifests(REPOSITORY)):
            data = json.loads(file.read_text(encoding="utf-8"))
            blocks[data["path"]] = data
        provider = blocks["/secrets"]
        self.assertEqual(provider["endpoints"], [{"port": 7373, "protocol": "tcp"}])
        self.assertFalse(provider.get("link"))
        self.assertFalse(any(endpoint.get("router") for endpoint in provider["endpoints"]))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "secrets.json"
            command = [sys.executable, *provider["args"]]
            env = dict(os.environ, MICROSTACKS_SECRET_FILE=str(path))
            result = subprocess.run(command, env=env, check=True, capture_output=True)
            self.assertEqual(result.stdout + result.stderr, b"")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            values = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(base64.urlsafe_b64decode(values["encryption-key"])), 32)
        for key in ("postgres-url", "prisma-url"):
            self.assertEqual(urlsplit(values[key]).password, values["postgres-password"])

        consumers = set()
        required = {"DATABASE_URL", "DIRECT_URL", "POSTGRES_PASSWORD", "REDIS_PASSWORD",
                    "RABBITMQ_DEFAULT_PASS", "GRAPHITI_FALKORDB_PASSWORD", "ENCRYPTION_KEY",
                    "UNSUBSCRIBE_SECRET_KEY", "BAN_RECORD_HASH_KEY", "BETTER_AUTH_SECRET"}
        for location, data in blocks.items():
            for entry in data.get("env", []):
                if entry["key"] not in required:
                    continue
                url = urlsplit(entry["value"])
                self.assertEqual((url.scheme, url.hostname, url.port), ("secret", "127.0.0.1", 7373))
                self.assertIn(url.path.lstrip("/"), values)
                if location != "/":
                    self.assertEqual(blocks[location + "/secrets"]["link"], "autogpt/secrets")
                consumers.add(location)
            if location != "/secrets":
                self.assertTrue(all(volume["source"] != "autogpt-secrets"
                                    for volume in data.get("volumes", [])))
        self.assertEqual(len(consumers), 15)
        web = blocks["/"]
        image = web["image"]
        self.assertEqual(web["hash"], hashlib.md5(
            f"/{image['name']}:{image['version']}".encode()).hexdigest())


if __name__ == "__main__":
    unittest.main()
