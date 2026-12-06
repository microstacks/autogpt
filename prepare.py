# Copyright 2026 Infranet Technologies, PBC
# Author: Ashish Thakwani
# SPDX-License-Identifier: BUSL-1.1
# Change Date: Four years after first public distribution of this version under BUSL-1.1.
# Change License: MPL-2.0 (see LICENSE).

"""Build the AutoGPT Platform images and write a single-node Block Stack."""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import urllib.request


VERSION = "0.12.2"
REVISION = "835eab3dfedacd392c73bd48cbdee6ef4187d926"
TAG = f"sha-{REVISION}"
ORIGIN = "https://github.com/Significant-Gravitas/AutoGPT"
RAW = f"https://raw.githubusercontent.com/Significant-Gravitas/AutoGPT/{REVISION}"
ARCHIVE = f"https://codeload.github.com/Significant-Gravitas/AutoGPT/tar.gz/{REVISION}"
SCHEMA = "autogpt_platform/db/init/00-init.sql"
OUTPUT = Path.home() / ".local/share/microstacks/examples/autogpt"
PUBLISHED = (f"microstacks/autogpt-web:{TAG}", f"microstacks/autogpt-backend:{TAG}")
LOCAL = tuple(f"localhost/{image}" for image in PUBLISHED)
TEMPLATES = Path(__file__).resolve().parent / "stack"
VARIABLE = re.compile(r"@([A-Z][A-Z0-9_]*)@")


def substitute(value, variables):
    if isinstance(value, str):
        return VARIABLE.sub(lambda match: variables[match[1]], value)
    if isinstance(value, list):
        return [substitute(entry, variables) for entry in value]
    if isinstance(value, dict):
        return {key: substitute(entry, variables) for key, entry in value.items()}
    return value


def compose(root, schema, images=LOCAL):
    web, backend = (image.rsplit(":", 1)[0] for image in images)
    variables = {
        "WEB_IMAGE": web,
        "BACKEND_IMAGE": backend,
        "IMAGE_TAG": TAG,
        "ROOT_HASH": hashlib.md5(f"/{images[0]}".encode()).hexdigest(),
        "AUTOGPT_SCHEMA": schema,
        "ENCRYPTION_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
    }
    for name in ("POSTGRES_PASSWORD", "RABBITMQ_PASSWORD", "REDIS_PASSWORD", "FALKORDB_PASSWORD"):
        variables[name] = secrets.token_hex(24)
    for name in ("UNSUBSCRIBE_SECRET_KEY", "BAN_RECORD_HASH_KEY", "BETTER_AUTH_SECRET"):
        variables[name] = secrets.token_hex(32)

    models = [{"key": key, "value": os.environ[key]} for key in ("OPEN_ROUTER_API_KEY", "OPENAI_API_KEY")
              if os.environ.get(key)]
    for source in sorted(TEMPLATES.rglob("*.in")):
        target = root / source.relative_to(TEMPLATES).with_suffix("")
        manifest = substitute(json.loads(source.read_text(encoding="utf-8")), variables)
        if manifest["image"]["name"] == backend and not manifest.get("link") and models:
            manifest.setdefault("env", []).extend(models)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def dockerfiles(source):
    backend = source / "autogpt_platform/backend/Dockerfile"
    frontend = source / "autogpt_platform/frontend/Dockerfile"
    content = frontend.read_text()
    marker = 'ENV NODE_ENV="production"'
    if content.count(marker) != 1:
        raise RuntimeError("unexpected upstream frontend Dockerfile")
    content = content.replace(marker, marker + """
ENV NEXT_PUBLIC_AGPT_SERVER_URL=/_agpt/api \\
    NEXT_PUBLIC_AGPT_WS_SERVER_URL=/_agpt/ws \\
    NEXT_PUBLIC_FRONTEND_BASE_URL="" \\
    NEXT_PUBLIC_APP_ENV=local \\
    NEXT_PUBLIC_BEHAVE_AS=LOCAL \\
    NEXT_PUBLIC_TURNSTILE=disabled \\
    BETTER_AUTH_SECRET=build-only-placeholder-not-used-at-runtime \\
    DATABASE_URL=postgresql://postgres@127.0.0.1:5432/postgres
""")
    # The runtime starts the task as root; Next.js still runs as its image user.
    frontend.write_text(content + "\nUSER root\nRUN apk add --no-cache su-exec\n")
    for file, name in (("LICENSE", "repository-LICENSE"), ("autogpt_platform/LICENSE.md", "platform-LICENSE.md")):
        if not (source / file).is_file():
            raise RuntimeError(f"missing upstream license: {file}")
        ignore = source / ".dockerignore"
        with ignore.open("a") as stream:
            stream.write(f"\n!{file}\n")
        for dockerfile in (backend, frontend):
            with dockerfile.open("a") as stream:
                stream.write(f"\nCOPY {file} /usr/share/licenses/autogpt/{name}\n")
    return ((frontend, "prod"), (backend, "server"))


def registry(image):
    return ["docker", "buildx", "imagetools", "inspect", image]


def publish(source, platform):
    for image, (dockerfile, target) in zip(PUBLISHED, dockerfiles(source)):
        if subprocess.run(registry(image), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
            print(f"Already published; leaving unchanged: {image}", flush=True)
            continue
        metadata = source.parent / "build-metadata.json"
        subprocess.run(["docker", "buildx", "build", "--platform", platform, "--push",
                        "--metadata-file", str(metadata), *options(image, target, dockerfile), str(source)],
                       check=True)
        digest = json.loads(metadata.read_text())["containerimage.digest"]
        subprocess.run(registry(f"{image.split(':', 1)[0]}@{digest}"), check=True)
        print(f"Published {image} ({digest})", flush=True)


def options(image, target, dockerfile):
    return ["--target", target, "--tag", image, "--file", str(dockerfile),
            "--label", f"org.opencontainers.image.revision={REVISION}",
            "--label", f"org.opencontainers.image.source={ORIGIN}",
            "--label", f"org.opencontainers.image.version={VERSION}",
            "--label", "org.opencontainers.image.licenses=PolyForm-Shield-1.0.0"]


def build(source):
    status = subprocess.check_output(["stack", "info"], text=True)
    endpoint = next(line.split(": ", 1)[1] for line in status.splitlines()
                    if line.startswith("API endpoint: "))
    docker = ["docker", "--host", endpoint]
    for image, (dockerfile, target) in zip(LOCAL, dockerfiles(source)):
        if subprocess.run([*docker, "image", "inspect", image], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode:
            subprocess.run([*docker, "build", *options(image, target, dockerfile), str(source)], check=True)


def checkout(work, local=None):
    source = work / "source"
    if local:
        shutil.copytree(local, source, ignore=shutil.ignore_patterns(
            ".git", "node_modules", ".next", ".env", ".env.local", ".env.production", "source.tar.gz"))
    else:
        archive = work / "source.tar.gz"
        with urllib.request.urlopen(ARCHIVE, timeout=60) as response, archive.open("wb") as stream:
            shutil.copyfileobj(response, stream)
        source.mkdir()
        subprocess.run(["tar", "-xzf", str(archive), "--strip-components=1", "-C", str(source)], check=True)
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="destination directory named autogpt")
    parser.add_argument("--source", type=Path, help="existing clean upstream checkout for local preparation")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--publish", action="store_true", help="build and push both commit-tagged images")
    mode.add_argument("--published", action="store_true", help="prepare manifests from the published images")
    mode.add_argument("--manifests-only", action="store_true", help="render without building images")
    parser.add_argument("--platform", help="required for --publish, e.g. linux/amd64 or linux/amd64,linux/arm64")
    arguments = parser.parse_args()
    if arguments.publish:
        if not arguments.platform or arguments.output or arguments.source:
            parser.error("--publish requires --platform and always builds the pinned upstream commit")
        with tempfile.TemporaryDirectory(prefix="autogpt-publish-") as work:
            publish(checkout(Path(work)), arguments.platform)
        return
    if arguments.platform or (arguments.published and arguments.source):
        parser.error("--platform is for --publish; --source is for local preparation")
    if arguments.manifests_only and arguments.output is None:
        parser.error("--manifests-only requires a separate --output directory")
    output = (arguments.output or OUTPUT).expanduser().resolve()
    if output.name != "autogpt":
        parser.error("--output must end in /autogpt so internal links resolve")
    images = PUBLISHED if arguments.published else LOCAL
    if output.exists():
        if not ((output / ".stack").is_file() and (output / ".block").is_file()):
            parser.error(f"{output} already exists and is not a prepared Block Stack")
        manifest = json.loads((output / ".block").read_text())
        if f"{manifest['image']['name']}:{manifest['image']['version']}" != images[0]:
            parser.error(f"{output} uses a different image; use --output in a new directory")
        print(f"Existing Block Stack: {output}")
        return
    os.umask(0o077)
    output.parent.mkdir(parents=True, exist_ok=True)
    if arguments.published:
        for image in images:
            subprocess.run(registry(image), check=True, stdout=subprocess.DEVNULL)
        with urllib.request.urlopen(f"{RAW}/{SCHEMA}", timeout=30) as response:
            schema = response.read().decode()
    else:
        with tempfile.TemporaryDirectory(prefix="autogpt-") as work:
            source = checkout(Path(work), arguments.source)
            if not arguments.manifests_only:
                build(source)
            schema = (source / SCHEMA).read_text()
    with tempfile.TemporaryDirectory(prefix=".prepare-", dir=output.parent) as staging:
        root = Path(staging) / output.name
        compose(root, schema, images)
        root.rename(output)
    print(f"Block Stack prepared: {output}")


if __name__ == "__main__":
    main()
