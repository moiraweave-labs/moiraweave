# Inventory over MCP

This example runs a standalone Streamable HTTP server with two read-only
tools and fictional inventory. Run it on the same host as a local worker.
A container has its own loopback network, so this address only works if
the worker runs directly on the host.

From the runtime repository, start the example in a terminal.

```bash
uv sync --frozen --all-packages
.venv/bin/python examples/mcp/inventory.py
```

Set the same registry in the gateway and worker environments before
starting them. Use a single line of JSON.

```bash
export MOIRA_MCP_SERVERS='{"inventory":{"url":"http://127.0.0.1:18767/mcp","tools":["stock_count","list_products"]}}'
```

1. In **Agents → New agent**, choose a model with function calling.
2. Select **MCP · inventory** under **Tool source**. Check only **stock_count**.
3. Create the agent and start a session. Ask “Use stock_count to find available units of SKU A17.”
4. Check for 327 units and a successful **inventory / stock_count** event under
   **Run details**. The model cannot call the unselected product listing tool.

Stop the example with Ctrl+C. Remove its registry entry and restart the
worker and gateway to revoke access.

## Operator controls

Use HTTPS for remote servers. HTTP is accepted only on 127.0.0.1 or ::1.
Use lowercase aliases with letters, digits and underscores, beginning with
a letter. Keep each alias associated with one trusted endpoint. For bearer
authentication inject a secret named `MOIRA_MCP_TOKEN_INVENTORY` into the
worker environment for the alias `inventory`. For another alias, substitute
its uppercase spelling. Keep credentials out of URLs and agent instructions.

Only register trusted, read-only services with narrowly scoped credentials.
The worker checks the configured allowlist, the agent selection and the
server's read-only annotation. The annotation is a claim by the server.
It cannot enforce how a remote service behaves. The model provider sees
tool descriptions, schemas and results. The MCP server receives the
arguments the model constructs, which may contain conversation data.

An agent uses either one external server or the built-in tools. Each turn
allows four calls. The worker checks permissions again at dispatch and
fails if any selected tool is unavailable or lacks the read-only annotation.
