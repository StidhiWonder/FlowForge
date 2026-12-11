# FlowForge — Workflow Automation Studio

A local-first Python workflow automation platform with a desktop editor, authenticated FastAPI endpoints, persistent queue, interval scheduler, and CLI. Built as a software engineering internship portfolio project.

**Status:** v1.1.0 Studio Edition — local Windows acceptance complete; public CI and release publication pending. 55 automated tests and Ruff checks passed on Windows. The desktop, REST API, concurrency, scheduler and packaged executable were validated locally. See [acceptance record](docs/ACCEPTANCE.md).

## Quick start (Windows CMD)

```cmd
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[api,gui,dev]"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m flowforge demo
.\.venv\Scripts\python.exe -m flowforge gui
```

In the desktop app select **Load demo** then **Queue run**. Inspect the execution history and individual step events. For a CLI-only install use `pip install .`.

## Studio Edition (v1.1.0)

- Scrollable, connected workflow canvas with drag-to-reorder and color-coded execution status for the latest run matching the applied workflow definition.
- Field-based step inspector with advanced JSON editing; changes can be applied with Ctrl+Enter. JSON-valued fields preserve numeric, boolean and object types.
- Four built-in templates: order intake, CSV quality check, scheduled reminder and HTTPS integration (requires an operator-configured endpoint alias). Loading a template does not save it automatically; saving an existing ID updates that workflow.
- Dashboard: total runs, success rate (successful / successful + failed), failed runs, queued/running runs, mean completed execution duration and seven UTC days of execution volume.
- CLI equivalents: `python -m flowforge dashboard`, `python -m flowforge templates`, `python -m flowforge template "CSV quality check"` (prints the workflow and input; does not save them).

Drag a node to another slot to change execution order. References are not rewritten automatically: keep producers before their consumers. The canvas is sequential, not a free-form DAG. The database schema and existing stored data are unchanged. Existing schedules may resume when the GUI starts.

## Architecture

```mermaid
flowchart TD
  GUI[CustomTkinter editor] --> Store[SQLite store / WAL]
  CLI[CLI] --> Store
  API[FastAPI and webhook routes] --> Store
  Scheduler[Persistent interval scheduler] --> Store
  Store --> Worker[Atomic claim / background worker]
  Worker --> Engine[Sequential workflow engine]
  Engine --> Registry[Allowlisted step registry]
  Engine --> Store
```

The queue snapshots the workflow at enqueue time. SQLite transactions protect claims and scheduled enqueue operations from duplicates across concurrent workers. Each execution records terminal state and step attempts. Transient HTTP failures can be retried with bounded exponential backoff; validation errors are not retried. Schedules skip missed intervals and avoid overlapping queued/running runs of the same workflow. No arbitrary Python, shell or user-supplied URL execution is permitted.

## Workflow format

```json
{
  "id": "hello",
  "name": "Hello workflow",
  "steps": [
    {"id": "greeting", "type": "template", "config": {"text": "Hello {{input.name}}"}}
  ]
}
```

References `{{input.key}}` and `{{steps.step_id.key}}` resolve against JSON data; a whole-value reference preserves the original type. Steps run in order, and only earlier results are accessible. Workflows permit 1–25 steps, up to three retries per step, and bounded JSON payloads (256 KiB). Step types:

| Type | Configuration | Behavior |
|---|---|---|
| `set` | `value` | Emit a JSON value |
| `template` | `text` | Render text from references |
| `select` | `value`, `path` | Extract dotted JSON path |
| `csv_summary` | `text` | Validate CSV shape, count rows and return headers |
| `assert_equal` | `left`, `right` | Fail workflow if values differ |
| `delay` | `seconds` | Pause 0–5 seconds |
| `http_get` | `endpoint` | GET an operator-configured HTTPS endpoint |

See `examples/order_demo.json` and `examples/input.json`.

## CLI reference

Activate your environment or prefix commands with its Python executable. `--db PATH` is an optional **global** argument before the command.

```shell
python -m flowforge save examples/order_demo.json
python -m flowforge list
python -m flowforge show order-demo
python -m flowforge run order-demo --input-file examples/input.json
python -m flowforge enqueue order-demo --input-file examples/input.json
python -m flowforge worker
python -m flowforge history
python -m flowforge status RUN_ID
python -m flowforge cancel RUN_ID
python -m flowforge schedule order-demo --seconds 30 --input-file examples/input.json
python -m flowforge schedules
python -m flowforge disable-schedule order-demo
```

`run` processes queued work until the requested run reaches a terminal state; it may process other queued jobs first. `worker` stays active and executes queued/scheduled jobs. The GUI and API each start a worker too. Queued runs can be cancelled; running workflows are not forcibly cancelled. After confirming a crashed worker is no longer active, `python -m flowforge abandon RUN_ID --confirm-worker-stopped` marks a stranded run interrupted. Do not use this command on an active worker. Interrupted runs are not automatically replayed.

## REST API

Set a strong random key (at least 16 characters, preferably 32+). For Windows CMD generate one with `python -c "import secrets; print(secrets.token_urlsafe(32))"`, then set it in the current terminal with `set "FLOWFORGE_API_KEY=YOUR_GENERATED_KEY"`. Do not commit the key or include it in screenshots.

```shell
python -m flowforge serve
```

Open `http://127.0.0.1:8000/docs` for OpenAPI documentation. Supply `X-API-Key` on protected requests. The default bind is loopback. `GET /health` and OpenAPI documentation are public; all business endpoints require the key.

| Method | Path |
|---|---|
| GET | /workflows |
| PUT / GET | /workflows/{id} |
| POST | /workflows/{id}/runs |
| POST | /webhooks/{id} |
| GET | /runs |
| GET | /runs/{id} |
| POST | /runs/{id}/cancel |
| GET | /schedules |
| PUT / DELETE | /schedules/{id} |

Example Windows CMD request (save the example workflow first):

```cmd
curl -H "X-API-Key: %FLOWFORGE_API_KEY%" -H "Content-Type: application/json" --data-binary "@examples/input.json" http://127.0.0.1:8000/webhooks/order-demo
```

The response returns a run ID and HTTP 202; poll `/runs/{id}`. Enable schedules with JSON `{"seconds":30,"input":{...}}`.

## Outbound HTTP

Disabled by default. A trusted operator can configure `FLOWFORGE_ENDPOINTS` as a JSON mapping of endpoint aliases to complete HTTPS URLs. Only configured aliases are accepted; redirects are rejected, certificate validation is enabled, environment proxy use is disabled, and responses are size-limited. Never configure privileged or sensitive endpoints for untrusted workflow authors. Endpoint URLs are trusted operator configuration, not a sandbox against malicious administrators or DNS changes. Only GET is supported; 408/429/selected 5xx and network failures are retryable. The socket timeout is not a strict whole-request deadline.

## Packaging / deployment

Windows: `powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1`. Keep the entire `dist/FlowForge/` directory, not only the executable. CLI commands also work through `FlowForge.exe`. GUI starts with no arguments. The build performs a copied-folder demo smoke test. Local Windows executable acceptance was reported as 15/15 passed, including packaged GUI and REST API operation. The executable is unsigned; independent clean-machine validation remains outstanding.

Docker API (optional, local machine only):

```shell
docker build -t flowforge .
docker run --rm -p 127.0.0.1:8000:8000 -e FLOWFORGE_API_KEY -v flowforge-data:/data flowforge
```

Set the key in your shell first. The image is configured to run as a non-root user. Local Docker testing was deliberately skipped; the Docker build and runtime are unverified.

## Security and operations

- Single trusted user / single administrative API key, not multi-tenant production software. Do not expose directly to the Internet; external deployments need TLS, network controls, rate limits and authorization improvements.
- Local database stores workflows and payloads/results in plaintext. Never use real credentials or confidential data in demo workflows. Do not publish the DB or private logs. Back up the DB using SQLite's backup API or after shutting down all workers.
- Default storage: `~/.flowforge/flowforge.db`; `FLOWFORGE_HOME` overrides it. Logs rotate in the same folder. Workflows and schedules persist; the scheduler only runs while a GUI/API/worker is active.
- No DAG branching, free-form node positioning, distributed broker, cron, multi-user roles or exactly-once external delivery in this MVP. HTTP requests can be repeated after transient failures. There is no automatic retention/pruning of run history yet.

## Documentation

- [Greek user manual](docs/USER_MANUAL_EL.md)
- [Acceptance and test scope](docs/ACCEPTANCE.md)
- [Architecture and data model](docs/ARCHITECTURE.md)

## Quality checks

The repository includes 55 automated tests (including 12 security tests), and the following isolated integration labs can be run from the project root:

```shell
python flowforge_api_lab.py
python flowforge_scheduler_lab.py
```

Each lab passed 12 checks locally on Windows. Security tests use simulated outbound HTTPS responses; live external HTTPS remains unverified. A Starlette TestClient/httpx deprecation warning was observed in the Windows test suite; it did not fail tests. GitHub Actions is configured for Windows and Ubuntu, with a Windows distribution artifact; see the Actions tab for actual results.

## License

See [LICENSE](LICENSE).
