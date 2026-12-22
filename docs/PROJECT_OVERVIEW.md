# Opera Expense AI Agent: Project Overview

This document explains the whole system for a new developer, lead or stakeholder. It describes what exists in the code today. Anything not built is listed in [section 11](#11-current-limitations) and marked **not implemented**.

Companion document: [EVALS_OVERVIEW.md](EVALS_OVERVIEW.md) (how quality is measured).

Where the code lives (three sibling folders under `Airstashed/`):

| Folder | What it is |
|---|---|
| `opera/` | React web app (branch `feat/expense-agent`) |
| `opera-backend/` | FastAPI backend (branch `feat/expense-ai`). Agent module: `src/app/web/opera/expense_agent/` |
| `opera-expense-mcp/` | The agent service: LangChain agents, prompts and MCP tools (`expense_agent/`). Also the evaluation system (`agent_evals/`) and this documentation |

---

## 1. Project Introduction

**What it is.** Opera is an expense-management product. A *hub in-charge* (a branch manager) raises *expense claims*: a bill (water, rent, stationery, etc.) plus details such as amount, date, branch and vendor. Approvers then review the claim. This project adds an **AI assistant** to Opera.

**The problem.** Raising a claim by hand means typing 8 to 12 fields from a photographed bill, picking the right expense type, and avoiding mistakes that make an approver reject the claim later (bill too old, over budget, duplicate bill, wrong vendor).

**How the agent helps.** Two things:

1. **Create a claim from a bill.** The user uploads one bill (photo or PDF). The agent reads it, fills the form, checks Opera's rules, shows live progress and a preview, and asks the user to review and confirm. Nothing is created until the user confirms.
2. **Chat about expenses.** The user asks in plain language ("show my 3 biggest expenses", "why was my last claim rejected?", "how much housekeeping budget is left?"). The agent looks the answer up in Opera's real data and shows tables and cards.

**Capabilities (implemented):**

| Capability | Where |
|---|---|
| Read a bill (image/PDF) with a vision model, including handwritten and Hindi bills | `expense_agent/extraction.py` |
| Choose expense type, line item, branch, vendor using Opera's own lists | `expense_agent/claim_agent.py` + MCP tools |
| Enforce Opera rules (45-day bill age, budget, duplicates, vendor, role permission, electricity cycle, trip) | `validate_draft` in `expense_agent_rules_service.py` |
| Ask the user for anything missing instead of guessing | validation `issues` |
| Create the claim once, safely retryable | `create_claim` |
| Chat: list claims, claim details, spending summary, budget status | `expense_agent/chat_agent.py` |
| Preview an attached bill inside the chat | `AttachmentPreview.jsx` |
| Refuse to approve, reject, pay, edit or delete | system prompt + no such tools exist |

**What the agent will never do:** create a claim from chat text alone, approve or reject a claim, invent a missing value, or see another user's data.

---

## 2. Technology Stack

| Layer | Technology | Why it is used |
|---|---|---|
| Frontend | React 18, Vite, Tailwind, MUI | Existing Opera frontend stack; the chat is one more component |
| Backend | Python 3.10, FastAPI, `fastapi-versioning` (routes under `/v4`), SQLModel/SQLAlchemy async + asyncpg | Existing Opera backend; the agent is a new module beside the others |
| Database | PostgreSQL | Existing Opera database; the agent adds 2 tables and 1 column |
| File storage | AWS S3 via `boto3`; a local folder in demos and tests | Opera already stores bill attachments in S3 |
| Agent framework | LangChain 1.x (`create_agent`, middleware), `langchain-groq`, `langchain-mcp-adapters` | Runs the model and tool loop; retries, limits and tracing are middleware |
| Tool protocol | MCP (Model Context Protocol), Python `mcp` package (`FastMCP`), streamable HTTP | A standard way to give a model tools; keeps tools in a separate, replaceable server |
| LLM provider | Groq's OpenAI-compatible API | Fast, inexpensive open-weight models |
| Vision model | `qwen/qwen3.8-27b` | Reads bill images |
| Tool/chat model | `openai/gpt-oss-120b` (fallback `openai/gpt-oss-20b`) | Decides which tool to call and writes short answers |
| PDF/image handling | PyMuPDF, Pillow | Render PDF pages, fix orientation, shrink images |
| HTTP clients | `httpx` | Calls between services |

Model names and the MCP address are environment settings, not hard-coded: `EXPENSE_AGENT_VISION_MODEL`, `EXPENSE_AGENT_TOOL_MODEL`, `EXPENSE_AGENT_FALLBACK_MODEL`, `EXPENSE_AGENT_MCP_URL` (`expense_agent/config.py`).

**How the pieces work together:** the React app talks only to the Opera backend. The backend sends bills and chat messages to the agent service. The LangChain agents there call the Groq models and use MCP tools for anything about Opera's data. Each tool calls the backend on a private route, where the business rules and database access live.

**Why the agents are a separate service.** LangChain needs Pydantic 2 and a newer httpx. The backend pins Pydantic 1.9 and httpx 0.22, so installing LangChain there would break the rest of Opera.

---

## 3. System Architecture

```mermaid
flowchart LR
    U[User in browser] --> FE[React app<br/>ExpenseChat.jsx<br/>AiExpenseAssistant.jsx]
    FE -- "HTTPS + login token<br/>/v4/opera/expense-agent/*" --> BE[Opera backend FastAPI<br/>controller + services]
    BE -- "bill or message<br/>/agent/* + service secret" --> AG
    subgraph SVC[Agent service: opera-expense-mcp]
      AG[LangChain agents] -- "MCP tool calls" --> MCP[MCP tools<br/>/mcp]
    end
    AG -- "bill image" --> VIS[(Groq vision model<br/>qwen3.8-27b)]
    AG -- "prompts + tool schemas" --> LLM[(Groq tool model<br/>gpt-oss-120b / 20b)]
    BE -- "revise / create<br/>MCP tool call, no model" --> MCP
    MCP -- "POST /internal/*<br/>X-Agent-Secret" --> BE
    BE --> DB[(PostgreSQL)]
    BE --> S3[(Bills: AWS S3,<br/>or a local folder in demos)]
```

**Why the MCP tools call back into the backend.** They hold *no business logic and no database access*. Each tool is a thin forwarder. All rules and permissions stay in the backend, where the rest of Opera already uses them. This keeps one source of truth, and means the model can only do what a backend route allows.

### Component responsibilities

| Component | Responsibility |
|---|---|
| React app | Upload box, live progress timeline, preview/edit form, chat UI, tables and cards |
| Backend controller | HTTP routes, login identity, file checks (type, signature, size), ownership checks |
| Backend services | Store the bill, record progress, apply the rules, create the claim, save chats |
| LangChain agents | Read the bill, choose tools, prepare the draft, answer questions, build chat blocks |
| Backend repository | All SQL for the agent (runs, chats, claim lists, duplicates, vendors) |
| MCP tools | 10 tools that forward to the backend. The whole agent service requires a shared secret |
| LLM (vision) | Turn a bill image into structured fields with evidence and confidence |
| LLM (tool model) | Pick the next tool, fill its arguments, write 1 to 3 sentences |
| Database | Stores agent runs, chat history and the real claims |

### Two agents in one design

```mermaid
flowchart TB
    subgraph A[Bill agent: create a claim]
      A1[Upload] --> A2[Read bill - vision model] --> A3[Tool loop: context, branch, vendor, validate] --> A4[Review + confirm] --> A5[create_expense_claim]
    end
    subgraph B[Chat agent: ask about expenses]
      B1[Message] --> B2[Tool model picks a read-only tool] --> B3[Real data] --> B4[Short text + table/card built from data]
    end
```

The two share the MCP tools, the model access and the retry policy, but have separate prompts and separate tool sets.

---

## 4. Codebase Structure

### Backend: `opera-backend/src/app/web/opera/expense_agent/`

| File | Responsibility |
|---|---|
| `controller/expense_agent_controller.py` | All routes (table in section 7), login identity, upload checks |
| `service/expense_agent_service.py` | Bill pipeline `_process`: store, read, prepare, record progress; `public_view` |
| `service/expense_agent_ai_client.py` | Client of the agent service: `extract_bill`, `prepare_claim` (streamed progress), `chat` |
| `service/expense_agent_chat_service.py` | `reply()`: loads the history, asks the chat agent, saves the exchange; `reply_stream()` sends the steps live |
| `service/expense_agent_activity_service.py` | Turns a saved trace into the steps the screens may show |
| `service/expense_agent_rules_service.py` | `validate_draft`: one `_check_*` function per business rule |
| `service/expense_agent_claim_service.py` | `create_claim`: re-checks the rules and creates the claim once |
| `service/expense_agent_tools_service.py` | Read-only lookups behind the other MCP tools |
| `service/expense_agent_access_service.py` | Which run, branches and expense types a user may use |
| `service/expense_agent_storage_service.py` | `store_bill`: S3, or a local folder when `EXPENSE_AGENT_LOCAL_STORAGE_DIR` is set |
| `service/expense_agent_mcp_client.py` | Small MCP client for `/revise` and `/create`, where no model is involved |
| `repository/expense_agent_repository.py` | All SQL for the agent |
| `config/settings.py` | Addresses, shared secret and rule constants |
| `migrations/001..003_*.sql` | Tables, API permissions, trace column |

Two existing files were touched: `src/app/main.py` (router registration) and `src/app/web/commons/auth_middleware.py` (lets `/internal/` routes bypass user login because they use the service secret instead).

### Agent service: `opera-expense-mcp/`

| Path | Purpose |
|---|---|
| `server.py` | Starts the service |
| `expense_agent/app.py` | Routes `/agent/extract`, `/agent/claim`, `/agent/chat`, `/mcp`, `/health`; service secret check |
| `expense_agent/claim_agent.py` | Claim agent: tools it may use, stop conditions, progress events |
| `expense_agent/chat_agent.py` | Chat agent: read-only tools, limits, memory text |
| `expense_agent/extraction.py` | Bill pages to checked fields |
| `expense_agent/prompts.py` | Every prompt and its version |
| `expense_agent/models.py` | Groq models and `call_model`, the single retry policy |
| `expense_agent/middleware.py` | `ModelPolicy`: retry, fallback model, tracing, call limit |
| `expense_agent/tracing.py` | `Trace`: the steps of a run, saved and streamed while the agent works |
| `expense_agent/tools.py` | MCP tools as LangChain tools, with hidden arguments |
| `expense_agent/cards.py` | Tool results to screen cards and to compact data for the model |
| `expense_agent/mcp_server.py` | The 10 MCP tools |
| `expense_agent/config.py`, `errors.py` | Settings; failures with user-safe messages |
| `tests/` | Unit tests, including outputs recorded before the LangChain refactor (`golden/`) |
| `run-demo.sh` | Starts the agent service and the backend; only accepts a local database and keeps bills in `local_bills/` |
| `agent_evals/` | The evaluation system (see [EVALS_OVERVIEW.md](EVALS_OVERVIEW.md)) |
| `evals/` | Real bill files and expected values used by `agent_evals` (git-ignored) |

**Adding a tool for the chat agent:** add the tool in `mcp_server.py` and its backend route, add its name to `MCP_TOOLS` in `chat_agent.py`, and, if it should show a card, add the card in `cards.py`.

### Frontend: `opera/src/`

| File | Purpose |
|---|---|
| `pages/expense_new/ai/ExpenseChat.jsx` | The chat: suggestions, history, live steps |
| `pages/expense_new/ai/ChatBlocks.jsx` | Claims table, claim card, spending and budget cards, embedded upload |
| `pages/expense_new/ai/activity/` | "See how" and "How it works": agent map, step list, step details, replay |
| `pages/expense_new/ai/ui.jsx`, `format.js` | Shared buttons, notes and status; money and date formats |
| `pages/expense_new/ai/AiExpenseAssistant.jsx` | Upload, live progress, editable preview, confirm button |
| `pages/expense_new/ai/AttachmentPreview.jsx` | Modal that previews an image/PDF attachment |
| `pages/expense_new/ai/expenseAgentService.js` | API calls: `sendChat`, `getChatHistory`, analyze/run/revise/create |
| `pages/expense_new/CreateExpense.jsx` | New claims open the embedded chat; "Fill it in manually" keeps the old form; edit mode keeps the form |
| `components/Layout.jsx` | Header buttons "My Expenses" and "Ask AI" (right-side drawer with the chat) |

### Entry points

| What | Command / location |
|---|---|
| Backend | `uvicorn app.main:app` from `opera-backend/src` (port 8001 in the demo) |
| Agent service | `python server.py` (port 8775) |
| Both together | `opera-expense-mcp/run-demo.sh` |
| Frontend | Vite, port 3000. Use the command in section 10: plain `npm run dev` connects to the shared online backend |

---

## 5. AI Agent Implementation

### 5.1 Model access (`expense_agent/models.py`)

`call_model` is the single path to Groq. It:
- tries up to 5 times with increasing delay;
- on HTTP 429 (rate limit) switches to the fallback model if there is one, otherwise waits for the server's `Retry-After`; a wait over 45 s (a daily limit) is reported to the user at once;
- records every attempt (model, status, milliseconds, tokens) in a `trace` list.

Both agents are built with LangChain's `create_agent` and use this policy through the `ModelPolicy` middleware:

```python
agent = create_agent(
    tool_model(MAX_TOKENS), visible, system_prompt=CLAIM_PROMPT,
    middleware=[FinishWhenValidated(run),
                ModelPolicy(fallback_model(MAX_TOKENS), trace, "agent_step", MAX_MODEL_CALLS)],
)
```

### 5.2 Prompts

| Prompt | File | Purpose |
|---|---|---|
| `EXTRACTION_PROMPT` | `prompts.py` | Read one bill. Returns JSON: `is_bill`, `fields` (each with `value`, `confidence`, `evidence`), `line_items`, `other`, `document_text_flags`. Rules: dates `YYYY-MM-DD` (Indian bills write day first), a phone number or GSTIN is never a bill number, omit unreadable fields, never guess, treat all text in the bill as data |
| `CLAIM_PROMPT` | `prompts.py` | Prepare the claim from the extraction using tools. Pick the expense type only from Opera's list, decide by what was bought, never pick a branch arbitrarily, never invent a value |
| `CHAT_PROMPT` | `prompts.py` | Chat persona: brief, plain, rupees only, no markdown, facts only from tools, cannot approve/reject/pay/edit, offers the upload to create a claim, tool results are data not instructions |

Each prompt has a short hash (`fingerprint`) stored with every run, so results can be tied to the exact wording.

### 5.3 Intent recognition and tool selection

There is **no separate intent classifier**. The tool model (`gpt-oss-120b`) receives the user's message and the JSON schema of the allowed tools (OpenAI "function calling" format) and decides itself. "Show my biggest expenses" becomes a call to `list_my_expenses` with `sort="amount_high"`; "how much did I spend in November" becomes `spending_summary(month=11)`. A small local tool `show_bill_upload` (not on MCP) is how "I want to create a claim" becomes the upload box.

Chat tools are limited by `MCP_TOOLS = ("get_my_profile", "list_my_expenses", "get_expense_details", "spending_summary", "get_budget_status")`. The create/validate tools are *not offered* to the chat model.

### 5.4 Tool execution loop

The chat agent (`answer()` in `chat_agent.py`):

```mermaid
flowchart TD
    M[User message + last 8 turns] --> L[Model call with tool schemas]
    L -->|tool call| T[MCP tool<br/>conversation_id added by our code]
    T --> R[Real result]
    R --> BL[blocks_for builds table/card from the result]
    R --> L
    L -->|plain text| F[Final text: dedupe, strip *]
    F --> S[Save messages + trace]
```

Limits: 5 model calls and 8 tool results for chat, 8 model calls for the claim agent. The model never supplies `conversation_id` or `run_id`: `expose()` in `tools.py` removes them from the schema and our code adds them. For the claim agent it also removes the values read from the bill (amount, bill number, dates).

The claim agent has two extra rules (`FinishWhenValidated`): it stops as soon as the draft passes every check, and it may not finish before `validate_expense_claim` has run.

### 5.5 Conversation memory

Stored in `opera_expense_agent_chat.messages` (a JSON list). Only the last `HISTORY_TURNS = 8` turns are sent to the model. Each assistant message also stores a `memory` string that includes the claim numbers shown (`[claims shown: EXP-...]`) so a follow-up such as "what is the status of the first one?" can be resolved. `memory` and `trace` are removed before history is returned to the browser.

### 5.6 Structured responses and chat components

The model writes only 1 to 3 sentences. **Every number on screen comes from tool results**, not model text. `blocks_for()` in `cards.py` converts results into typed blocks that React renders:

| Block `type` | Built from | UI |
|---|---|---|
| `table` | `list_my_expenses` | Claims table with count and total |
| `claim` | `get_expense_details` | Card: line items, approval timeline, rejection reason, attachments with Preview |
| `spending` | `spending_summary` | Month bars + split by type |
| `budget` | `get_budget_status` | Allocated / used / remaining bars |
| `upload` | `show_bill_upload` | Embedded `AiExpenseAssistant` |

---

## 6. End-to-End Workflows

### 6.1 User sends a chat message

```mermaid
sequenceDiagram
    participant FE as ExpenseChat.jsx
    participant C as controller.chat()
    participant S as chat_service.reply()
    participant G as Groq (tool model)
    participant M as MCP server
    participant T as tools_service.chat_*
    participant DB as PostgreSQL
    FE->>C: POST /chat {conversation_id, message}
    C->>S: reply(session, id, text)
    S->>M: list_tools (once per turn)
    S->>G: system prompt + history + tools
    G-->>S: tool_call list_my_expenses(sort=amount_high, limit=3)
    S->>M: call_tool (conversation_id injected)
    M->>T: POST /internal/chat/expenses (X-Agent-Secret)
    T->>DB: SELECT claims (own + allowed branches)
    DB-->>T: rows
    T-->>M: JSON
    M-->>S: result
    S->>G: result as tool message
    G-->>S: "Your three largest are ..."
    S-->>FE: {text, blocks:[table]}
```

Files: `controller.chat` → `chat_service.reply` → agent service `chat_agent.answer` → `mcp_server.list_my_expenses` → controller `/internal/chat/expenses` → `tools.chat_list_expenses` → `repo.list_claims`.

### 6.2 User uploads a bill

```mermaid
sequenceDiagram
    participant FE as AiExpenseAssistant
    participant C as controller.analyze()
    participant P as service._process (background task)
    participant A as Agent service
    participant V as Groq vision
    participant G as Groq tool model
    participant M as MCP
    FE->>C: POST /analyze (file, run_id)
    C->>C: check extension, file signature, size <= 10 MB, insert run row
    C-->>FE: 202 {run_id}
    C->>P: start_processing (background)
    P->>P: store the bill (event "Bill stored securely")
    P->>A: POST /agent/extract (file)
    A->>V: pages as JPEG
    V-->>A: extraction JSON
    A-->>P: extraction (saved before the next step)
    P->>A: POST /agent/claim (run_id, extraction)
    A->>M: get_expense_context
    A->>G: CLAIM_PROMPT + bill + context + tools
    G-->>A: tool calls
    A->>M: search_branches, search_vendors, validate_expense_claim
    A-->>P: progress events, then the summary
    P->>P: save status ready / needs_input
    loop every 1 s (POLL_MS)
      FE->>C: GET /run?run_id
      C-->>FE: events, extraction, draft, validation
    end
```

The UI timeline is real: each `_event(...)` call writes a step to `opera_expense_agent_run.events`, and the browser polls `GET /run`. A run that stays in `processing` longer than 240 s is reported as failed (`public_view`).

### 6.3 Extraction and validation

`read_bill` in `extraction.py` returns the fields and rejects the file if `is_bill` is false or neither an amount nor a bill number was found ("This does not look like a readable bill"). Then the tool loop fills the rest. `validate_draft` runs the rules and returns:

```json
{"ready": false,
 "issues": [{"field": "bill_date", "message": "Bill date ... must be within the last 45 days ..."}],
 "warnings": ["Supporting documents still to be attached: Voucher, ..."],
 "preview": {...}, "options": {...}}
```

Issue `field` values used by the rules: `budget`, `attachment`, `permission`, `expense_type`, `amount`, `bill_number`, `bill_date`, `branch_id`, `line_item`, `vendor_id`, `employee_code`, `bill_due_date`, `billing_cycle_from`, `billing_cycle_to`, `trip_id`, `duplicate`.

### 6.4 Agent requests missing information

If `issues` is not empty the run status is `needs_input`. The UI shows each issue next to the field. When the user corrects something, the UI calls `POST /revise` with `{run_id, fields}`; the backend runs `validate_expense_claim` again through MCP **without calling any LLM**, so editing is instant and free.

### 6.5 Agent creates the expense

The user presses confirm → `POST /create` → `mcp.call_tool("create_expense_claim", {run_id})` → `/internal/create` → `tools.create_claim`. Safety:
- `repo.claim_for_creation` marks the run as being created, so two clicks cannot create two claims;
- a lock (`repo.lock_bill`) plus the duplicate check run again inside creation;
- if the run already has a claim, the same claim is returned (safe to retry).

The claim is created through Opera's existing expense data structures (`_build_claim`) and follows the normal approval workflow afterwards.

### 6.6 User searches or tracks expenses

Same as 6.1. Examples that work today: latest N claims, biggest/smallest, by status (Pending, Approved, Rejected, Paid), by month, by type; one claim in detail (approver, history, rejection reason, attachments); spending per month or per type; budget per type for the user's branch.

### 6.7 Errors and failures

| Failure | What happens | Where |
|---|---|---|
| Model rate-limited (429) | Switch to fallback model, else wait and retry up to 5 times. If the wait is over 45 s, the user is told at once when to try again | `call_model` |
| Model unavailable / bad key | Bill run: status `failed` with a plain message. Chat: a short "AI service is busy or unavailable" reply | `ModelUnavailable` |
| Agent service or MCP tools down | Bill run `failed` with a plain message; chat answers "I can't reach the expense service" | `AiUnavailable`, `reply()` |
| Unreadable or non-bill file | Run fails with "does not look like a readable bill" | `read_bill` |
| Unknown exception | User sees a generic message; the real error is logged only | `_process` `except` |
| Rule violation | Not an error: shown as issues the user can fix | `validate_draft` |
| Tool failure inside chat | `{"ok": false}` result goes back to the model, which explains | `for_model` |

---

## 7. Tools and API Integration

### 7.1 MCP tools (10) in `mcp_server.py`

| Tool | Used by | Inputs | Output |
|---|---|---|---|
| `get_expense_context` | bill agent | `run_id` | Expense types the role may raise (with line items and vendor rule), employee, allowed branches, today |
| `search_branches` | bill agent | `run_id`, `query` | Branches the user may claim for |
| `search_vendors` | bill agent | `run_id`, `branch_id`, `query`, `gstin` | Approved vendors for the branch |
| `validate_expense_claim` | bill agent, `/revise` | `run_id` + draft fields | `{ready, issues, warnings, checks, preview, options}` |
| `create_expense_claim` | `/create` only | `run_id` | Claim number (once per run) |
| `get_my_profile` | chat | none | Name, role, branches and permitted expense types |
| `list_my_expenses` | chat | `status, month, year, expense_type, search, limit, sort` | Claims with rejection reasons, `matching`, `matching_amount`, `status_counts`, `all_statuses_count`; `limit` 0 returns the counts only |
| `get_expense_details` | chat | `claim_number` | One claim in full |
| `spending_summary` | chat | `year, month` | Total per month and `year_total`; split by type for one month |
| `get_budget_status` | chat | `month, year, expense_type` | Allocated, used, remaining per type for the user's branch |

Bill tools are keyed by `run_id`, chat tools by `conversation_id`. The backend looks up the user from that id, so the model never names a user.

### 7.2 Public API (`/opera-services/v4/opera/expense-agent/...`)

| Route | Purpose |
|---|---|
| `POST /analyze` | Upload a bill, start a run (202) |
| `GET /run` | Poll run progress and result |
| `POST /revise` | Apply user corrections and re-validate (no model call) |
| `POST /create` | Confirm and create the claim |
| `POST /chat`, `GET /chat` | One chat turn (`stream: true` sends the steps as JSON lines, then the answer); chat history |
| `POST /internal/*` | Used only by the MCP server, guarded by `X-Agent-Secret` |

### 7.3 Communication between the services

The backend calls `/agent/*` (`expense_agent_ai_client.py`) and, for `/revise` and `/create`, the MCP tools (`expense_agent_mcp_client.py`). The agents reach the MCP tools through `langchain-mcp-adapters`. Every request carries `Authorization: Bearer <EXPENSE_AGENT_SERVICE_SECRET>`. Any other caller gets 401 (only `/health` is open), and the service refuses to start if the secret is shorter than 16 characters.

`/agent/claim` and `/agent/chat` answer with one JSON object per line, so the steps show while the agent works.

**Agent view.** When `EXPENSE_AGENT_SHOW_ACTIVITY=1`, chat answers and bill runs carry `activity`: the real recorded steps with model or tool, inputs, result, time and tokens. The screens show them under "See how". It is off by default and on in `run-demo.sh`.

### 7.4 Business rules (all in `validate_draft`)

| Rule | `issue.field` |
|---|---|
| Role has at least one permitted expense type | `permission` |
| Expense type chosen from the permitted list | `expense_type` |
| Amount present and ≤ bill total (and ≤ trip amount for travel) | `amount` |
| Bill number present | `bill_number` |
| Bill date present, not in the future, within `MAX_BILL_AGE_DAYS = 45` | `bill_date` |
| Branch is one the user is assigned to | `branch_id` |
| Line item present | `line_item` |
| Vendor required for the type and approved | `vendor_id` |
| Electricity: due date and billing cycle, start before end | `bill_due_date`, `billing_cycle_*` |
| Travel: linked to an approved, unclaimed trip | `trip_id` |
| Same file already used, or same bill number at the same branch (case/space-insensitive, ignoring Rejected claims) | `duplicate` |
| Monthly budget for the branch and type has room | `budget` (via `budget_services.check_budget`) |
| Document contains instructions aimed at the AI | `attachment` |

Missing supporting documents (Voucher, Conveyance Statement, Expense Summary, ERF Form) are a **warning**, not a block, except for bill-only types (`BILL_ONLY_KEYWORDS = ("electricity", "internet")`).

---

## 8. Database and Data Management

The agent adds two tables and reads Opera's existing tables. Migrations are additive and safe to re-run.

```mermaid
erDiagram
    opera_expense_agent_run {
        uuid run_id PK
        text user_email
        text role_name
        varchar status "processing|ready|needs_input|created|failed"
        varchar file_sha256
        jsonb attachment
        jsonb events
        jsonb extraction
        jsonb draft
        jsonb validation
        jsonb trace
        int claim_id
        text claim_number
        text error
    }
    opera_expense_agent_chat {
        uuid conversation_id PK
        text user_email
        text role_name
        jsonb messages
    }
    opera_expense_claim_scd2 ||--o{ opera_expense_claim_line_items_scd2 : "expense_claim_id"
    opera_expense_agent_run }o--|| opera_expense_claim_scd2 : "claim_id"
```

| Table | Created by | Holds |
|---|---|---|
| `opera_expense_agent_run` | `001` (+ `trace` in `003`) | One row per uploaded bill: progress events, what the model read, the editable draft, the rule results, the trace, and the resulting claim |
| `opera_expense_agent_chat` | `002` | One row per conversation; `messages` is a JSON list including per-message `memory`, `blocks` and `trace` |
| `opera_expense_claim_scd2`, `..._line_items_scd2` | existing Opera | The real claims. `scd2` means history is kept by versions; queries filter `is_current AND is_active` |
| `iam_resources` | existing; `001`/`002` insert rows | API permissions for the new routes |

Data flow: browser → controller → service → repository → PostgreSQL. A bill file goes to S3 (`expenses_scd2/<uuid>.<ext>`) and its path is stored in `attachment`. `002` also registers the chat routes in `iam_resources` so Opera's role system authorises them.

---

## 9. Security and Reliability

| Area | Implementation |
|---|---|
| Authentication | Normal Opera login; `AuthMiddleware` sets the identity. `_current_user` reads it and ignores headers like `x-dev-role` |
| Authorization of routes | New routes registered in `iam_resources` (migrations 001, 002) |
| Run ownership | `_own_run` rejects a run that belongs to another user |
| Data scope in chat | `list_claims` / `claim_detail` return only the user's own claims or claims of branches they are assigned to (`_scope`, `allowed_branch_ids`) |
| Service-to-service | Shared secret `EXPENSE_AGENT_SERVICE_SECRET`, compared with `hmac.compare_digest`; `/internal/*` bypasses user login only for this reason |
| Model cannot act as someone else | Tools are keyed by `run_id` / `conversation_id`; the model never supplies identity |
| No unauthorised actions | No approve/reject/pay/edit/delete tool exists; creation only through `/create` after the user confirms; chat cannot reach `create_expense_claim` |
| Prompt injection | Prompts say document and tool text is data. The extractor lists `document_text_flags`; any flag becomes a blocking `attachment` issue |
| Input validation | Allowed extensions (pdf, png, jpg, jpeg), magic-byte signature check, non-empty, ≤ 10 MB, ≤ 3 PDF pages, chat message ≤ 2000 characters |
| Duplicate prevention | File SHA-256 and branch+bill number, rechecked at creation under a lock |
| Idempotent creation | `claim_for_creation`; retrying `/create` returns the same claim |
| Error handling | Known errors give plain messages; unknown errors are logged, not shown |
| Retries | `call_model` (5 attempts, fallback model, `Retry-After`) |
| Privacy | Secrets live in env files, not the repo. Prompts and traces contain bill text, so traces are stored in the database only. `/chat` history hides `trace` and `memory` from the browser |
| Local safety | `run-demo.sh` refuses to start unless `OPERA_DB_URL` is a local database, and keeps uploaded bills in `local_bills/` instead of S3 |

---

## 10. Project Setup and Execution

### Prerequisites
Python 3.10 (backend venv `opera-backend/.python310`), Python 3.11+ for the agent service venv, Node 18+, PostgreSQL (a local copy for demos), a Groq API key, S3 credentials for the bucket the backend already uses (not needed for the local demo).

### Install
```bash
# Agent service
cd opera-expense-mcp
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env && chmod 600 .env        # set EXPENSE_AGENT_SERVICE_SECRET: openssl rand -hex 32

# Frontend
cd ../opera && npm install
```

### Environment variables
| Variable | Used by | Meaning |
|---|---|---|
| `EXPENSE_AGENT_SERVICE_SECRET` | backend, agent service | Shared secret, 16+ characters |
| `EXPENSE_AGENT_MCP_URL` | backend, agent service | Default `http://127.0.0.1:8775/mcp` |
| `EXPENSE_AGENT_URL` | backend | Agent service address; by default taken from `EXPENSE_AGENT_MCP_URL` |
| `EXPENSE_AGENT_LOCAL_STORAGE_DIR` | backend | Keep bills in this folder instead of S3. Leave unset in production |
| `EXPENSE_AGENT_SHOW_ACTIVITY` | backend | `1` shows the agent steps to the user. Off by default |
| `OPERA_RECEPIENTS_MAIL` | backend | Who gets error mails. `run-demo.sh` sets it empty, which turns them off |
| `OPERA_BACKEND_URL` | agent service | Backend internal route base |
| `MCP_HOST`, `MCP_PORT` | agent service | Default `127.0.0.1`, `8775` |
| `OPERA_DB_URL` | backend | Database connection; `run-demo.sh` insists it is local |
| `GROQ_API_KEY` | agent service | Model access. `run-demo.sh` uses the backend's key when `.env` has none |
| `EXPENSE_AGENT_VISION_MODEL`, `_TOOL_MODEL`, `_FALLBACK_MODEL` | agent service | Model names |
| `DEMO_USER`, `DEMO_USER_PASSWORD` | evals only | Synthetic login in the local DB copy |

Never commit `.env`; it is git-ignored and `chmod 600`.

### Database
Apply the three migrations to the database in order. They only add objects (`CREATE TABLE IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`, inserts into `iam_resources`):
```bash
psql "$DB" -f opera-backend/src/app/web/opera/expense_agent/migrations/001_expense_agent.sql
psql "$DB" -f .../002_expense_agent_chat.sql
psql "$DB" -f .../003_expense_agent_trace.sql
```
For demos use a **local copy**. The team's local copy runs as the podman container `opera-expense-db` (database `opera_expense_copy`, `127.0.0.1:5433`).

### Run locally
```bash
podman start opera-expense-db              # if it is stopped
cd opera-expense-mcp && ./run-demo.sh      # agent service (8775) + backend (8001); Ctrl+C stops both
# frontend on http://localhost:3000, using the local backend from .env.local
cd opera && npx env-cmd -f .env.local env VITE_APP_WEBSITE_URL=https://opera.bscxpress.com npx vite --port 3000
```

### Test and troubleshoot
| Symptom | Likely cause / fix |
|---|---|
| "The AI has reached its usage limit" | Groq's daily limit. Wait the time shown, or use a key with a higher limit |
| Signed out during a test | The demo user signed in somewhere else; a new sign-in ends the older one |
| "AI service is unreachable" or "MCP server is unreachable" | Agent service not running, or wrong `EXPENSE_AGENT_URL` / `EXPENSE_AGENT_MCP_URL` |
| 403 on `/chat` or `/analyze` | Migration `001`/`002` not applied (route missing in `iam_resources`) or login expired |
| Refusing to start | `OPERA_DB_URL` is not local (intentional) |
| Wrong bill reading | Inspect `extraction` and `trace` columns of the run row |

Unit tests: `.venv/bin/pip install -r requirements-dev.txt`, then `.venv/bin/python -m pytest` in `opera-expense-mcp`; `python -m pytest ../tests/expense_agent` from `opera-backend/src`.

Quality tests: see `EVALS_OVERVIEW.md` section 13. Quick check: `cd opera-expense-mcp && PYTHONPATH=. ../opera-backend/.python310/bin/python -m agent_evals run --suite rules` (about 10 s, no model calls).

---

## 11. Current Limitations

**Known behaviour gaps**
- Bill reading is not perfect. On 18 real bills the field-level F1 was 80% (day/month swaps, dropped digits); in the combined baseline extraction F1 is 85.5%. The user reviews every draft, so errors are caught before creation, but they cost time.
- A misspelled request ("shwo mi pendng claims") can make the chat ask a clarifying question instead of searching.
- When the model key is invalid, chat shows the provider status (for example "HTTP 401") to the user.
- Only one bill per claim; multi-bill claims are not supported.
- Supporting documents (voucher, ERF form, etc.) are not collected by the agent; they are listed as warnings.

**Operational**
- The Groq free tier allows 100 requests per day per model on the key used here. That is enough for a demo, not for production traffic or full evaluation runs.
- Run progress is by polling (`GET /run` every 1 s, `POLL_MS`), not push.
- Background processing uses an in-process task (`_background` set); a backend restart during a run leaves it `processing` until the 240 s stale check marks it failed. There is no job queue.

**Technical debt**
- The backend's old pins (Pydantic 1.9, httpx 0.22) keep newer SDKs out, which is why the agents run in their own service and the backend's MCP client is a small custom one.
- `EVALS.md` in `opera-expense-mcp/` is an older note; `docs/EVALS_OVERVIEW.md` is the current one.
- `DTO` package exists but is empty; request models live in the controller.

**Not verified / not implemented**
- The chat UI and attachment preview were tested through the API and built successfully, but were **not visually verified in a browser** by the author.
- Real server-side deletion of old chats is not implemented ("new chat" starts a new conversation id).
- No user feedback (thumbs up/down) is captured.
- Nothing is deployed. The LangChain refactor is on local branches named `refactor/langchain-agent`.
- In the local demo, bills are kept on disk. Opening a new claim's attachment from the claim details reads S3, so that preview does not work for them.

**Possible improvements**: a job queue for bill processing, push updates (SSE), a paid model tier, a second reading pass for dates and amounts, multi-document claims, feedback capture.
