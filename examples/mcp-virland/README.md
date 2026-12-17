# Virland guests in one MCP session

This fork adds two opt-in settings for stateful Streamable HTTP. A client can
connect before any guests exist, start a VM with the host tools, and then
discover and call that VM's tools in the same MCP session.

## Try the example locally

Use a dedicated [Virland](https://github.com/r33drichards/virland) registry
with full computer-use guests. The example needs Python 3, the Virland CLI,
and the gateway built from this branch. Run these commands from the
Agentgateway checkout in a private environment.

```sh
cargo build --locked -p agentgateway-app
export AGENTGATEWAY="$PWD/target/debug/agentgateway"
export VIRLAND_CLI="$(command -v virland)"
export VIRLAND_STATE_DIR="$(mktemp -d)"
export VIRLAND_GATEWAY_KEY="$(openssl rand -hex 32)"
python3 examples/mcp-virland/gateway.py
```

The tested Linux build also works with
`cargo build --locked -p agentgateway-app --no-default-features --features crypto-aws-lc`.
For that build, run the launcher with
`_RJEM_MALLOC_CONF=prof:true,prof_active:false MALLOC_CONF=prof:true,prof_active:false python3 examples/mcp-virland/gateway.py`
if the binary reports unavailable jemalloc profiling at startup.

To reuse an existing registry, set `VIRLAND_STATE_DIR` to its absolute path
instead of creating an empty directory. With a Virland checkout, set
`VIRLAND_CLI` to the absolute path of `scripts/virland`. The gateway binds
to loopback on port 3000 and uses ports 15000, 15020 and 15021 for local
administration and monitoring. Only share the bearer key with a trusted
client. The key grants access to host management and every running guest
in the selected registry. The launcher writes only a hash of the key to its
temporary configuration and removes the incoming authorization header.

1. Configure one Streamable HTTP connection to `http://127.0.0.1:3000/mcp`
   with the header `Authorization: Bearer <value of VIRLAND_GATEWAY_KEY>`.
   Use MCP `2025-11-25`. For MCP-JS tasks, include the following in
   `initialize.params.capabilities`.

   ```json
   {"extensions":{"io.modelcontextprotocol/tasks":{}}}
   ```

2. Send `notifications/initialized`, retain the session ID, and keep the
   session's GET stream open. Call `tools/list` and check the host's capacity
   before provisioning. A Virland host that provides `host_resources` exposes
   it here as `virland_host_resources`.
3. Create a guest with `virland_create`, for example with
   `{"name":"alpha","headless":true,"wasmImage":"/absolute/path/to/computer-use.wasm"}`.
   Call `virland_start` with `{"name":"alpha"}`.
4. After `notifications/tools/list_changed`, call `tools/list` again. Call
   `alpha_run_js` with `{"code":"console.log(6*7)"}`. With compatible MCP-JS,
   the response contains a task ID. Pass the entire ID unchanged to
   `tasks/get` or `tasks/cancel`. The completed example prints `42`.
5. Call `virland_stop` with `{"name":"alpha"}`. Refresh the list on the next
   notification. The host tools stay available. Ctrl-C stops the launcher
   and gateway. VMs retain their own lifecycle.

## What changes on reload

The launcher polls `virland list --json` every two seconds. It writes a new
gateway config atomically when the running guest list changes. It only
registers non-minimal guests on their Virland loopback endpoints. Before
adding a guest, an HTTP HEAD request checks readiness without opening an MCP
session. The example allows five minutes for cold starts. Set the MCP
client's request timeout accordingly. Reserve the name `virland` for the
host. Avoid reusing a name for a different VM during
a session. Let the client observe removal before restarting a guest.

The essential settings are shown below. The launcher also supplies targets,
a loopback listener and authentication.

```yaml
config:
  mcp:
    dynamicTargets: true
    sessionTasks: true
mcp:
  prefixMode: always
  failureMode: failOpen
  policies:
    timeout:
      requestTimeout: 5m
      backendRequestTimeout: 5m
```

- `dynamicTargets` keeps sessions in memory and sends tool-list changes
  when unconditional target names change on the same backend. Each new
  target negotiates the session protocol on first use. Multiple requests
  share that initialization. Use one instance or session affinity. A gateway
  restart or session expiry requires a new initialization.
- `sessionTasks` forwards an explicitly requested SEP-2663 extension on
  stateful MCP 2025-11-25 initialization. Only compatible servers create
  tasks. Poll for results. The open GET stream carries membership changes
  and does not subscribe to new guests' individual progress streams.
- `prefixMode: always` keeps names and task IDs stable as target counts
  change. Leave the host target present throughout the session.
- `failureMode: failOpen` keeps healthy targets available when a VM exits
  before the registry poll. A partial tool list can omit an unavailable
  guest. Re-list if a guest was still starting. A client that ignores
  notifications must explicitly refresh its tools.

Both new settings default to false. This fork leaves stateless transports
and the existing modern protocol path unchanged.

## Focused regression tests

```sh
RUST_LOG=info cargo test --locked -p agentgateway --no-default-features \
  --features crypto-aws-lc --lib 'mcp::' -- --test-threads=3
```
