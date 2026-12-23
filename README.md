# Bug Triage Agent

This project is a LangGraph and Gemini workflow that turns messy bug descriptions into structured reports and routes them to the right team. It rejects non-bug inputs, asks for human review when a report is too vague, and falls back to a backup model when the primary model fails.

## Live Demo

Try it here: https://hasan4347-bug-triage-agent.hf.space

It runs on a free Hugging Face Space, so the first visit after a quiet period can be slow to wake up, and it has a daily cap of 60 requests.

![A finished report on the live demo](docs/screenshot.png)

## Features

- Checks whether the input is a software bug report and rejects greetings or general questions with a friendly message.
- Extracts a structured report with title, steps to reproduce, expected and actual result, environment, severity, priority, one-sentence reasons for both ratings, and a list of missing information.
- Is instructed never to invent details. Anything the reporter did not say is listed as missing information instead.
- Suggests a target team (`frontend`, `backend`, `database`, or `unclear`).
- Flags `unclear` reports for human review instead of guessing.
- Saves completed reports to `reports.jsonl` locally, with saving turned off on the public demo via `SAVE_REPORTS`.
- Uses a primary model with a backup model through LangChain's `with_fallbacks` on every AI step.

## How It Works

The workflow is a state graph built with LangGraph. Each node reads from and updates a shared dictionary (`TriageState`) as the request moves through classification, extraction, routing, and optional saving.

```mermaid
flowchart TD
    A[Bug description] --> B{check_input: is this a bug report?}
    B -->|no| C[reject: friendly message]
    B -->|yes| D[analyze_bug: structured report]
    D --> E{assign_team}
    E -->|unclear| F[flag_unclear: needs human review]
    E -->|frontend, backend or database| G[save_report]
    F --> G
    G --> H[Report shown]
```

1. `check_input`: Calls Gemini to decide if the input describes a software problem.
2. `reject`: Returns a short message asking the user to describe a bug, then ends the graph.
3. `analyze_bug`: Extracts the structured `BugReport` fields and lists any missing details.
4. `assign_team`: Routes the report to `frontend`, `backend`, `database`, or `unclear` with a short reason.
5. `flag_unclear`: Adds a review note when the team is `unclear` so a person can inspect it.
6. `save_report`: Appends the report and routing metadata to `reports.jsonl` unless `SAVE_REPORTS` is `"false"`.

## Example

Input:

```text
On Windows 11, Chrome 120, I open the settings page, change my email, and click Save. The page freezes for 10 seconds and then shows a blank white screen. I expected a Saved message.
```

Output from a real run:

```text
Title: Settings page freezes and turns white after saving email change
Severity: high (The entire settings page becomes unusable and shows a blank white screen upon saving.)
Priority: unknown (There is no business context or user impact details provided in the report to determine urgency.)
Environment: Windows 11, Chrome 120
Steps to reproduce:
  1. Open the settings page
  2. Change email
  3. Click Save
Expected result: A Saved message.
Actual result: The page freezes for 10 seconds and then shows a blank white screen.
Missing info:
  - App version
  - Whether it happens every time
  - Whether the email change is actually saved in the backend
  - Console logs or error messages
Suggested team: frontend
Reason: The report describes how the settings page freezes and shows a blank white screen in the browser.
```

## Severity vs Priority: Worked Examples

Severity measures how badly a bug breaks the product (crashes, data loss, or wrong money amounts).
Priority measures how soon it should be fixed based on who is affected, whether a workaround exists, and any deadline.

Priority here is the agent's estimate from the bug text alone; on a real team, the product owner makes the final call.

| Bug | Severity | Priority | Why |
| --- | --- | --- | --- |
| [Admin order export crashes with 500 error](sample_bugs/01_high_sev_low_prio.txt) | high (4/5), medium (1/5) | low (5/5) | A workaround exists where users can uncheck the Gift Note column before exporting, and it affects only the internal finance quarterly export tool. |
| [Misspelled company name and wrong trust badge on payment page](sample_bugs/02_low_sev_high_prio.txt) | low (5/5) | urgent (5/5) | It must be fixed immediately because a major Black Friday campaign launches tomorrow morning and all checkout users will see the error. |
| [Credit card charged twice on slow Place Order click](sample_bugs/03_high_sev_high_prio.txt) | high (4/5), critical (1/5) | urgent (5/5) | It is happening in live production with multiple support tickets already received today and no workaround. |
| [Print Receipt tooltip clipped on 1280px Safari](sample_bugs/04_low_sev_low_prio.txt) | low (5/5) | low (5/5) | It only affects a specific viewport width in a single browser and has a minor visual impact with no deadline or data loss mentioned. |
| [Promo code fails when pasted with trailing space](sample_bugs/05_ambiguous.txt) | medium (5/5) | high (5/5) | It affects shoppers copying codes from promotional emails leading to support contacts and cart abandonment. |

The first two examples show why severity and priority are tracked separately. In the admin export bug, an internal reporting tool crashes with an HTTP 500 error—so severity is `high` in 4 of 5 runs (and `medium` in 1)—while finance can work around it by unchecking one column, keeping priority `low` in all 5 runs. In the payment page typo bug, checkout works normally so severity is `low` in all 5 runs, yet a misspelled company name and expired trust badge before a Black Friday launch makes priority `urgent` in all 5 runs.

The fifth bug (trailing space in a promo code) is ambiguous because reasonable people can disagree on both ratings: users can easily delete the space as a workaround, yet support sees shoppers abandoning carts over it.

These five bug reports are sample inputs written for demonstration. To rerun all of them through the agent locally (with `SAVE_REPORTS=false` inside the script so `reports.jsonl` is not modified):

```powershell
python run_samples.py
```

## What I Learned

1. **The schema decides what the model can say.** The model dropped environment details like "Windows 11, Chrome 120" until I added an `environment` field to `BugReport`. Adding an `"unknown"` option to `severity` also stopped vague or rejected inputs like `"hello"` from getting a confident `"low"` severity.
2. **An example in a prompt beats a rule.** My team prompt said "never guess," but it listed "crashes in business logic" under `backend`. Because of that example, vague crashes kept going to `backend`. Removing the example and adding an explicit rule for `unclear` fixed it, and reading the model's `team_reason` showed me why it was happening.
3. **Reliability needs fallbacks and fast defaults.** The main model kept returning 503 errors, so I wrapped every AI step with `with_fallbacks`. I put `gemini-3.5-flash-lite` (30s timeout) first and `gemini-3.8-flash` (60s timeout) as the backup, which cut a warm request on the live demo from about 100 seconds to about 16 seconds.
4. **Testing non-deterministic output.** One passing run proves very little with an LLM. I wrote `eval_routing.py` to repeat each case, count passes, and separate wrong answers (`FAIL`) from API errors (`ERROR`).
5. **Hosting rules change.** I originally planned to host on Render, which asked for a payment card, so I moved to Hugging Face Spaces. Because new free Hugging Face accounts only got ZeroGPU hardware for Gradio Spaces, `app.py` includes a small no-op `@spaces.GPU` function and uses `hf_space_requirements.txt`.
6. **Written rules did not stop workarounds from lowering severity, but few-shot examples mostly did.** When `SYSTEM_PROMPT` only had a written rule saying workarounds must lower priority and not severity, the admin export crash (`01_high_sev_low_prio.txt`) still got `medium` severity on 5 of 5 runs because the model cited the workaround in `severity_reason`. Adding two short worked examples to `SYSTEM_PROMPT` (using separate scenarios not in `sample_bugs/`, so the sample bugs were not used for tuning) shifted Bug 1 to `high` severity in 4 of 5 runs and stabilized Bug 2 at `low` severity in all 5 runs, though 1 of 5 runs on Bug 1 still slipped to `medium` and 1 of 5 runs on Bug 3 shifted between `high` and `critical`.

## Testing

The script `eval_routing.py` runs each case multiple times (`--runs`) with a pause between runs (`--pause`), and separates `FAIL` (wrong routing answer) from `ERROR` (API errors such as rate limits). Results of `python eval_routing.py --runs 3 --pause 5`, run on 2026-11-29:

| Case | Expected | Used for tuning | Runs | Passes | Fails | Errors | Notes |
| --- | --- | --- | ---: | ---: | ---: | ---: | --- |
| vague crash | unclear | yes | 3 | 3 | 0 | 0 | |
| settings page freeze | frontend | yes | 3 | 3 | 0 | 0 | |
| lost phone number | database | yes | 3 | 2 | 0 | 1 | HTTP 429 rate limit |
| password reset email | backend | yes | 3 | 3 | 0 | 0 | |
| greeting "hello" | rejected | yes | 3 | 3 | 0 | 0 | |
| product question | rejected | yes | 3 | 3 | 0 | 0 | |
| login button cut off on phone | frontend | no | 3 | 3 | 0 | 0 | |
| 500 error on order form | backend | no | 3 | 3 | 0 | 0 | |
| duplicate customer in list | database | no | 3 | 3 | 0 | 0 | |
| app crashes on startup | unclear | no | 3 | 3 | 0 | 0 | |
| pizza recommendation | rejected | no | 3 | 3 | 0 | 0 | |
| data export question | rejected | no | 3 | 3 | 0 | 0 | |

Overall: 35 of 35 completed runs correct. One run hit a rate limit (HTTP 429), which the script counts as an error and not a wrong answer.

Caveats:
- The first six cases are the ones I tuned the prompts against. The last six were added afterwards and were not used for tuning.
- The sample is small, the cases are fairly clear-cut, and I wrote the expected answers myself, so this is a regression check and not a measure of accuracy on real bug reports.
- Severity can vary between runs of the same input because `gemini-3.5-flash-lite` ignores the `temperature` setting.

Run the test script locally:

```powershell
python eval_routing.py --runs 3 --pause 5
```

## Known Limits

- **Free-tier rate limits:** Google AI Studio free-tier limits are about 15 requests per minute and 500 per day on the primary model, and 5 requests per minute on the backup model. This limits how many people can use the demo at once.
- **Cold starts and latency:** Measured with a stopwatch on the warm live demo, a rejected input takes about 5 seconds and a real bug report takes about 16 seconds. The first visit after a quiet period can be slower while the free Space wakes up.
- **Daily request cap:** Both `api.py` and `app.py` enforce an in-memory daily limit via `MAX_REQUESTS_PER_DAY` (default `100` in code, set to `60` on the public demo).
- **Severity and priority can vary between runs:** Because `gemini-3.5-flash-lite` ignores the `temperature` setting, borderline reports can receive different `severity` or `priority` ratings across runs.
- **Priority depends only on what the reporter wrote:** The agent has no access to user analytics, traffic volume, or release schedules, so it marks priority `unknown` when the report omits business context.
- **Single-team routing:** `TeamAssignment` only outputs one team label (`frontend`, `backend`, `database`, or `unclear`), so a bug that spans layers—such as a double-charge issue needing both a frontend button disable and backend idempotency—only gets one team label.

## Run It Locally

Run these commands in Windows PowerShell:

```powershell
git clone https://github.com/muhmdhxsn-dev/Bug-Triage-agent.git
cd Bug-Triage-agent
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

If PowerShell blocks the activation script, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned` first.

Open `.env` and replace `your_key_here` with your Gemini API key (`GOOGLE_API_KEY`).

Run the CLI version:

```powershell
python main.py
```

Run the FastAPI app:

```powershell
uvicorn api:app --reload
```

Run the Gradio page (`gradio` is intentionally omitted from `requirements.txt`, so install it first if needed):

```powershell
pip install gradio
python app.py
```

Run the routing test script:

```powershell
python eval_routing.py --runs 3 --pause 5
```

## Project Layout

| File | Purpose |
| --- | --- |
| `main.py` | Core LangGraph workflow, Pydantic schemas, prompts, model fallback setup, and CLI entrypoint |
| `api.py` | FastAPI backend with `/`, `/health`, `/triage`, input length check, and daily rate limit |
| `static/index.html` | HTML frontend served by `api.py` |
| `app.py` | Gradio interface deployed to Hugging Face Spaces |
| `eval_routing.py` | Repeated routing test script with `--runs` and `--pause` options |
| `run_samples.py` | Runs all sample bug reports in `sample_bugs/` locally without saving to `reports.jsonl` |
| `sample_bugs/` | Five sample e-commerce checkout bug reports used in the README worked examples |
| `eval_results.md` | Markdown summary table generated by `eval_routing.py` |
| `requirements.txt` | Python dependencies for local CLI and FastAPI usage |
| `hf_space_requirements.txt` | Minimal dependency list used on Hugging Face Spaces |
| `.env.example` | Template for `GOOGLE_API_KEY`, `SAVE_REPORTS`, and `MAX_REQUESTS_PER_DAY` |
| `.gitignore` | Excludes `.env`, virtual environments, cache files, and `reports.jsonl` |

## Tech Stack

Python, LangGraph, LangChain Google GenAI, Gemini (`gemini-3.5-flash-lite` and `gemini-3.8-flash`), Pydantic, FastAPI, Uvicorn, Gradio, and python-dotenv.
