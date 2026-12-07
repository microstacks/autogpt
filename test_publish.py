# Copyright 2026 Infranet Technologies, PBC
# Author: Ashish Thakwani
# SPDX-License-Identifier: BUSL-1.1
# Change Date: Four years after first public distribution of this version under BUSL-1.1.
# Change License: MPL-2.0 (see LICENSE).

"""Test image index publication without building images."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from prepare import (
    PLATFORMS,
    PUBLISHED,
    REPOSITORY,
    image_platforms,
    manifests,
    publish_image,
    publish_platforms,
)


class PublishImageTest(unittest.TestCase):
    image = "microstacks/autogpt-web:example"
    repository = "microstacks/autogpt-web"

    def test_manifests_use_the_published_image_versions(self):
        images = dict(image.rsplit(":", 1) for image in PUBLISHED)
        found = set()
        for path in (REPOSITORY / ".block", *manifests(REPOSITORY)):
            image = json.loads(path.read_text())["image"]
            if image["name"] in images:
                found.add(image["name"])
                with self.subTest(path=path):
                    self.assertEqual(image["version"], images[image["name"]])
        self.assertEqual(found, images.keys())

    def test_only_supported_linux_platforms(self):
        self.assertEqual(publish_platforms("linux/amd64,linux/arm64"), PLATFORMS)
        for invalid in ("", "darwin/arm64", "linux/arm/v7", "linux/amd64,linux/amd64"):
            with self.subTest(invalid=invalid), self.assertRaises(argparse.ArgumentTypeError):
                publish_platforms(invalid)

    @patch("prepare.subprocess.run")
    def test_index_excludes_attestations(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, json.dumps({
            "digest": "sha256:index",
            "manifests": [
                {"digest": "sha256:x86", "platform": {"os": "linux", "architecture": "amd64"}},
                {"digest": "sha256:arm", "platform": {"os": "linux", "architecture": "arm64", "variant": "v8"}},
                {"digest": "sha256:provenance", "platform": {"os": "unknown", "architecture": "unknown"}},
            ],
        }))
        self.assertEqual(image_platforms(self.image), ("sha256:index", {
            "linux/amd64": "sha256:x86", "linux/arm64": "sha256:arm",
        }))

    @patch("prepare.subprocess.run")
    def test_only_missing_tag_allows_initial_publish(self, run):
        run.return_value = subprocess.CompletedProcess([], 1, "", f"ERROR: docker.io/{self.image}: not found")
        self.assertEqual(image_platforms(self.image, allow_missing=True), (None, {}))
        run.return_value = subprocess.CompletedProcess([], 1, "", "ERROR: insufficient_scope")
        with self.assertRaisesRegex(RuntimeError, "insufficient_scope"):
            image_platforms(self.image, allow_missing=True)

    @patch("prepare.subprocess.run")
    @patch("prepare.image_platforms")
    def test_appends_missing_platform_only(self, inspect, run):
        existing = ("sha256:old-index", {"linux/amd64": "sha256:x86"})
        arm = {"linux/arm64": "sha256:arm"}
        inspect.side_effect = [
            existing, ("sha256:arm-build", arm), existing,
            ("sha256:new-index", {**existing[1], **arm}),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"

            def build(command, **_):
                if command[2] == "build":
                    metadata = Path(command[command.index("--metadata-file") + 1])
                    metadata.write_text('{"containerimage.digest": "sha256:arm-build"}')

            run.side_effect = build
            publish_image(source, self.image, source / "Dockerfile", "prod", PLATFORMS)
        build_command, create_command = [call.args[0] for call in run.call_args_list]
        self.assertEqual(build_command[build_command.index("--platform") + 1], "linux/arm64")
        self.assertEqual(create_command, ["docker", "buildx", "imagetools", "create", "--tag",
                                          self.image, f"{self.repository}@sha256:old-index",
                                          f"{self.repository}@sha256:arm-build"])

    @patch("prepare.subprocess.run")
    @patch("prepare.image_platforms")
    def test_complete_index_is_not_republished(self, inspect, run):
        inspect.return_value = ("sha256:index", dict.fromkeys(PLATFORMS, "sha256:image"))
        publish_image(Path("source"), self.image, Path("Dockerfile"), "prod", PLATFORMS)
        run.assert_not_called()
