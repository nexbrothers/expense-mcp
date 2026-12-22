# Opera expense agent service

The AI side of Opera's expense assistant: LangChain agents that read a bill, prepare a claim and answer questions about expenses, plus the MCP tools they use.

```
Opera web app -> Opera backend -> this service (agents -> MCP tools) -> Opera backend rules and database
```

This service has no database access and no business rules. Permissions, budgets, duplicates and claim creation stay in the Opera backend. A claim is created only when the user confirms it.

Full guide: [docs/PROJECT_OVERVIEW.md](docs/PROJECT_OVERVIEW.md). Quality measurements: [docs/EVALS_OVERVIEW.md](docs/EVALS_OVERVIEW.md).

## Layout

| Path | Purpose |
| --- | --- |
| `server.py` | Starts the service |
| `expense_agent/` | Agents, prompts, models, MCP tools and HTTP routes |
| `tests/` | Unit tests; they need no network, model or database |
| `agent_evals/` | End-to-end quality evaluation |

## Setup

Needs Python 3.11 or newer.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
cp .env.example .env && chmod 600 .env    # set the secret: openssl rand -hex 32
.venv/bin/python -m pytest
```

For a new database, apply the three files in `opera-backend/src/app/web/opera/expense_agent/migrations/` in order.

## Run the local demo

`.env` must set `profile=dev` and an `OPERA_DB_URL` on this machine; `run-demo.sh` refuses any other database. Bills are kept in `local_bills/` and are not uploaded to S3.

```bash
./run-demo.sh        # this service on 8775, backend on 8001
```

Frontend, in the `opera` folder:

```bash
npx env-cmd -f .env.local env VITE_APP_WEBSITE_URL=https://opera.bscxpress.com npx vite --port 3000
```

The URL override is needed because the local database copy only registers the production web address. Sign in at http://localhost:3000 with the demo login from `.env`.

## Good to know

- The Groq free tier has per-minute and per-day limits. Leave about a minute between uploads, or use a paid tier.
- A bill older than 45 days is rejected, so use a recent one.
- Supporting documents (voucher, conveyance statement, expense summary, ERF form) are not collected; they are listed as pending in the claim remarks.
- The local database is a partial copy without `vendor_branch_mapping`, so manual entry of expense types that need a vendor is not covered by the demo.

## Deploying

Run this service next to the backend with the same `EXPENSE_AGENT_SERVICE_SECRET`. It needs `GROQ_API_KEY` and `OPERA_BACKEND_URL`; the backend needs `EXPENSE_AGENT_MCP_URL`. Leave `EXPENSE_AGENT_LOCAL_STORAGE_DIR` unset so bills go to S3.
