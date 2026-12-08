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
Router: Caddy (one upstream to Microstacks)
/                         Next.js and Better Auth
|-- secrets               Generates and retains startup secrets
|-- postgres              -> /rest/postgres
|-- rest-api              -> /rest (private Web-to-REST dependency)
|-- rest                  REST API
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
`-- ws                    WebSocket API
    `-- redis             -> /rest/redis
```

Caddy forwards to one loopback listener. Microstacks routes `/rest/api/*` to
the REST component after stripping `/rest`, and it forwards `/ws` unchanged
to the WebSocket component. The frontend owns `/` and its own `/api/*`
routes. Next.js uses the private REST dependency at `127.0.0.1:8006` and
waits for REST and its database to be ready before serving signup. Backend
auth consumers reach the Web signing-key endpoint over a
separate TCP dependency at `127.0.0.1:3000`. It does not share the component's
HTTP listener on port 80. The database, queues, and workers are not exposed by
the router.

## Deploy

Use Docker Swarm on x86-64 or ARM64 Linux, or in Microstacks Sandbox on
Apple Silicon macOS. Use an Overlay image that supports startup secrets and
dedicated TCP links. Docker selects the matching Linux image automatically.

```sh
sudo env MICROSTACKS_OVERLAY_IMAGE=microstacks/overlay:autogpt-auth-port-preview stack deploy github.com/microstacks/autogpt
```

Open the same IP or domain you chose at deploy time. The stack derives one
public origin from the deployment's DNS name or explicit IP, so Web auth,
backend links, and provider callbacks agree. For example, to bind to a
specific IP, substitute an address assigned to your host:

```sh
sudo env MICROSTACKS_OVERLAY_IMAGE=microstacks/overlay:autogpt-auth-port-preview stack deploy github.com/microstacks/autogpt 192.0.2.20
```

For a public HTTPS domain behind a reverse proxy, or when binding to
`0.0.0.0`, set the exact origin users will visit. From this checkout:

```sh
python3 prepare.py --published --output "$HOME/autogpt-config/autogpt" --public-origin https://agents.example.com
sudo env MICROSTACKS_OVERLAY_IMAGE=microstacks/overlay:autogpt-auth-port-preview stack deploy "$HOME/autogpt-config/autogpt" 192.0.2.20
```

The HTTPS example assumes the proxy and DNS are already configured. OAuth
providers may require a registered HTTPS redirect URL; setting the public
origin does not remove that requirement. Use the exact configured origin
throughout login and onboarding rather than switching between IP and domain.

### Wildcard ingress

```sh
sudo env MICROSTACKS_OVERLAY_IMAGE=microstacks/overlay:autogpt-auth-port-preview stack deploy github.com/microstacks/autogpt 0.0.0.0
```

Open the host's IP or domain. Local password signup and login stay on that
origin; the app does not register it from the request. A regular user can
select **Connect ChatGPT** and complete device verification without an admin
account or a saved Public URL. After connecting, select ChatGPT in a new
conversation and send a test message.

A site administrator can set **Public URL** in **Admin Settings** for
providers that require a browser redirect and for auth email links. The app
stores that URL in Postgres. A normal signup does not create an administrator.

Use the default HTTP mode only for testing on a trusted network. For
production HTTPS, configure the public origin and TLS explicitly as described
above so the auth cookies are secure from the start. OAuth providers still
require a registered callback URL.

### Multiple browser origins

The request-origin image variant lets AutoGPT use the browser's approved
origin for login and integration callbacks. It records the approved origin
when OAuth starts and reuses it for the code exchange. The configured public
origin is still the fallback and JWT issuer. The browser origins must all use
the same HTTP or HTTPS scheme because the app uses one session cookie policy.

For multiple origins, declare them when preparing a local copy of the manifests:

```sh
python3 prepare.py --published --output "$HOME/autogpt-config/autogpt" --public-origin https://agents.example.com --browser-origin https://agents-alt.example.com
sudo env MICROSTACKS_OVERLAY_IMAGE=microstacks/overlay:autogpt-auth-port-preview stack deploy "$HOME/autogpt-config/autogpt" 0.0.0.0
```

Repeat `--browser-origin` to allow additional IP or domain origins. The
reverse proxy must keep the original host and must not pass through
client-supplied forwarding headers unchanged. Register each callback URL
with the OAuth provider. Binding to `0.0.0.0` doesn't authorize arbitrary
hosts. For a single public IP, the direct GitHub deployment above does not
require preparing manifests.

On this single-node preview, the Swarm DNS VIP can hide the caller's task IP.
The router then returns the destination address without the TCP port metadata
needed to open Web's auth links. Run these commands on the Swarm manager to
point Web at the router task directly:

```bash
(
set -eu
MAP=autogpt.microstacks.local # Set this to the Vector Map name reported by stack deploy.
service_at() {
  docker service ls --filter "label=com.microstacks.vector.map=$MAP" \
    --filter "label=com.microstacks.block.path=$1" --format '{{.Name}}'
}
ROUTER=$(service_at "$MAP")
WEB=$(service_at /)
ROUTER_TASK=$(docker ps -q --filter "label=com.docker.swarm.service.name=$ROUTER")
ROUTER_PID=$(docker inspect -f '{{.State.Pid}}' "$ROUTER_TASK")
ROUTER_IP=$(sudo nsenter -t "$ROUTER_PID" -n ip -4 -o addr show dev eth0 |
  awk '{split($4, addr, "/"); print addr[1]; exit}')
[ -n "$ROUTER_IP" ] || { echo "No IPv4 address on the router task" >&2; exit 1; }
docker service update --no-resolve-image --detach=false --env-add "DNS=$ROUTER_IP" "$WEB"
)
```

This restarts only Web and leaves the volumes intact. Reapply it if Swarm
replaces the router task and assigns it a new IP. The override changes Web's
DNS resolver, not the application's dependency addresses. The backend still
uses `127.0.0.1:3000` for Web auth.

Open the deployment's public URL after the schema service starts. Use
`stack ps -r` to check progress. No model credentials are needed to start
the UI.

The `/secrets` block generates credentials on first startup and keeps them
in the `autogpt-secrets` volume. Consumers fetch their values over dependency
links before launching. Use this example on a trusted host. Keep the secrets
volume with the database and queue data. A fresh secrets volume cannot
replace credentials for an existing installation.

## Publish Images

Run from this checkout on a Buildx host with more than 8 GiB available to
Docker and push access to the `microstacks` namespace. The build defaults to
`linux/amd64` and `linux/arm64`. Use a builder that supports both platforms.

```sh
docker login
docker buildx create --name autogpt-images --driver docker-container --bootstrap
BUILDX_BUILDER=autogpt-images python3 prepare.py --publish
```

The publisher keeps the `-wildcard-v1` frontend image and uses a new
`-wildcard-v1-chatgpt-device-v1` backend tag. Direct GitHub deployment and
`prepare.py --published` use those same tags.

The publisher uses the exact AutoGPT commit, preserves the upstream license
files, records the commit in OCI metadata, and verifies both registry indexes.
To avoid slow emulation, publish sequentially from native builders: add
`--platform linux/amd64` on x86-64 and `--platform linux/arm64` on ARM64.
The next run adds missing architectures without rebuilding or replacing the
existing ones. Reuse the builder on subsequent runs.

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
