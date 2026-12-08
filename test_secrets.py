# Copyright 2026 Infranet Technologies, PBC
# Author: Ashish Thakwani
# SPDX-License-Identifier: BUSL-1.1
# Change Date: Four years after first public distribution of this version under BUSL-1.1.
# Change License: MPL-2.0 (see LICENSE).

"""Verify the deployable AutoGPT manifests without starting Docker."""

import argparse
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from urllib.parse import urlsplit

from prepare import (
    BROWSER_ORIGINS,
    PUBLIC_URL,
    PUBLISHED,
    REPOSITORY,
    WILDCARD_INGRESS,
    compose,
    manifests,
    public_origin,
)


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
                if entry["key"] == "BEHAVE_AS":
                    self.assertEqual(entry["value"], "local", location)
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


class MountedRoutesTest(unittest.TestCase):
    def test_routes_and_links(self):
        blocks = {}
        for file in (REPOSITORY / ".block", *manifests(REPOSITORY)):
            data = json.loads(file.read_text(encoding="utf-8"))
            folder = file.parent.relative_to(REPOSITORY)
            path = "/" if folder == Path(".") else f"/{folder.as_posix()}"
            self.assertEqual(data["path"], path)
            blocks[path] = data

        for entry in blocks.values():
            target = entry.get("link")
            if target:
                self.assertTrue(target.startswith("autogpt/"))
                self.assertIn(target.removeprefix("autogpt"), blocks)
            self.assertFalse(any("router" in endpoint for endpoint in entry.get("endpoints", [])))

        for path, port, mode in (("/", 3000, "relative"), ("/rest", 8006, "relative"),
                                 ("/ws", 8001, "absolute")):
            self.assertEqual(blocks[path]["type"], "component")
            self.assertEqual(blocks[path]["mode"], mode)
            self.assertEqual(blocks[path]["endpoints"], [{"port": port, "protocol": "tcp"}])
        self.assertNotIn("/api", blocks)
        self.assertNotIn("/events", blocks)

        frontend = {item["key"]: item["value"] for item in blocks["/"]["env"]}
        self.assertEqual(frontend["AGPT_SERVER_URL"], "http://127.0.0.1:8006/api")
        self.assertEqual(frontend["AGPT_WS_SERVER_URL"], "ws://127.0.0.1/ws")
        rest_link = blocks["/rest-api"]
        self.assertEqual(rest_link["type"], "service")
        self.assertEqual(rest_link["link"], "autogpt/rest")
        self.assertEqual(rest_link["endpoints"], blocks["/rest"]["endpoints"])
        self.assertEqual(rest_link["labels"]["com.microstacks.block.link.port"], "8006")
        self.assertNotIn("/schema", blocks)
        for path in ("/rest", "/ws", "/rest/copilot", "/rest/executor"):
            backend = {item["key"]: item["value"] for item in blocks[path]["env"]}
            self.assertEqual(backend["JWT_JWKS_URL"], "http://127.0.0.1:3000/api/auth/jwks")
            auth = blocks[path + "/web"]
            self.assertEqual(auth["link"], "autogpt/")
            self.assertEqual(auth["type"], "service")
            self.assertEqual(auth["labels"]["com.microstacks.block.link.port"], "3000")

        gateway = json.loads((REPOSITORY / ".stack").read_text(encoding="utf-8"))
        command = gateway["args"][1]
        self.assertEqual(command.count("reverse_proxy"), 1)
        self.assertIn("reverse_proxy 127.0.0.1:80", command)
        self.assertIn("keepalive off", command)

        public = (REPOSITORY / "prepare.py").read_text(encoding="utf-8")
        self.assertIn("NEXT_PUBLIC_AGPT_SERVER_URL=/rest/api", public)
        self.assertIn("NEXT_PUBLIC_AGPT_WS_SERVER_URL=/ws", public)


class WebStartupTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is required for the Web startup command")
    def test_web_starts_only_after_rest_readiness(self):
        replies = [
            (404, b"<html>Not Found</html>"),
            (503, b'{"status":"unhealthy"}'),
            (200, b"<html>Not REST</html>"),
            (200, b'{"status":"healthy"}'),
        ]
        requested = []

        class Readiness(BaseHTTPRequestHandler):
            def do_GET(self):
                requested.append(self.path)
                status, body = replies.pop(0) if replies else (500, b"")
                self.send_response(status)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        web = json.loads((REPOSITORY / ".block").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp, HTTPServer(("127.0.0.1", 0), Readiness) as server:
            su_exec = Path(tmp) / "su-exec"
            su_exec.write_text('#!/bin/sh\nprintf "Web started: %s\\n" "$*"\n', encoding="utf-8")
            su_exec.chmod(0o755)
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                result = subprocess.run(
                    web["command"] + web["args"],
                    env=dict(os.environ, PATH=f"{tmp}:{os.environ['PATH']}",
                             AGPT_SERVER_URL=f"http://127.0.0.1:{server.server_port}/api"),
                    check=True, capture_output=True, text=True, timeout=25,
                )
            finally:
                server.shutdown()
                thread.join()

        self.assertEqual(requested, ["/health/ready"] * 4)
        self.assertIn("Web started: nextjs:nodejs node server.js", result.stdout)


class PublicOriginTest(unittest.TestCase):
    def test_wildcard_mode_is_scoped_to_auth_and_integration_blocks(self):
        flagged = {}
        for file in (REPOSITORY / ".block", *manifests(REPOSITORY)):
            block = json.loads(file.read_text(encoding="utf-8"))
            for env in block.get("env", []):
                if env["key"] == WILDCARD_INGRESS:
                    flagged[block["path"]] = env["value"]
        self.assertEqual(set(flagged), {"/", "/rest"})
        self.assertEqual(flagged["/"], flagged["/rest"])
        self.assertIn('"com.microstacks.vector.address") "0.0.0.0"', flagged["/"])

    def test_github_manifests_use_the_published_images(self):
        expected = dict(image.rsplit(":", 1) for image in PUBLISHED)
        seen = set()
        for file in (REPOSITORY / ".block", *manifests(REPOSITORY)):
            image = json.loads(file.read_text(encoding="utf-8"))["image"]
            if image["name"] in expected:
                self.assertEqual(image["version"], expected[image["name"]], file)
                seen.add(image["name"])
        self.assertEqual(seen, set(expected))

    def test_provider_urls_share_a_deployment_origin(self):
        web = json.loads((REPOSITORY / ".block").read_text(encoding="utf-8"))
        values = {entry["key"]: entry["value"] for entry in web["env"]}
        template = values[PUBLIC_URL]
        self.assertEqual(values["BETTER_AUTH_URL"], "${AUTOGPT_PUBLIC_URL}")
        for label in ("address", "dns", "map"):
            self.assertIn(f"com.microstacks.vector.{label}", template)
        self.assertNotIn("autogpt.microstacks.local", template)
        count = 0
        for file in manifests(REPOSITORY):
            block = json.loads(file.read_text(encoding="utf-8"))
            values = {entry["key"]: entry["value"] for entry in block.get("env", [])}
            if "FRONTEND_BASE_URL" not in values:
                continue
            self.assertEqual(values[PUBLIC_URL], template, block["path"])
            self.assertEqual(values["FRONTEND_BASE_URL"], "${AUTOGPT_PUBLIC_URL}", block["path"])
            self.assertEqual(values["PLATFORM_BASE_URL"], "${AUTOGPT_PUBLIC_URL}/rest", block["path"])
            count += 1
        self.assertGreater(count, 0)

    def test_explicit_origin_changes_public_urls_without_changing_dependencies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "autogpt"
            origin = public_origin("https://agents.example.com:8443/")
            compose(root, PUBLISHED, origin)
            self.assertEqual(origin, "https://agents.example.com:8443")
            for file in (root / ".block", *manifests(root)):
                block = json.loads(file.read_text(encoding="utf-8"))
                env = {entry["key"]: entry["value"] for entry in block.get("env", [])}
                if "BETTER_AUTH_URL" in env or "FRONTEND_BASE_URL" in env:
                    self.assertEqual(env[PUBLIC_URL], origin, block["path"])
                if WILDCARD_INGRESS in env:
                    self.assertEqual(env[WILDCARD_INGRESS], "false", block["path"])
            rest = json.loads((root / "rest/.block").read_text(encoding="utf-8"))
            env = {entry["key"]: entry["value"] for entry in rest["env"]}
            self.assertEqual(env["JWT_JWKS_URL"], "http://127.0.0.1:3000/api/auth/jwks")
            self.assertEqual(env["DATABASE_URL"], "secret://127.0.0.1:7373/prisma-url")

    def test_accepts_ip_origins_and_rejects_non_origins(self):
        for value in ("http://192.0.2.20", "https://[2001:db8::20]:8443"):
            self.assertEqual(public_origin(value), value)
        for value in ("example.com", "ftp://example.com", "https://user@example.com",
                      "https://example.com/path", "https://example.com?x=y",
                      "https://example.com#test", "https://example.com:bad",
                      "https://example.com:0", "https://example.com\n",
                      "https://example.com$HOST", "http://0.0.0.0", "http://[::]"):
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                public_origin(value)

    def test_browser_allowlist_only_reaches_web_and_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "autogpt"
            compose(root, PUBLISHED, "http://agents.example.com", ("http://192.0.2.20",))
            configured = {}
            for file in (root / ".block", *manifests(root)):
                block = json.loads(file.read_text(encoding="utf-8"))
                env = {entry["key"]: entry["value"] for entry in block.get("env", [])}
                if BROWSER_ORIGINS in env:
                    configured[block["path"]] = env[BROWSER_ORIGINS]
            self.assertEqual(configured, {"/": "http://192.0.2.20", "/rest": "http://192.0.2.20"})


class BackendStartupTest(unittest.TestCase):
    def test_backend_wrappers_execute_their_role_after_readiness(self):
        roles = {
            "rest": ["rest"],
            "ws": ["ws"],
            "rest/catalog": ["publish-skills-catalog", "--skip-missing-preloads"],
            "rest/copilot": ["python", "-u", "-m", "backend.copilot.executor"],
            "rest/database": ["db"],
            "rest/executor": ["executor"],
            "rest/linking": ["platform-linking-manager"],
            "rest/notification": ["notification"],
            "rest/scheduler": ["scheduler"],
        }
        stub = """#!/bin/sh
if [ "${1-}" = "-c" ]; then
    : > "$READY"
    exit 0
fi
test -f "$READY" || exit 1
printf '%s\\n' "${0##*/}" "$@"
"""
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp)
            ready = bin_dir / "ready"
            env = dict(os.environ, READY=str(ready), PATH=tmp + os.pathsep + os.defpath)
            for binary in {"python", *(argv[0] for argv in roles.values())}:
                file = bin_dir / binary
                file.write_text(stub, encoding="utf-8")
                file.chmod(0o755)
            for path, argv in roles.items():
                with self.subTest(path=path):
                    ready.unlink(missing_ok=True)
                    data = json.loads((REPOSITORY / path / ".block").read_text(encoding="utf-8"))
                    self.assertEqual(len(data["args"]), 2)
                    self.assertNotIn("$@", data["args"][1])
                    result = subprocess.run(data["command"] + data["args"],
                                            env=env, check=True, capture_output=True,
                                            text=True, timeout=5)
                    self.assertEqual(result.stdout.splitlines(), argv)


if __name__ == "__main__":
    unittest.main()
