# Grafana MCP setup

This guide connects the official [`mcp-grafana`](https://github.com/grafana/mcp-grafana) server to the local Grafana instance at `http://localhost:3000`. The server uses Grafana's HTTP API; it does not need a Grafana container network address when the MCP client runs on the same machine.

## Create a read-only service account

1. Sign in to `http://localhost:3000` with the local Grafana administrator account.
2. Open **Administration → Users and access → Service accounts**.
3. Create `mcp-grafana-readonly` with the **Viewer** role.
4. Create a service account token and store it in the ignored project `.env` file:

   ```dotenv
   GRAFANA_SERVICE_ACCOUNT_TOKEN=<paste-token-locally>
   ```

   Do not commit `.env`, paste the token into chat, or put a real token in a checked-in client configuration. The token is a secret and should be rotated if it is exposed.

Viewer access allows read-only Grafana API operations. Datasource query access also depends on the datasource permissions configured in Grafana.

## Install and run the official server

Install `uv` on the machine that will run the MCP client; `uvx` is provided by `uv`. The server command is:

```powershell
$env:GRAFANA_URL = 'http://localhost:3000'
$env:GRAFANA_SERVICE_ACCOUNT_TOKEN = '<read-token-from-local-secret-store>'
uvx mcp-grafana
```

For local work, load the token from `.env` without printing it:

```powershell
$line = Get-Content .env | Where-Object { $_ -match '^GRAFANA_SERVICE_ACCOUNT_TOKEN=' } | Select-Object -First 1
if (-not $line) { throw 'GRAFANA_SERVICE_ACCOUNT_TOKEN is missing from .env' }
$env:GRAFANA_URL = 'http://localhost:3000'
$env:GRAFANA_SERVICE_ACCOUNT_TOKEN = $line.Substring('GRAFANA_SERVICE_ACCOUNT_TOKEN='.Length)
uvx mcp-grafana
```

Keep this process running while the MCP client connects over stdio. If the client itself launches the server, configure the same executable and environment in that client's MCP settings. For example, the Claude Code user configuration uses:

```json
{
  "mcpServers": {
    "grafana": {
      "command": "uvx",
      "args": ["mcp-grafana"],
      "env": {
        "GRAFANA_URL": "http://localhost:3000",
        "GRAFANA_SERVICE_ACCOUNT_TOKEN": "<set-locally; never commit a real token>"
      }
    }
  }
}
```

Replace the placeholder locally with the service account token, or use the client's supported secret/environment substitution mechanism. Do not assume `${VARIABLE}` interpolation works in JSON; MCP clients handle substitutions differently. To avoid storing a token in settings, launch the MCP client from a shell where `GRAFANA_SERVICE_ACCOUNT_TOKEN` is already set, and use a client configuration that inherits that environment.

When the client runs on another teammate's laptop, `localhost` points to that laptop. Set `GRAFANA_URL` to the demo host's reachable LAN URL (for example, `http://<demo-host>:3000`) and create a separate Viewer token for that host. Do not send a token through chat.

## Verify the connection

From the MCP client, list datasources and run a small Prometheus query such as `up`. If the stack has recent logs, check Loki's available labels before choosing a log query. The datasource UIDs in the local provisioning file are `prometheus`, `tempo`, and `loki`; verify them against Grafana if the stack has been reset or reconfigured.

## Current local check

On 2026-12-19, `http://localhost:3000/api/health` returned HTTP 200 and Grafana reported version 13.4.0. Its datasource API returned Prometheus (`prometheus`), Tempo (`tempo`), and Loki (`loki`). A Viewer service account named `mcp-grafana-readonly` existed and had one token. A local `.env` file contained a token value and is ignored by Git. Prometheus had no application `llm_*`, `rag_*`, or `mcp_*` series at the time checked; Loki exposed `service_name` and `service_instance_id` labels, but a `{}` query timed out. `uvx` and the MCP client's availability were not verified in this session, so an MCP handshake and datasource query through the server remain unverified.
