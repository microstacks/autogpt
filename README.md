<!-- Copyright 2026 Infranet Technologies, PBC; Author: Ashish Thakwani
SPDX-License-Identifier: BUSL-1.1
Change Date: Four years after first public distribution of this version under BUSL-1.1.
Change License: MPL-2.0 (see LICENSE). -->

# AutoGPT Platform

This single-node Block Stack uses the [AutoGPT Platform v0.12.2 multi-service
release](https://github.com/Significant-Gravitas/AutoGPT/tree/autogpt-platform-beta-v0.12.2/autogpt_platform).
It uses the upstream Next.js and Python images separately. It does not run
Docker Compose or the AutoGPT single-container image.

The stack lives in [`stack/`](stack/). These are templates, not a deployable
checkout: `prepare.py` fills in credentials and writes the deployable manifests
outside Git. It does not use default passwords.

```text
Router: Caddy (HTTP, REST and WebSocket routing)
/                         Next.js and Better Auth
|-- postgres              -> /api/postgres
|-- schema                -> /api/schema (startup readiness)
|-- api                   REST API
|   |-- postgres          PostgreSQL with pgvector
|   |-- redis             One Redis Cluster shard for a local trial
|   |-- rabbitmq          Work queues
|   |-- falkordb          Graph memory
|   |-- clamav            File scanning
|   |-- schema            Database migrations and startup readiness
|   |-- executor          Workflow worker
|   |-- copilot           Copilot worker
|   |-- scheduler         Scheduled workflows
|   |-- database          Database service
|   |-- notification      Notification worker
|   |-- linking           Account linking
|   `-- catalog           Startup catalog sync job
`-- events                WebSocket API
    `-- redis             -> /api/redis
```

Caddy uses three virtual endpoints: the root on port 3000, the REST API on
8006, and WebSockets on 8001. Only the two backend endpoints opt in to being
reachable by the router. The database, queues, and workers are not routed
by Caddy.

Use a Shell build linked against Stack with support for `"router": true` on
Block Stack endpoints. Older alpha binaries don't project those endpoints
to the router. On a Linux host with that build, Docker BuildKit, and Python
3.8 or later, run from this checkout:

```sh
python3 prepare.py &&
  stack deploy "$HOME/.local/share/microstacks/examples/autogpt"
```

Preparation is one time. It generates private local manifests and builds
the application images on the Swarm manager selected by `stack info`. Later
deployments only need the `stack deploy` line. Use a machine with enough memory
for the [upstream frontend build](https://github.com/Significant-Gravitas/AutoGPT/blob/autogpt-platform-beta-v0.12.2/docs/platform/single-container.md#requirements),
not the default 4 GiB macOS Sandbox.

Open [AutoGPT](http://autogpt.microstacks.local/) after the schema service starts.
Use `stack ps -r autogpt.microstacks.local` to check progress. No model credentials
are needed to start the UI. For the default hosted [model and memory
profile](https://github.com/Significant-Gravitas/AutoGPT/blob/autogpt-platform-beta-v0.12.2/docs/platform/single-container.md#models-and-memory),
set `OPEN_ROUTER_API_KEY` and `OPENAI_API_KEY` in the shell before preparation.
Keep the generated manifests private and use this HTTP example on a trusted host.

## Publish Images

Run from this checkout on a Linux Buildx host with more than 8 GiB
available to Docker and with push access to the `microstacks` namespace.
Choose the target architecture before publishing; use a builder with both
platforms for a multi-platform release.

```sh
docker login
python3 prepare.py --publish --platform linux/amd64
```

Both images use the same tag, `sha-835eab3dfedacd392c73bd48cbdee6ef4187d926`:

- `microstacks/autogpt-web`
- `microstacks/autogpt-backend`

The publisher uses the exact AutoGPT commit, preserves the upstream license
files, records the commit in OCI metadata, and reports the verified registry
digests. It leaves tags that already exist unchanged.

Once both tags are available, use them without building either image:

```sh
python3 prepare.py --published &&
  stack deploy "$HOME/.local/share/microstacks/examples/autogpt"
```

## License

The Microstacks example is licensed under the [Business Source License
1.1](LICENSE), changing to [MPL 2.0](LICENSE-MPL) after four years. The upstream
[AutoGPT Platform license](https://github.com/Significant-Gravitas/AutoGPT/blob/835eab3dfedacd392c73bd48cbdee6ef4187d926/autogpt_platform/LICENSE.md)
applies to AutoGPT; it is not relicensed here.
