# Run the dual-theme inspection app

Use Python 3.13. Run application commands from this repository root. Services stay in the foreground and Ctrl+C stops them. No browser opens automatically. Choose another unused application port if needed; never stop an unrelated process to free a port.

## Ordinary inspection app

```powershell
python -B server.py --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/ manually. This entry does not load the AI assistant or model.

## Inspection app with local AI

The repository includes the AI server, assistant, browser interface and tests. Model weights, the llama.cpp executable and machine-specific desktop launchers are not part of the source repository.

Prepare the Qwen3-1.7B Q8_0 model and verified llama.cpp runtime using [AI_EXPERIMENT.md](AI_EXPERIMENT.md). Check the documented model SHA256 before use. From the directory containing the model, start the local runtime in one terminal:

```powershell
llama-server -m ./Qwen3-1.7B-Q8_0.gguf --host 127.0.0.1 --port 18081 -c 2048 -t 4 -tb 4 -ngl 0 -np 1 --jinja --reasoning off --alias local-qwen3-1.7b
```

If llama-server is not on PATH, replace its command name with the location of your verified executable. Model port 18081 is fixed by the AI application. Verify ownership before reusing a process on that port; do not send requests to an unknown service.

In another terminal, from this repository root:

```powershell
python -B ai_server.py --port 8004
```

Open http://127.0.0.1:8004/ manually. Both services bind only to loopback. Stop both terminals with Ctrl+C when finished. The two app entrypoints have separate in-memory simulation scenes.

The AI provides read-only summaries from the Python World snapshot. It does not control vehicles, change simulation state, report real sensor readings or contact an external AI provider. Errors and unavailable model service are reported rather than replaced with invented answers.

## Updates and verification

The server reads static assets on each request and sends no-store cache headers. Refresh an existing page after a frontend-only update; restarting the simulation is not required.

See [INTEGRATION_REPORT.md](INTEGRATION_REPORT.md) for behavior, test commands and known acceptance limits.
