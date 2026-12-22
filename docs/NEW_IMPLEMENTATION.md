# Opera Expense Assistant: How the New Version Works

This document explains the new version of the expense assistant: what it does, which project does what, and what happens step by step. You do not need to know the project beforehand.

More detail is in [PROJECT_OVERVIEW.md](PROJECT_OVERVIEW.md) (technical reference) and [EVALS_OVERVIEW.md](EVALS_OVERVIEW.md) (testing the AI).

**Status (22 December 2026):** runs on a local demo setup with a local copy of the database. The code is not committed or deployed to production yet.

---

## 1. What it does

Employees can do two things:

1. **Create an expense from a bill.** Upload a photo or PDF. The AI reads it and fills in the claim. The employee checks it and sends it for approval.
2. **Ask about their expenses in chat.** For example "Which claims were rejected and why?" or "What budget is left this month?"

The most important rule: **the AI prepares, the person decides.** A claim is created only after the user clicks "Send claim for approval".

---

## 2. What changed from the first version

| Before | Now |
|---|---|
| AI code was mixed into the Opera backend | All AI code is in its own service, built with LangChain |
| Business rules were in one large function | Each rule has its own small function |
| The chat showed only the final answer | Steps appear live, and "See how" shows how each answer was made |
| Some chat totals were worked out by the AI | Counts and yearly totals come from the backend |
| When the daily AI limit was reached, the user waited for minutes | The user is told at once when to try again |
| Demo bills were uploaded to S3 | Demo bills stay in a local folder |
| Older chat and upload design | New, simpler design for the chat, cards and bill screens |

The business rules themselves did not change. The old and new rules were compared on 12,000 generated claims, with no differences.

---

## 3. The projects

| Project | Role | In simple words |
|---|---|---|
| `opera` | Frontend (React) | The screens the user sees |
| `opera-backend` | Backend (FastAPI) | Checks login and rules, and saves data |
| `opera-expense-mcp` | AI service (LangChain, MCP) | Reads bills, prepares claims, answers questions |
| PostgreSQL | Database | Stores claims, chats and bill runs |

`opera-expense-mcp` began as only the MCP tools. It now holds the AI agents as well, so think of it as the **AI service**. The AI is separate from the backend because LangChain needs newer library versions than the backend uses.

```mermaid
flowchart LR
    U[User] --> FE[Frontend<br/>opera]
    FE --> BE[Backend<br/>opera-backend]
    BE --> AI[AI agents<br/>opera-expense-mcp]
    AI --> LLM[AI models<br/>on Groq]
    AI --> MCP[MCP tools<br/>opera-expense-mcp]
    MCP --> BE
    BE --> DB[(PostgreSQL)]
```

**The AI never connects to the database.** When it needs data it uses a tool, and the tool asks the backend.

---

## 4. The AI agents and models

| Agent | Job | What it cannot do |
|---|---|---|
| **Bill reader** | Reads the amount, date, bill number, shop and more from the bill, and says how sure it is about each | Choose the expense type, or use any tools. What it cannot read is left blank for the user |
| **Claim agent** | Chooses the expense type, branch and vendor, then has the rules checked | Change the amount, date or bill number, or create a claim |
| **Chat agent** | Looks up data and writes a short answer | Create, approve, reject or pay a claim |

| Model (on Groq) | Used for |
|---|---|
| `qwen/qwen3.8-27b` | Reading bills |
| `openai/gpt-oss-120b` | Claim agent and chat agent |
| `openai/gpt-oss-20b` | Backup when the main model is busy |

The instructions (system prompts) for all three are in `opera-expense-mcp/expense_agent/prompts.py`.

---

## 5. The MCP tools

MCP is a standard way to give tools to AI. Each tool here is a small messenger: it passes a request to the backend and brings the result back.

| Tool | What it does | Used by |
|---|---|---|
| `get_expense_context` | Gets the user's role, expense types and branches | Claim preparation |
| `search_branches` | Finds the branch | Claim agent |
| `search_vendors` | Finds an approved vendor | Claim agent |
| `validate_expense_claim` | Checks the claim against Opera's rules | Claim agent, and when the user corrects a detail |
| `create_expense_claim` | Creates the claim | Only the user's confirm button, never the AI |
| `get_my_profile` | Gets the user's name, role and branches | Chat agent |
| `list_my_expenses` | Lists claims, with exact counts and rejection reasons | Chat agent |
| `get_expense_details` | Gets one claim with its approval history | Chat agent |
| `spending_summary` | Adds up spending per month and type | Chat agent |
| `get_budget_status` | Gets the budget given, used and left | Chat agent |

The chat agent also has `show_bill_upload`, which opens the upload box in the chat. It is not an MCP tool because it needs no data.

---

## 6. Creating an expense, step by step

**Part 1: the AI prepares the claim**

1. The user uploads a bill (one PDF, PNG or JPG, up to 10 MB).
2. The backend stores the file and sends it to the AI service.
3. The bill reader reads the details.
4. The claim agent chooses the expense type, branch and vendor.
5. The backend checks the claim against the rules.
6. The user sees the filled claim, or what needs fixing.

**Part 2: the user confirms (no AI)**

7. The user clicks "Send claim for approval".
8. The backend checks the rules again, because the budget may have changed since.
9. The backend saves the claim and returns the claim number.

```mermaid
sequenceDiagram
    actor U as User
    participant FE as Frontend
    participant BE as Backend
    participant AI as AI service
    participant DB as Database
    U->>FE: Upload bill
    FE->>BE: POST /analyze
    BE->>AI: Read the bill
    AI-->>BE: Amount, date, bill number, shop
    BE->>AI: Prepare the claim
    AI->>BE: Tools: context, search, validate
    BE->>DB: Read rules, budget, vendors
    AI-->>BE: Claim prepared
    FE->>BE: GET /run (every second)
    BE-->>FE: Progress, then the filled claim
    U->>FE: Send claim for approval
    FE->>BE: POST /create
    BE->>AI: MCP tool create_expense_claim (no AI model)
    AI->>BE: Create the claim
    BE->>DB: Check again and save
    BE-->>FE: Claim number
```

**If a detail is missing** or a rule fails, the claim is not sent. The user sees what is wrong, corrects it, and the rules are checked again without using the AI. Values the AI was unsure about are marked "Please check", and the user must confirm them.

**Rules checked by the backend**

- The user may claim this expense type, at this branch
- The amount is present and not more than the bill
- The bill number is present and the bill has not been claimed before
- The bill is not older than 45 days or dated in the future
- There is enough budget left
- An approved vendor is chosen, when the expense type needs one
- Electricity bills have a due date and billing period
- Travel claims are linked to an approved trip

---

## 7. Asking a question in chat, step by step

Example: "Which claims were rejected and why?"

1. The frontend sends the question to the backend.
2. The backend adds the recent conversation and sends it to the chat agent.
3. The AI model decides which tool it needs, here `list_my_expenses`.
4. The tool asks the backend, which reads only the claims this user may see.
5. The AI model writes a short answer from the real result.
6. The frontend shows the answer, plus a table or card built directly from the tool result.

The AI writes only the short text. **Tables, cards and totals come from Opera's data.** The text can still be worded badly, so the table or card is the one to trust.

---

## 8. Seeing how an answer was made

- **While waiting:** the steps appear live in the chat, such as "Checked the budget".
- **After an answer:** "See how" opens a map of the parts involved and a list of every step.
- **For each step:** click it to see the model or tool, what was asked, what came back and how long it took. "Replay" plays the steps again.
- **For bills:** the same view is available for how a claim was prepared.
- **"How it works"** at the top of the chat explains the agents without needing a question.

These are the real recorded steps, not an animation made up for the demo. The view is on in the local demo and **off by default in production** (`EXPENSE_AGENT_SHOW_ACTIVITY`).

---

## 9. Where to find things

**Frontend:** `opera/src/pages/expense_new/ai/`

| Looking for | File |
|---|---|
| Chat screen | `ExpenseChat.jsx` |
| Tables and cards in the chat | `ChatBlocks.jsx` |
| Bill upload, review and confirm | `AiExpenseAssistant.jsx` |
| "See how" and "How it works" | `activity/` |
| Calls to the backend | `expenseAgentService.js` |

**Backend:** `opera-backend/src/app/web/opera/expense_agent/`

| Looking for | File |
|---|---|
| APIs | `controller/expense_agent_controller.py` |
| Bill processing | `service/expense_agent_service.py` |
| Chat | `service/expense_agent_chat_service.py` |
| Business rules | `service/expense_agent_rules_service.py` |
| Creating the claim | `service/expense_agent_claim_service.py` |
| Database queries | `repository/expense_agent_repository.py` |
| Database connection | `opera-backend/src/app/web/db.py` |

**AI service:** `opera-expense-mcp/expense_agent/`

| Looking for | File |
|---|---|
| System prompts | `prompts.py` |
| Connection to the AI models | `models.py` |
| Bill reader | `extraction.py` |
| Claim agent | `claim_agent.py` |
| Chat agent | `chat_agent.py` |
| MCP tools | `mcp_server.py` |
| Internal APIs | `app.py` |

---

## 10. APIs and database

**APIs the frontend uses** (all under `/opera-services/v4/opera/expense-agent`)

| API | Purpose |
|---|---|
| `POST /analyze` | Upload a bill |
| `GET /run` | Get progress and the filled claim |
| `POST /revise` | Save corrections and check again |
| `POST /create` | Create the claim |
| `POST /chat` | Ask a question |
| `GET /chat` | Load the chat history |

**Tables added for the assistant**

| Table | Stores |
|---|---|
| `opera_expense_agent_run` | Each uploaded bill: what was read, the claim, the check results, the steps and the status |
| `opera_expense_agent_chat` | Each conversation, with the steps behind the answers |

Finished claims go into Opera's existing claim tables through its existing claim code, so the normal approval process continues as before.

---

## 11. Safety

- **The AI cannot create a claim.** It is never given that tool.
- **The AI cannot choose whose data it sees.** The backend works out the user from the login.
- **A bill cannot be claimed twice.** This is checked when preparing and again when saving.
- **The AI service needs a secret key**, so other programs cannot call it.
- **The demo is kept local.** `run-demo.sh` starts only with a database on this computer, keeps bills in `local_bills/`, and turns off Opera's error emails. Other Opera emails, such as those from approvals, are not turned off.

---

## 12. Running it locally

```bash
podman start opera-expense-db                              # database, if it is stopped
cd ~/Airstashed/opera-expense-mcp && ./run-demo.sh         # AI service and backend

# Frontend, in a second terminal
cd ~/Airstashed/opera
npx env-cmd -f .env.local env VITE_APP_WEBSITE_URL=https://opera.bscxpress.com npx vite --port 3000
```

**Do not use plain `npm run dev` for the demo.** It connects to the shared online backend (`.env.development`), not to this computer. The command above uses the local backend from `.env.local`; the website address in it is only a label the login needs.

Then open http://localhost:3000, sign in with the demo user and click **Ask AI**.

| Part | Port |
|---|---|
| Frontend | 3000 |
| Backend | 8001 |
| AI service | 8775 |
| Database | 5433 |

| Problem | Reason |
|---|---|
| "The AI has reached its usage limit" | Groq's free plan allows 100 requests per model per day. Wait the time shown, or use a paid plan |
| Signed out suddenly | The demo user signed in somewhere else. Only one sign-in works at a time |
| "Refusing to start" | The database address is not on this computer. This is on purpose |

---

## 13. Test results

| Check | Latest result |
|---|---|
| AI service unit tests | 80 passed |
| Backend tests for the assistant | 12 passed |
| Business rule evals | 22 of 22 passed |
| Frontend build | Passed |
| New screens | Checked in a real browser. The bill screens used saved bill runs |

**Not checked yet on the final version**

- The full chat and security evals. The last full run passed 27 of 31, before later fixes
- The 18 real bills. The earlier version passed 11 of 18
- One new bill uploaded in the browser from start to finish

---

## 14. Known limits

- Bill reading is not perfect, especially for handwriting. That is why the user checks every claim.
- One bill per claim.
- Other documents, such as the voucher or ERF form, are not collected. The user sees a reminder.
- The free Groq plan is enough for a small demo, not for real daily use.
- If the backend restarts while a bill is being read, the user has to upload it again.
- A badly misspelled question may get a question back instead of an answer.

---

## 15. Words used here

| Word | Meaning |
|---|---|
| **LLM / AI model** | The AI that reads and writes text or images |
| **Agent** | An AI model with instructions and tools, working towards one job |
| **Tool** | An action the agent is allowed to take, such as looking up claims |
| **MCP** | The standard way the tools are offered to the agent |
| **LangChain** | The library used to build the agents |
| **System prompt** | The instructions given to an agent |
| **Evals** | Tests that check how well the AI does its job |
