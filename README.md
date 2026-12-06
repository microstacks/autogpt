<!-- Copyright 2026 Infranet Technologies, PBC; Author: Ashish Thakwani
SPDX-License-Identifier: BUSL-1.1
Change Date: Four years after first public distribution of this version under BUSL-1.1.
Change License: MPL-2.0 (see LICENSE). -->

# AutoGPT Platform

This single-node Block Stack uses the [AutoGPT Platform v0.12.2 multi-service
release](https://github.com/Significant-Gravitas/AutoGPT/tree/autogpt-platform-beta-v0.12.2/autogpt_platform).
It uses the upstream Next.js and Python images separately. It does not run
Docker Compose or the AutoGPT single-container image.

The repository root is a deployable Block Stack. It contains secret references,
not credential values.

```text
Router: Caddy (HTTP, REST and WebSocket routing)
/                         Next.js and Better Auth
|-- secrets               Generates and retains startup secrets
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

## Deploy

Use a Linux x86-64 Swarm manager with a Shell build that supports
`"router": true` on Block Stack endpoints and preserves explicit virtual
component ports. The rolling alpha without those changes cannot serve all
AutoGPT routes.

```sh
sudo env MICROSTACKS_OVERLAY_IMAGE=microstacks/overlay:autogpt-secrets-preview stack deploy github.com/microstacks/autogpt
```

Open [AutoGPT](http://autogpt.microstacks.local/) after the schema service starts.
Use `stack ps -r autogpt.microstacks.local` to check progress. No model
credentials are needed to start the UI.

The `/secrets` block generates credentials on first startup and keeps them
in the `autogpt-secrets` volume. Consumers fetch their values over dependency
links before launching. Use this example on a trusted host. Keep the secrets
volume with the database and queue data. A fresh secrets volume cannot
replace credentials for an existing installation.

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

To prepare a local copy for customization using the published images:

```sh
python3 prepare.py --published
sudo env MICROSTACKS_OVERLAY_IMAGE=microstacks/overlay:autogpt-secrets-preview stack deploy "$HOME/.local/share/microstacks/examples/autogpt"
```

Set `OPEN_ROUTER_API_KEY` or `OPENAI_API_KEY` before preparing a local copy
to configure a hosted model provider. These optional keys are not generated
by the startup secrets block. Keep that local copy private.

## License

The Microstacks example is licensed under the [Business Source License
1.1](LICENSE), changing to [MPL 2.0](LICENSE-MPL) after four years. The upstream
[AutoGPT Platform license](https://github.com/Significant-Gravitas/AutoGPT/blob/835eab3dfedacd392c73bd48cbdee6ef4187d926/autogpt_platform/LICENSE.md)
applies to AutoGPT; it is not relicensed here.
