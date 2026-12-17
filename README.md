# Enterprise IT Helpdesk & Incident Command (Products 7A + 8A)

Enterprise SaaS IT Helpdesk & Incident Command platform uniting **Channels & Messaging (Product 7A)** and **Intelligent Ticket Triage & Priority Queue (Product 8A)** over a single ACID-transactional SQLite database (`helpdesk.db`).

## Key Capabilities

- **Enterprise Authentication & Security**:
  - Account registration (`/signup`), login (`/login`) with Remember Me, logout, and profile management (`/profile`).
  - Passwords hashed using **Argon2id** (`argon2-cffi`); never stored in plaintext.
  - `HttpOnly`, `SameSite=Lax` session cookies with server-side session expiration and per-session `X-CSRF-Token` validation.
  - Single-use, expiring password reset tokens (`/forgot-password` and `/reset-password`) with honest SMTP configuration checks.
- **Role-Based Access Control (RBAC)**:
  - **Admin**: Full access to update ticket statuses (`Open` / `In Progress` / `Resolved`), manage user roles (`Admin` / `Member`), activate/suspend accounts, inspect security audit logs, and run message retention cleanup.
  - **Member**: Submit multilingual IT tickets, collaborate in all incident channels, export channel chat history, and manage own profile & password.
  - *Bootstrap*: The first registered user in a workspace is automatically assigned `Admin` (or set `HELPDESK_ADMIN_EMAIL` to designate an administrator email). No public demo passwords are hardcoded.
- **Product 7A — Channels & Messaging**:
  - Four dedicated channels: `#it-help`, `#network-ops`, `#access-password`, and `#billing-software`.
  - Real-time `@oncall` and `@username` mention highlighting, unread badges, drafts per channel, and persistent history.
  - **90-Day Message Retention & Export**: Messages older than 90 days are automatically purged. Channels display a retention policy banner (with pre-deletion alerts within 14 days of expiry) alongside one-click **Export Chat** downloads in `.json` or `.txt`.
- **Product 8A — Multilingual Ticket Triage Agent**:
  - Deterministic keyword classification across 5 categories (`Password`, `Network`, `Software`, `Billing`, `Other`) and 3 priority levels (`High`, `Medium`, `Low`).
  - Supports **English (`en`)**, **Hindi (`hi`)**, **Kannada (`kn`)**, and **Urdu (`ur`)** via the ticket intake language selector.
  - Atomic shared-DB write publishes formatted ticket alerts (including `@oncall` for High-priority incidents) straight into the corresponding 7A channel.

## Quick Start (Local)

```powershell
pip install -r requirements.txt
python server.py
```

Open `http://127.0.0.1:8000` in your browser.

## Configuration (Environment Variables)

| Variable | Default | Description |
|---|---|---|
| `HELPDESK_HOST` | `127.0.0.1` | Server bind address |
| `HELPDESK_PORT` | `8000` | HTTP listen port |
| `HELPDESK_DB_PATH` | `./helpdesk.db` | SQLite database file path (`/data/helpdesk.db` in Docker) |
| `HELPDESK_LOG_LEVEL` | `INFO` | Python logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `HELPDESK_MAX_BODY_BYTES` | `65536` | Max JSON request payload size in bytes |
| `HELPDESK_RATE_LIMIT_RPM` | `120` | Per-IP write requests per minute (`0` disables) |
| `HELPDESK_SEED_DEMO` | `1` | Seed initial demo tickets & messages if DB is empty |
| `HELPDESK_SESSION_TTL_HOURS` | `24` | Standard login session duration in hours |
| `HELPDESK_REMEMBER_TTL_DAYS` | `30` | Remember-Me session duration in days |
| `HELPDESK_RESET_TOKEN_TTL_MINUTES` | `30` | Password reset token lifetime in minutes |
| `HELPDESK_COOKIE_SECURE` | `auto` | Set `Secure` cookie flag (`auto`, `true`, `false`) |
| `HELPDESK_APP_BASE_URL` | `""` | Public origin used in reset links (e.g. `https://helpdesk.company.com`) |
| `HELPDESK_ADMIN_EMAIL` | `""` | Optional email automatically granted `Admin` upon registration |
| `HELPDESK_MESSAGE_RETENTION_DAYS` | `90` | Automatic message deletion threshold in days |
| `HELPDESK_RETENTION_WARNING_DAYS` | `14` | Pre-deletion warning banner window prior to expiry |

### Email Delivery Configuration (Password Recovery)

If SMTP is not configured, `/api/auth/forgot-password` reports that email delivery is unconfigured rather than pretending an email was sent. Configure all required variables below to enable outgoing reset links:

| Variable | Default | Description |
|---|---|---|
| `HELPDESK_SMTP_HOST` | `""` | SMTP server hostname (required to enable email delivery) |
| `HELPDESK_SMTP_PORT` | `587` | SMTP server port |
| `HELPDESK_SMTP_FROM` | `""` | Sender email address (required to enable email delivery) |
| `HELPDESK_SMTP_USER` | `""` | Optional SMTP authentication username |
| `HELPDESK_SMTP_PASSWORD` | `""` | Optional SMTP authentication password |
| `HELPDESK_SMTP_USE_TLS` | `1` | Enable STARTTLS (`1` / `0`) |

## API Endpoints

- `GET /api/health` — DB readiness, schema version (`2`), state version, retention days, uptime, and row counts.
- `GET /api/auth/session` — Current session status (`authenticated`, `user`, `email_configured`, `triage_rules`).
- `POST /api/auth/register` / `POST /api/auth/login` / `POST /api/auth/logout` — Authentication & HTTP-only cookie management.
- `POST /api/auth/forgot-password` / `POST /api/auth/reset-password` — Single-use expiring password recovery flow.
- `GET /api/state` — Authenticated synchronized tickets (`High` → `Medium` → `Low`), channel messages, and retention metadata (`ETag` / `304`).
- `POST /api/tickets` — Multilingual deterministic triage + atomic ticket & 7A channel message creation (`client_request_id` idempotency).
- `PATCH /api/tickets/<ticket_id>/status` — Update ticket status (`Admin` only).
- `POST /api/messages` — Post a channel message (`#it-help`, `#network-ops`, `#access-password`, `#billing-software`).
- `GET /api/channels/<channel_id>/export?format=json|txt` — Export active channel chat history as `.json` or `.txt`.
- `GET /api/profile` / `PATCH /api/profile` / `POST /api/profile/password` — Authenticated self-service profile & password settings.
- `GET /api/admin/users` / `PATCH /api/admin/users/<id>/role` / `PATCH /api/admin/users/<id>/status` / `GET /api/admin/audit` / `POST /api/admin/retention/purge` — `Admin` governance endpoints.

## Docker Deployment & Persistent Storage

The container stores the SQLite database at `/data/helpdesk.db` (`HELPDESK_DB_PATH=/data/helpdesk.db`). Always mount a persistent volume at `/data` so users, sessions, tickets, and messages survive container restarts and upgrades:

```powershell
docker build -t enterprise-it-helpdesk .
docker run -d `
  -p 8000:8000 `
  -v helpdesk_data:/data `
  -e HELPDESK_COOKIE_SECURE=auto `
  enterprise-it-helpdesk
```

## Run Integration & Production Tests

```powershell
python -m unittest discover -s tests -v
```
