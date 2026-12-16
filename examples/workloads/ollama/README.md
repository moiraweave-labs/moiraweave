# Chat with a local Ollama model

This Linux example connects a running MoiraWeave workspace to Ollama on the
same host. It uses Python 3 and the standard library. The worker sends each
turn to a small HTTP adapter. Only the adapter talks to Ollama on loopback.

## Start the adapter

Start the [local stack](../../../README.md#try-the-demo-agent) first. Use a
trusted, single-user machine with Docker Engine, Bash and an Ollama installation
that has a local chat model. Run `ollama serve` if the server is stopped.
Check the model tag with `ollama list`. The example was tested with
`gemma4:12b`. Run `ollama pull gemma4:12b` if you want to download it.

In the workspace that contains `moiraweave.yaml`, run the following command.
Replace the checkout path with your local path.

```bash
MODEL=gemma4:12b /path/to/moiraweave/examples/workloads/ollama/start.sh
```

Leave this terminal open. The script writes the `local-assistant` manifest
into the workspace, reads the network name from Docker Compose and listens on the
bridge address at port 18765. It limits clients to the worker, gateway and bridge
addresses. It does not expose Ollama to the network. The adapter has no user
authentication or TLS. Keep it off public and shared networks.

## Verify the connection

In a second terminal in the same workspace, register the local manifests
and their deployment records. This refreshes all local deployments.

```bash
moira deploy local --register
moira workload status local-assistant
moira agent chat local-assistant "Remember that our project is called Atlas." --watch
```

Open [the console](http://localhost:3000/agents?agent=local-assistant),
select the same session and ask “What is the project called?”.
Use **Inspect** to open the corresponding run.

## Limits and shutdown

- One request runs at a time. A busy adapter returns HTTP 503.
- The adapter remembers up to six complete turns for each of the 32 most
  recently used sessions. It never reads files, executes commands or calls tools.
- Stop it with Ctrl+C. Its memory resets on restart. The platform retains
  its own history in Postgres.
- Restart the script after recreating containers because their addresses may
  change. If the bridge changes, review the existing workspace manifest and
  update the endpoint before registering the deployment again.
