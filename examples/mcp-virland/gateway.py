"""Run a private, single-user MCP gateway for a local Virland registry."""

import hashlib
import http.client
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def ready(port):
    # Virland can report "running" before MCP-JS has bound its guest socket.
    # Check HTTP readiness without creating a session or sending a tool call.
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        conn.request("HEAD", "/mcp")
        response = conn.getresponse()
        return 200 <= response.status < 300 or (
            response.status == 405 and "POST" in response.getheader("Allow", "")
        )
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def guest_targets(virland, active=()):
    registry = json.loads(
        subprocess.check_output([virland, "list", "--json"], timeout=10)
    )
    targets = []
    for vm in registry:
        if vm["state"] != "running" or vm["minimal"]:
            continue
        name, port = vm["name"], vm["mcpPort"]
        if not re.fullmatch("[a-z0-9][a-z0-9-]{0,31}", name) or name == "virland":
            raise ValueError("Guest names must be valid and 'virland' is reserved")
        if (
            not isinstance(port, int)
            or not 0 < port <= 65535
            or port in (3000, 15000, 15020, 15021)
        ):
            raise ValueError(f"Invalid MCP port for {name}")
        if vm["mcp"] != f"http://127.0.0.1:{port}/mcp":
            raise ValueError(f"Unexpected MCP endpoint for {name}")
        target = {
            "name": name,
            "mcp": {"host": "127.0.0.1", "port": port, "path": "/mcp"},
        }
        # Avoid waking guests or keeping them alive with periodic probes.
        if target in active or ready(port):
            targets.append(target)
    return sorted(targets, key=lambda t: t["name"])


def write_config(path, virland, key_hash, guests):
    host = {"name": "virland", "stdio": {"cmd": virland, "args": ["mcp"]}}
    config = {
        "config": {"mcp": {"dynamicTargets": True, "sessionTasks": True}},
        "gateways": {"local": {"bindAddress": "127.0.0.1", "port": 3000}},
        "mcp": {
            "gateways": ["local"],
            "prefixMode": "always",
            # A stopped VM may close its event stream before the registry poll.
            "failureMode": "failOpen",
            "policies": {
                # Booting a fresh guest can take minutes.
                "timeout": {"requestTimeout": "5m", "backendRequestTimeout": "5m"},
                "apiKey": {"mode": "strict", "keys": [{"keyHash": key_hash}]},
                "requestHeaderModifier": {"remove": ["authorization"]},
            },
            "targets": [host, *guests],
        },
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(config))
    tmp.replace(path)
    print(
        "Configured targets:", ", ".join(t["name"] for t in [host, *guests]), flush=True
    )


def main():
    virland = shutil.which(os.environ.get("VIRLAND_CLI", "virland"))
    gateway = shutil.which(os.environ.get("AGENTGATEWAY", "agentgateway"))
    if not virland or not gateway:
        sys.exit("Set VIRLAND_CLI and AGENTGATEWAY or put both executables on PATH.")
    virland = os.path.abspath(virland)
    key = os.environ.pop("VIRLAND_GATEWAY_KEY", "")
    if not re.fullmatch(r"[a-fA-F0-9]{64}", key):
        sys.exit("Set VIRLAND_GATEWAY_KEY to a fresh 32-byte key encoded as hex.")
    key_hash = "sha256:" + hashlib.sha256(key.encode()).hexdigest()
    env = dict(
        os.environ,
        ADMIN_ADDR="127.0.0.1:15000",
        STATS_ADDR="127.0.0.1:15020",
        READINESS_ADDR="127.0.0.1:15021",
    )
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "config.yaml"
        guests = guest_targets(virland)
        write_config(path, virland, key_hash, guests)
        gateway_process = subprocess.Popen([gateway, "-f", str(path)], env=env)
        try:
            while gateway_process.poll() is None:
                time.sleep(2)
                updated = guest_targets(virland, guests)
                if updated != guests:
                    write_config(path, virland, key_hash, updated)
                    guests = updated
            return gateway_process.returncode
        finally:
            if gateway_process.poll() is None:
                gateway_process.terminate()
                try:
                    gateway_process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    gateway_process.kill()
                    gateway_process.wait()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
