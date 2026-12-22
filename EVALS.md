# How we test the AI expense assistant

## What is an "eval"?

An eval is an exam for the AI. We give it real bills, we already know the correct answers, and we check how many it gets right.

We do this so that we can show results, not just promises.

## How one bill is tested

```mermaid
flowchart TD
    A[1. Upload the bill] --> B[2. AI reads it]
    B --> C[3. We score what the AI read]
    C --> D[4. Missing or wrong details are filled in, as a user would]
    D --> E{5. Do Opera's rules allow it?}
    E -- Yes --> F[6. Claim is created]
    E -- No --> G[Claim is refused, with the reason]
    F --> H[7. We check the saved claim]
    H --> I[8. Upload the same bill again: it should be blocked]
```

The answers come from an **answer sheet** that we prepare by looking at each bill. The score in step 3 is taken **before** anything is filled in.

## What we check

| Check | Question |
|---|---|
| Amount | Did the AI read the right total? |
| Date | Did it read the right bill date? |
| Bill number | Did it read it, or leave it empty when there is none? |
| Expense type | Did it pick the right type, such as water or housekeeping? |
| 45-day rule | Are old bills stopped? |
| Saved claim | Does the claim match the bill, with the bill attached? |
| Duplicate | Is the same bill stopped the second time? |

## Our latest results

10 real bills, tested on a test system.

| Result | Value |
|---|---|
| Bills that completed the test | 6 |
| Bills not tested (the AI service was too busy) | 4 |
| Details the AI read correctly on its own | 29 of 33 (87%) |
| Bills that ended with the right outcome | 6 of 6 |
| Claims created | 3 |
| Claims correctly refused (no budget or no approved vendor) | 3 |

On one of the created claims, the second upload could not be tested because the AI service was busy.

**What the AI got wrong**

- It read the date 07/12 (7 December) as 12 July, so the bill looked too old.
- On two bills it picked the wrong expense type.

In both cases the user can correct it on screen before sending the claim.

## Questions you may ask

**Does the AI make up missing details?**
It is instructed to leave a detail empty when it cannot find it, and Opera then asks the user. It can still misread a detail, so the user checks the screen before sending.

**If a person fills in details, doesn't that make the score look better?**
No. The 87% counts only what the AI read by itself.

**Can the AI approve or pay a claim?**
No. It only prepares the claim. The user presses send, and the claim then goes through the normal approval steps.

**Does it follow our company rules?**
Yes. Budget, approved vendor, bill age and duplicate checks are Opera's rules. The AI cannot skip them.

**What happens if the AI is wrong?**
The user sees every detail before sending and can change it. Approvers still review the claim as they do today.

**Can it catch a duplicate bill?**
It blocks the same file, and the same bill number for the same branch. A new photo of a bill that has no number may not be caught.

**Can it detect a fake bill?**
No. It reads the bill; it does not prove the bill is genuine.

**Does it read handwritten and Indian language bills?**
We tried handwritten, Hindi and Bengali bills. It reads many of them, but shop names, handwritten dates and sideways photos can cause mistakes.

**How long does it take?**
Usually under 30 seconds per bill. In our test some took about 3 minutes because the AI service limited how fast we could send requests.

**What if the AI service is busy or down?**
The user gets a message, and no claim is created. They can try again or fill in the normal form.

**Where do the bills go?**
The bill is stored in cloud storage, and its image is sent to an outside AI service (Groq) to be read.

**Is 87% the accuracy we will get in real use?**
Not necessarily. It comes from a small number of bills. A larger set of different bills is needed for a reliable figure.

## What this test does not cover

- Clicking through the screens (we check these by hand).
- Approval and payment after a claim is created.
- Choosing the correct branch, because the test user has only one.
- Every expense type.

## Next steps

1. Run the 4 bills that were not tested.
2. Test a larger and more varied set of bills.
3. Improve date reading and expense type selection, then test again on new bills.
4. Move to an AI service plan with higher limits before real use.

---

# Part 2: How the evals are built (technical)

## The big picture

```mermaid
sequenceDiagram
    participant E as Eval script
    participant B as Opera backend
    participant M as MCP server
    participant AI as AI models (Groq)
    participant DB as Local database
    E->>B: log in as the demo user
    E->>B: POST /analyze (the bill)
    B->>AI: read the bill (vision model)
    B->>M: tools: context, branch, vendor, validate
    M->>B: run Opera's rules
    E->>B: GET /run (every 2 seconds until finished)
    E->>E: score the first reading
    E->>B: POST /revise (corrections from the answer sheet)
    E->>B: POST /create
    B->>M: create_expense_claim
    M->>B: create through Opera's existing service
    E->>DB: read the saved claim
    E->>B: POST /analyze (same bill again)
```

The evals do not use a copy of the logic. They call the same APIs as the screen, so they test the real system.

## The two tests

| | Reading test (`run.py`) | End-to-end test (`e2e.py`) |
|---|---|---|
| Question it answers | Does the AI read and judge a bill correctly? | Can a bill become a correct claim? |
| Creates claims | No | Yes, in the local database |
| Output | `scorecard.html`, `latest.json` | `*-e2e.html`, `*-e2e.json` |

## Files

All inside `opera-expense-mcp/evals/`.

| File or folder | What it holds |
|---|---|
| `run.py` | Login, upload, scoring, reading scorecard |
| `e2e.py` | Corrections, claim creation, checks, reports |
| `cases.json`, `bills/` | 8 sample bills and their answers |
| `prod/cases10.json`, `prod/bills10/` | 10 production bills and their answers |
| `prod/cases.json`, `prod/bills/` | Earlier production set (vouchers) |
| `results/` | Saved results and report pages |

Bills, answer sheets and results are not saved to Git, because they hold real data.

## The answer sheet

One entry per bill:

```json
{"file": "name of the bill file",
 "title": "shown in the report",
 "amount": 1000,
 "date": "2026-12-07",
 "bill_number": "48",
 "printed": "48",
 "types": ["Admin Expenses"],
 "note": "anything worth telling the reader"}
```

| Field | Meaning |
|---|---|
| `amount`, `date` | What is on the bill |
| `bill_number` | What a user would type |
| `printed` | What is really printed on the bill (`null` if nothing) |
| `types` | Accepted expense types; the first one is used to correct |
| `vendor` | Accepted shop name spellings (sample set only) |
| `no_date` | The bill has no date |
| `not_bill` | The file should be refused because it is not a bill |
| `duplicate_check_hit_rate_limit` | Manual mark: show the duplicate step as skipped |

## Functions in `run.py`

| Function | What it does |
|---|---|
| `login()` | Signs in as the demo user from `.env`, returns a ready session |
| `analyse()` | Uploads a bill; on a rate limit (429) waits 60 seconds, up to 4 tries |
| `_analyse_once()` | Uploads, then checks every 2 seconds (5 minutes at most) |
| `run_all()` | Runs every bill, 20 seconds apart, saves `latest.json` |
| `score()` | Compares the AI's answers with the answer sheet |
| `thumbnail()` | Makes the small bill picture for the report |
| `report()` | Builds `scorecard.html` and prints totals |

## Functions in `e2e.py`

| Function | What it does |
|---|---|
| `test_bill()` | Runs the whole flow for one bill and records each step |
| `corrections()` | Lists what a user would change on screen |
| `revise()` | Sends the corrections |
| `create()` | Asks to create the claim |
| `saved_claim()` | Reads the claim from the local database (read only) |
| `issues()` | Returns the problems Opera's rules found |
| `run_all()` | Runs every bill and saves the results |
| `report()` | Marks skipped bills, then builds the HTML page |
| `short()` | Prints one line per bill in the terminal |
| `first_read()` | Shows the first reading inside the page |

## Core logic

### 1. Scoring the first reading

| Check | Passes when |
|---|---|
| Amount | Within 0.01 of the answer |
| Bill date | Exactly the same date (or empty, if the bill has none) |
| Bill number | Exactly the same (or empty, if none is printed) |
| Shop name | Contains one of the accepted spellings |
| Expense type | Is one of the accepted types |
| 45-day rule | Old bills are blocked and recent bills are not |
| Missing bill number | Opera stops and asks for it |

Accuracy = checks passed ÷ all checks.

### 2. Correcting like a user

```python
if amount differs:        fixes["amount"] = answer
if date differs:          fixes["bill_date"] = answer
if bill number differs:   fixes["bill_number"] = answer   # only if the sheet has one
if type not accepted:     fixes["expense_type"] = first accepted type
```

(Simplified.) If Opera then asks for a line item, the test picks the first one allowed for that type. The test never chooses a vendor or changes a budget.

### 3. Deciding if a refusal is right

A refusal counts as **correct** when either:

- the bill is older than 45 days or has no bill number at all, or
- the only problems are budget or approved vendor.

The test trusts Opera's budget and vendor messages; it does not check them separately.

If a claim is created for a bill that should have been refused, the test **fails**.

### 4. Checking the saved claim

It reads the claim from the database and compares amount, date, bill number and expense type, and confirms a file is attached.

### 5. Checking duplicates

It uploads the same file again. The test passes only if a duplicate is reported **and** creating it is refused.

### 6. Results for a bill

| Result | Meaning |
|---|---|
| Claim created | Every step passed |
| Refused by Opera rules | Correctly stopped |
| Refused: not a bill | The file is not a bill |
| Already claimed on an earlier run | The bill was used before |
| Skipped | The AI rate limit stopped it |
| Failed | A step did not behave as expected |

## What happens inside the system being tested

Code: `opera-backend/src/app/web/opera/expense_agent/`.

| Step | File | What happens |
|---|---|---|
| Receive | `controller/expense_agent_controller.py` | Accepts one PDF, PNG or JPG up to 10 MB |
| Store | `service/expense_agent_service.py` | Saves the file to cloud storage |
| Read | `service/expense_agent_llm.py` | A vision model returns amount, date, number and so on (first 3 pages of a PDF) |
| Think | `service/expense_agent_service.py` | A second model picks tools, at most 8 steps |
| Tools | `opera-expense-mcp/server.py` | MCP tools pass the request to Opera |
| Rules | `service/expense_agent_tools_service.py` | Opera checks the draft |
| Create | `service/expense_agent_tools_service.py` | Checks the rules again, then uses Opera's normal claim service |

**Models used:** `qwen/qwen3.8-27b` reads the bill; `openai/gpt-oss-120b` chooses tools, with `openai/gpt-oss-20b` as backup.

**Rules checked:** suspicious instructions inside the document, role permission, expense type, amount not above the bill total, bill number, bill date within 45 days, branch, line item, vendor, employee, electricity billing cycle, travel trip, duplicate and budget.

**MCP tools:** `get_expense_context`, `search_branches`, `search_vendors`, `validate_expense_claim`, `create_expense_claim`.

## Commands

Run from `opera-expense-mcp/`, with the servers started by `./run-demo.sh`.

```bash
PY=../opera-backend/.python310/bin/python

$PY evals/run.py                    # reading test, 8 sample bills
$PY evals/run.py --report           # rebuild its page, no AI calls
$PY evals/e2e.py                    # end to end, sample bills (creates claims)
$PY evals/e2e.py --prod10           # end to end, 10 production bills (creates claims)
$PY evals/e2e.py --prod10 --report  # rebuild the page, no AI calls
$PY evals/e2e.py --prod10 --short   # short result in the terminal, no AI calls
```

## Adding a new bill

1. Copy the file into the set's bills folder.
2. Add its entry to the answer sheet, checking each value against the bill.
3. Run the test.

## History of results

| Test | Result |
|---|---|
| 8 sample bills, first run | 33 of 46 checks |
| Same bills, after improving the reading instructions | 38 of 46 checks |
| 4 production vouchers, end to end | 4 claims created (vouchers were used, not the bill files) |
| 10 production bills, end to end | 29 of 33 checks; 3 created, 3 refused, 4 skipped |

The improvements were: clearer rules for bill number, shop name, date and sideways photos; line items written in English; choosing the type by what was bought; and rejecting a phone number as a bill number.

## Known limits and common problems

| Problem | Reason or fix |
|---|---|
| "Already claimed" on a second run | The claim exists in the local database |
| Rate limit (429) | The AI plan allows few requests per minute; wait or upgrade |
| Login fails | The backend is not running |
| A recent bill is now blocked | It passed 45 days; the result depends on today's date |
| Different score on another run | AI answers can change |
| Old report replaced | Each run overwrites the saved results; copy them first |
| Full end-to-end run of the 8 sample bills | Not completed yet |

A separate set of tests in `expense-agentic/evals/` checks the earlier reference agent. It does not test Opera.
