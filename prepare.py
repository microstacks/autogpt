# Copyright 2026 Infranet Technologies, PBC
# Author: Ashish Thakwani
# SPDX-License-Identifier: BUSL-1.1
# Change Date: Four years after first public distribution of this version under BUSL-1.1.
# Change License: MPL-2.0 (see LICENSE).

"""Build the AutoGPT images or prepare a local copy of the Block Stack."""

import argparse
import hashlib
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import urllib.request
from urllib.parse import urlsplit, urlunsplit


VERSION = "0.12.2"
REVISION = "835eab3dfedacd392c73bd48cbdee6ef4187d926"
TAG = f"sha-{REVISION}"
WEB_TAG = f"{TAG}-routes-v1-origins-v1-wildcard-v1"
BACKEND_TAG = f"{TAG}-origins-v1-wildcard-v1-chatgpt-device-v1"
ORIGIN = "https://github.com/Significant-Gravitas/AutoGPT"
ARCHIVE = f"https://codeload.github.com/Significant-Gravitas/AutoGPT/tar.gz/{REVISION}"
OUTPUT = Path.home() / ".local/share/microstacks/examples/autogpt"
PUBLISHED = (f"microstacks/autogpt-web:{WEB_TAG}", f"microstacks/autogpt-backend:{BACKEND_TAG}")
LOCAL = tuple(f"localhost/{image}" for image in PUBLISHED)
PLATFORMS = ("linux/amd64", "linux/arm64")
REPOSITORY = Path(__file__).resolve().parent
PUBLIC_URL = "AUTOGPT_PUBLIC_URL"
BROWSER_ORIGINS = "AUTOGPT_BROWSER_ORIGINS"
WILDCARD_INGRESS = "AUTOGPT_WILDCARD_INGRESS"


def manifests(directory):
    for child in sorted(directory.iterdir()):
        if child.is_dir() and (child / ".block").is_file():
            yield child / ".block"
            yield from manifests(child)


def public_origin(value):
    if any(character.isspace() or ord(character) < 32 for character in value) or any(
        character in value for character in "\\?#"
    ):
        raise argparse.ArgumentTypeError("use an HTTP(S) origin without a path, query, or fragment")
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.path not in ("", "/")
        or port == 0
        or url.netloc.endswith(":")
        or not re.fullmatch(r"[A-Za-z0-9.:\[\]-]+", url.netloc)
    ):
        raise argparse.ArgumentTypeError("use an HTTP(S) origin such as https://agents.example.com")
    try:
        address = ip_address(url.hostname)
    except ValueError:
        pass
    else:
        if address.is_unspecified:
            raise argparse.ArgumentTypeError("use a browser address, not a wildcard bind address")
    return urlunsplit((url.scheme, url.netloc, "", "", ""))


def compose(root, images=LOCAL, origin=None, browser_origins=()):
    image_names = dict(zip(PUBLISHED, images))
    models = [{"key": key, "value": os.environ[key]} for key in ("OPEN_ROUTER_API_KEY", "OPENAI_API_KEY")
              if os.environ.get(key)]
    for source in (REPOSITORY / ".stack", REPOSITORY / ".block", *manifests(REPOSITORY)):
        target = root / source.relative_to(REPOSITORY)
        manifest = json.loads(source.read_text(encoding="utf-8"))
        image = manifest["image"]
        published = f"{image['name']}:{image['version']}"
        if published in image_names:
            image["name"], image["version"] = image_names[published].rsplit(":", 1)
        if target == root / ".block":
            manifest["hash"] = hashlib.md5(f"/{images[0]}".encode()).hexdigest()
        if origin:
            for entry in manifest.get("env", []):
                if entry["key"] == PUBLIC_URL:
                    entry["value"] = origin
                elif entry["key"] == WILDCARD_INGRESS:
                    entry["value"] = "false"
        if browser_origins and manifest.get("path") in ("/", "/rest") and not manifest.get("link"):
            manifest.setdefault("env", []).append(
                {"key": BROWSER_ORIGINS, "value": ",".join(browser_origins)}
            )
        if published == PUBLISHED[1] and not manifest.get("link") and models:
            manifest.setdefault("env", []).extend(models)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def dockerfiles(source):
    subprocess.run(["git", "apply", str(REPOSITORY / "patches/request-origin.patch")],
                   cwd=source, check=True)
    subprocess.run(["git", "apply", str(REPOSITORY / "patches/wildcard-ingress.patch")],
                   cwd=source, check=True)
    subprocess.run(["git", "apply", str(REPOSITORY / "patches/chatgpt-device-origin.patch")],
                   cwd=source, check=True)
    backend = source / "autogpt_platform/backend/Dockerfile"
    frontend = source / "autogpt_platform/frontend/Dockerfile"
    content = frontend.read_text()
    marker = 'ENV NODE_ENV="production"'
    if content.count(marker) != 1:
        raise RuntimeError("unexpected upstream frontend Dockerfile")
    content = content.replace(marker, marker + """
ENV NEXT_PUBLIC_AGPT_SERVER_URL=/rest/api \\
    NEXT_PUBLIC_AGPT_WS_SERVER_URL=/ws \\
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


def publish_platforms(value):
    requested = tuple(value.split(","))
    if len(set(requested)) != len(requested) or not set(requested).issubset(PLATFORMS):
        raise argparse.ArgumentTypeError(f"use one or both of {', '.join(PLATFORMS)}")
    return requested


def image_platforms(image, *, allow_missing=False):
    command = registry(image)
    result = subprocess.run([*command, "--format", "{{json .Manifest}}"],
                            capture_output=True, text=True)
    if result.returncode:
        error = result.stderr.strip()
        if allow_missing and error.endswith(f"{image}: not found"):
            return None, {}
        raise RuntimeError(f"Could not inspect {image}: {error}")
    manifest = json.loads(result.stdout)
    digest = manifest["digest"]
    entries = manifest.get("manifests")
    if entries is None:
        config = json.loads(subprocess.check_output(
            [*command, "--format", "{{json .Image}}"], text=True
        ))
        entries = [{"platform": config, "digest": digest}]
    platforms = {}
    for entry in entries:
        platform = entry.get("platform", {})
        name = f"{platform.get('os')}/{platform.get('architecture')}"
        variant = platform.get("variant")
        if variant and not (name == "linux/arm64" and variant == "v8"):
            name = f"{name}/{variant}"
        if name in PLATFORMS:
            platforms[name] = entry["digest"]
    return digest, platforms


def publish_image(source, image, dockerfile, target, platforms):
    original, existing = image_platforms(image, allow_missing=True)
    missing = [platform for platform in platforms if platform not in existing]
    if not missing:
        print(f"Already published for {', '.join(platforms)}: {image}", flush=True)
        return

    metadata = source.parent / "build-metadata.json"
    repository = image.rsplit(":", 1)[0]
    exporter = f"type=image,name={repository},push=true,push-by-digest=true"
    subprocess.run(["docker", "buildx", "build", "--platform", ",".join(missing),
                    "--output", exporter, "--metadata-file", str(metadata),
                    *options(target, dockerfile), str(source)], check=True)
    digest = json.loads(metadata.read_text())["containerimage.digest"]
    incoming = f"{repository}@{digest}"
    _, built = image_platforms(incoming)
    if not set(missing).issubset(built):
        raise RuntimeError(f"Build did not publish all requested platforms: {incoming}")

    latest, _ = image_platforms(image, allow_missing=True)
    if latest != original:
        raise RuntimeError(f"{image} changed during the build; rerun publishing")
    sources = [f"{repository}@{original}"] if original else []
    subprocess.run(["docker", "buildx", "imagetools", "create", "--tag", image,
                    *sources, incoming], check=True)
    final, published = image_platforms(image)
    expected = {**built, **existing}
    if any(published.get(platform) != sha for platform, sha in expected.items()):
        raise RuntimeError(f"Published index did not preserve all platforms: {image}")
    print(f"Published {image} ({final}): {', '.join(sorted(published))}", flush=True)


def publish(source, platforms):
    for image, (dockerfile, target) in zip(PUBLISHED, dockerfiles(source)):
        publish_image(source, image, dockerfile, target, platforms)


def options(target, dockerfile):
    return ["--target", target, "--file", str(dockerfile),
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
            subprocess.run([*docker, "build", "--tag", image, *options(target, dockerfile), str(source)], check=True)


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
    parser.add_argument("--platform", type=publish_platforms,
                        help="limit --publish to one or both supported platforms (default: linux/amd64,linux/arm64)")
    parser.add_argument("--public-origin", type=public_origin,
                        help="browser origin for a reverse proxy or custom HTTPS deployment")
    parser.add_argument("--browser-origin", action="append", type=public_origin, default=[],
                        help="additional trusted browser origin; can be repeated")
    arguments = parser.parse_args()
    if arguments.publish:
        if (arguments.output or arguments.source
                or arguments.public_origin or arguments.browser_origin):
            parser.error("--publish does not accept manifest options")
        with tempfile.TemporaryDirectory(prefix="autogpt-publish-") as work:
            publish(checkout(Path(work)), arguments.platform or PLATFORMS)
        return
    if arguments.platform or (arguments.published and arguments.source):
        parser.error("--platform is for --publish; --source is for local preparation")
    if arguments.manifests_only and arguments.output is None:
        parser.error("--manifests-only requires a separate --output directory")
    scheme = urlsplit(arguments.public_origin or "http://localhost").scheme
    if any(urlsplit(value).scheme != scheme for value in arguments.browser_origin):
        parser.error("--browser-origin must use the same scheme as --public-origin (default http)")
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
        values = {entry["key"]: entry["value"] for entry in manifest.get("env", [])}
        if arguments.public_origin and values.get(PUBLIC_URL) != arguments.public_origin:
            parser.error(f"{output} uses a different origin; use --output in a new directory")
        if arguments.browser_origin and values.get(BROWSER_ORIGINS) != ",".join(arguments.browser_origin):
            parser.error(f"{output} uses a different browser allowlist; use --output in a new directory")
        print(f"Existing Block Stack: {output}")
        return
    os.umask(0o077)
    output.parent.mkdir(parents=True, exist_ok=True)
    if arguments.published:
        for image in images:
            subprocess.run(registry(image), check=True, stdout=subprocess.DEVNULL)
    elif not arguments.manifests_only:
        with tempfile.TemporaryDirectory(prefix="autogpt-") as work:
            source = checkout(Path(work), arguments.source)
            build(source)
    with tempfile.TemporaryDirectory(prefix=".prepare-", dir=output.parent) as staging:
        root = Path(staging) / output.name
        compose(root, images, arguments.public_origin, arguments.browser_origin)
        root.rename(output)
    print(f"Block Stack prepared: {output}")


if __name__ == "__main__":
    main()
