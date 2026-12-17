# Enterprise IT Helpdesk & Incident Command (Products 7A + 8A)

Unified IT Helpdesk & Incident Command platform combining **Channels & Messaging (7A)** and **Ticket Triage Agent (8A)** over a single ACID-transactional SQLite database (`helpdesk.db`).

## Quick Start

```powershell
python server.py
```

Open `http://127.0.0.1:8000` in your browser.

## Configuration (Environment Variables)

| Variable | Default | Description |
|---|---|---|
| `HELPDESK_HOST` | `127.0.0.1` | Bind address |
| `HELPDESK_PORT` | `8000` | Listen port |
| `HELPDESK_DB_PATH` | `./helpdesk.db` | SQLite database file path |
| `HELPDESK_LOG_LEVEL` | `INFO` | Python logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `HELPDESK_MAX_BODY_BYTES` | `65536` | Max JSON request payload size in bytes |
| `HELPDESK_RATE_LIMIT_RPM` | `120` | Per-IP write requests per minute (`0` disables) |
| `HELPDESK_SEED_DEMO` | `1` | Seed initial demo tickets & messages if DB is empty |

## API Endpoints

- `GET /api/health` — DB readiness, schema version, state version, uptime, and row counts.
- `GET /api/state` — Synchronized tickets (`High` → `Medium` → `Low`) and channel messages; supports `ETag` / `If-None-Match` (`304 Not Modified`).
- `POST /api/tickets` — Deterministic triage + atomic ticket creation and 7A channel notification (`client_request_id` idempotency).
- `PATCH /api/tickets/<ticket_id>/status` — Update ticket status (`Open`, `In Progress`, `Resolved`).
- `POST /api/messages` — Post a message to `#it-help`, `#network-ops`, `#access-password`, or `#billing-software`.

## Docker Deployment

```powershell
docker build -t enterprise-it-helpdesk .
docker run -p 8000:8000 -v helpdesk_data:/data enterprise-it-helpdesk
```

## Run Integration & Production Tests

```powershell
python -m unittest discover -s tests -v
```
