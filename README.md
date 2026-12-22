# opera-expense-mcp

MCP server behind Opera's "Create from a bill with AI" flow.

```
Opera frontend -> Opera backend (/opera/expense-agent) -> AI agent -> this MCP server -> backend internal routes
```

The server holds no business logic and no database access. Each tool forwards to the Opera backend, which applies the existing role, branch, budget, vendor and duplicate rules and creates the claim through the existing expense service.

## Tools

| Tool | Purpose |
| --- | --- |
| `get_expense_context` | Role, permitted expense types, branches, employee for this run |
| `search_branches` | Branches the user may raise claims for |
| `search_vendors` | Approved, active vendors |
| `validate_expense_claim` | Run every rule against a draft and return the claim preview |
| `create_expense_claim` | Create the claim, at most once per run |

Both directions use the shared secret `EXPENSE_AGENT_SERVICE_SECRET` (16 characters or more). The server refuses to start without it.

## Setup

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env && chmod 600 .env    # set the secret: openssl rand -hex 32
```

The backend also needs its usual settings, including `GROQ_API_KEY` and S3 credentials, and the `opera-backend` folder next to this one (or `OPERA_BACKEND_DIR`).

For a database that has not had it yet, run `opera-backend/src/app/web/opera/expense_agent/migrations/001_expense_agent.sql`. It adds one table and the permission rows for the four user-facing endpoints.

## Run the local demo

`.env` must set `profile=dev` and `OPERA_DB_URL` pointing to a database on this machine. `run-demo.sh` refuses any other address, because the backend's own env files point at the shared database.

```bash
./run-demo.sh                         # MCP server on 8775, backend on 8001
```

Frontend, in the `opera` folder:

```bash
npx env-cmd -f .env.local env VITE_APP_WEBSITE_URL=https://opera.bscxpress.com npx vite --port 3000
```

The URL override is needed because the local database copy only registers the production web address.

Sign in at http://localhost:3000 with `DEMO_USER` / `DEMO_USER_PASSWORD` from `.env`, open Expense > Claim New > + Expense > **Create from a bill with AI**, and upload one PDF, PNG or JPG (10 MB at most).

## Demo notes

- The Groq free tier allows 8000 tokens a minute per model. Leave about a minute between uploads, or use a paid tier.
- Uploaded bills are stored in the S3 bucket configured for the backend (dev bucket in the local demo).
- A bill older than 45 days is rejected, so use a recently dated one.
- Supporting documents (voucher, conveyance statement, expense summary, ERF form) are not collected by the AI flow. Where they apply, they are listed as pending in the claim remarks.
- The local database is a partial copy. It has no `vendor_branch_mapping` table, so manual entry of expense types that need a vendor is not covered by the local demo.
