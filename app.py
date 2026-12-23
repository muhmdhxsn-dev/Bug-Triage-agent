try:
    import spaces # type: ignore
    @spaces.GPU
    def _zerogpu_startup_marker():  # never called, it only satisfies the startup check
        return None
except ImportError:
    pass

import logging
import os
import threading
from datetime import date

import gradio as gr
import pandas as pd
from dotenv import load_dotenv

load_dotenv()

from main import graph  # noqa: E402
from sessions import MAX_BUGS_PER_SESSION, run_session  # noqa: E402

logger = logging.getLogger(__name__)

MAX_CHARS = 2000
MAX_REQUESTS_PER_DAY = int(os.getenv("MAX_REQUESTS_PER_DAY", "100"))

_lock = threading.Lock()
_usage = {"day": date.today(), "count": 0}

EXAMPLES = [
    ["app crashes when i click save"],
    [
        "On Windows 11, Chrome 120, I open the settings page, change my email, "
        "and click Save. The page freezes for 10 seconds and then shows a blank "
        "white screen. I expected a Saved message."
    ],
    ["after I save my profile, the new phone number is gone when I reload the page"],
    ["hello"],
]


def allow_request() -> bool:
    """Count today's requests and refuse once the daily limit is reached."""
    with _lock:
        today = date.today()
        if _usage["day"] != today:
            _usage["day"] = today
            _usage["count"] = 0
        if _usage["count"] >= MAX_REQUESTS_PER_DAY:
            return False
        _usage["count"] += 1
        return True


def reserve_requests(requested: int) -> int:
    """Reserve up to `requested` units from today's daily cap and return how many were granted."""
    if requested <= 0:
        return 0
    with _lock:
        today = date.today()
        if _usage["day"] != today:
            _usage["day"] = today
            _usage["count"] = 0
        remaining = max(0, MAX_REQUESTS_PER_DAY - _usage["count"])
        granted = min(requested, remaining)
        _usage["count"] += granted
        return granted


def format_report(result: dict) -> str:
    report = result["report"]
    steps = "\n".join(
        f"{i}. {step}" for i, step in enumerate(report.steps_to_reproduce, start=1)
    ) or "None provided"
    missing = "\n".join(f"* {item}" for item in report.missing_info) or "None"
    text = (
        f"## {report.title}\n\n"
        f"**Severity:** {report.severity}"
        + (f" — *{report.severity_reason}*" if report.severity_reason else "")
        + "  \n"
        f"**Priority:** {report.priority}"
        + (f" — *{report.priority_reason}*" if report.priority_reason else "")
        + "  \n"
        f"**Environment:** {report.environment}\n\n"
        f"**Steps to reproduce**\n\n{steps}\n\n"
        f"**Expected result:** {report.expected_result}  \n"
        f"**Actual result:** {report.actual_result}\n\n"
        f"**Missing info**\n\n{missing}\n\n"
        f"**Suggested team:** {result['team']}  \n"
        f"*{result['team_reason']}*"
    )
    if result.get("review_note"):
        text += f"\n\n> {result['review_note']}"
    return text


def triage(description: str) -> str:
    description = (description or "").strip()
    if not description:
        return "Please describe a bug first."
    if len(description) > MAX_CHARS:
        return f"Please keep the description under {MAX_CHARS} characters."
    if not allow_request():
        return "The daily limit for this demo has been reached. Please try again tomorrow."

    try:
        result = graph.invoke(
            {
                "raw_description": description,
                "is_bug_report": None,
                "message": None,
                "report": None,
                "saved_to": None,
                "team": None,
                "team_reason": None,
                "review_note": None,
            }
        )
    except Exception:
        logger.exception("Triage failed")
        return "The AI service is busy right now. Please try again in a minute."

    if result["report"] is None:
        return result["message"] or "Could not generate a report."
    return format_report(result)


COMPACT_COLUMNS = ["original_text", "status", "title", "severity", "team"]


def _style_cell_status(val: str) -> str:
    colors = {
        "triaged": "background-color: #dcfce7; color: #166534; font-weight: 600;",
        "rejected": "background-color: #e5e7eb; color: #374151; font-weight: 600;",
        "error": "background-color: #fee2e2; color: #991b1b; font-weight: 600;",
    }
    return colors.get(str(val), "")


def _style_cell_severity(val: str) -> str:
    colors = {
        "critical": "background-color: #fecaca; color: #7f1d1d; font-weight: 600;",
        "high": "background-color: #fee2e2; color: #991b1b; font-weight: 600;",
        "medium": "background-color: #fef3c7; color: #92400e; font-weight: 600;",
        "low": "background-color: #dcfce7; color: #166534; font-weight: 600;",
        "unknown": "background-color: #e5e7eb; color: #374151; font-weight: 600;",
    }
    return colors.get(str(val), "")


def _style_compact_df(df: pd.DataFrame):
    compact = df.reindex(columns=COMPACT_COLUMNS)
    if compact.empty:
        return compact
    return compact.style.map(_style_cell_status, subset=["status"]).map(
        _style_cell_severity, subset=["severity"]
    )


def _format_bug_choice(idx: int, row: dict) -> str:
    label = row.get("title") or row.get("original_text") or "Untitled"
    short = label[:60] + ("..." if len(label) > 60 else "")
    return f"{idx + 1}. [{row.get('status', '')}] {short}"


def format_session_row_detail(choice: str | None, rows: list[dict]) -> str:
    if not choice or not rows:
        return ""
    try:
        idx = int(choice.split(".", 1)[0]) - 1
        row = rows[idx]
    except (ValueError, IndexError):
        return ""

    status = row.get("status", "")
    if status == "error":
        return (
            f"### Error triaging bug #{idx + 1}\n\n"
            f"**Original text:** {row.get('original_text', '')}\n\n"
            f"**Attempts:** {row.get('attempts', 1)}\n\n"
            f"**Error:** {row.get('error', '')}"
        )
    if status == "rejected":
        return (
            f"### Not a bug report (#{idx + 1})\n\n"
            f"**Original text:** {row.get('original_text', '')}\n\n"
            f"**Note:** {row.get('note', '')}"
        )

    steps_raw = row.get("steps_to_reproduce", "")
    steps_list = [s.strip() for s in steps_raw.split(";") if s.strip()]
    steps = "\n".join(f"{i}. {s}" for i, s in enumerate(steps_list, start=1)) or "None provided"

    missing_raw = row.get("missing_info", "")
    missing_list = [m.strip() for m in missing_raw.split(";") if m.strip()]
    missing = "\n".join(f"* {m}" for m in missing_list) or "None"

    text = (
        f"### {row.get('title', '')}\n\n"
        f"**Severity:** {row.get('severity', '')}  \n"
        f"**Environment:** {row.get('environment', '')}\n\n"
        f"**Steps to reproduce**\n\n{steps}\n\n"
        f"**Expected result:** {row.get('expected_result', '')}  \n"
        f"**Actual result:** {row.get('actual_result', '')}\n\n"
        f"**Missing info**\n\n{missing}\n\n"
        f"**Suggested team:** {row.get('team', '')}  \n"
        f"*{row.get('team_reason', '')}*"
    )
    if row.get("review_note"):
        text += f"\n\n> {row['review_note']}"
    return text


def triage_session(raw_text: str, progress=gr.Progress()):
    def _on_progress(idx: int, total: int, label: str) -> None:
        progress(idx / total, desc=f"Triaging {min(idx + 1, total)}/{total}: {label[:40]}")

    session = run_session(
        raw_text,
        reserve_requests_fn=reserve_requests,
        on_progress=_on_progress,
    )

    if session.df.empty:
        msg = (
            "The daily limit for this demo has been reached. Please try again tomorrow."
            if session.cap_limited_count > 0
            else "Please paste at least one bug description."
        )
        return (
            msg,
            pd.DataFrame(columns=COMPACT_COLUMNS),
            gr.update(value=None, visible=False),
            [],
            gr.update(choices=[], value=None),
            "",
        )

    summary = (
        f"**Triaged:** {session.triaged_count} &nbsp;|&nbsp; "
        f"**Not a bug:** {session.rejected_count} &nbsp;|&nbsp; "
        f"**Failed:** {session.failed_count} &nbsp;|&nbsp; "
        f"**Skipped:** {session.skipped_count}"
    )

    session_limit_skipped = session.skipped_count - session.cap_limited_count
    notes: list[str] = []
    if session_limit_skipped > 0:
        notes.append(
            f"Only the first {MAX_BUGS_PER_SESSION} unique bugs were considered; "
            f"{session_limit_skipped} exceeded the per-session limit."
        )
    if session.cap_limited_count > 0:
        notes.append(
            f"Daily limit reached: only {len(session.df)} bug(s) fit in today's remaining quota; "
            f"{session.cap_limited_count} skipped."
        )
    if notes:
        summary += "\n\n*Note: " + " ".join(notes) + "*"

    rows = session.df.to_dict(orient="records")
    choices = [_format_bug_choice(i, r) for i, r in enumerate(rows)]
    first_choice = choices[0] if choices else None
    first_detail = format_session_row_detail(first_choice, rows)

    return (
        summary,
        _style_compact_df(session.df),
        gr.update(value=session.excel_path, visible=bool(session.excel_path)),
        rows,
        gr.update(choices=choices, value=first_choice),
        first_detail,
    )


with gr.Blocks(title="Bug Triage Agent") as demo:
    gr.Markdown(
        "# Bug Triage Agent\n"
        "Paste a messy bug description. It returns a structured report, "
        "lists what is missing, and suggests which team should get it. "
        "A real bug makes up to three AI calls, so it can take 10 to 60 seconds."
    )
    with gr.Tab("Single Bug"):
        box = gr.Textbox(label="Describe the bug", lines=5, max_length=MAX_CHARS)
        button = gr.Button("Triage this bug", variant="primary")
        output = gr.Markdown()
        gr.Examples(examples=EXAMPLES, inputs=box)
        button.click(triage, inputs=box, outputs=output)

    with gr.Tab("Sessions"):
        gr.Markdown(
            f"Paste one bug per line (up to {MAX_BUGS_PER_SESSION} unique bugs per session). "
            "Blank lines and exact duplicates are removed automatically."
        )
        session_box = gr.Textbox(
            label="Paste bugs (one per line)",
            lines=8,
            placeholder="app crashes when i click save\nlogin button is unresponsive on Safari 17\n...",
        )
        session_button = gr.Button("Triage all", variant="primary")
        with gr.Row():
            session_summary = gr.Markdown()
            session_download = gr.DownloadButton("Download Excel", visible=False, scale=0)
        session_table = gr.Dataframe(
            headers=COMPACT_COLUMNS,
            interactive=False,
            wrap=True,
            column_widths=["34%", "10%", "30%", "12%", "14%"],
            max_height=360,
        )
        session_rows_state = gr.State([])
        bug_selector = gr.Dropdown(
            label="Inspect bug report",
            choices=[],
            value=None,
            interactive=True,
        )
        bug_detail = gr.Markdown()

        session_button.click(
            triage_session,
            inputs=session_box,
            outputs=[
                session_summary,
                session_table,
                session_download,
                session_rows_state,
                bug_selector,
                bug_detail,
            ],
        )
        bug_selector.change(
            format_session_row_detail,
            inputs=[bug_selector, session_rows_state],
            outputs=bug_detail,
        )

    gr.Markdown(
        "Built with LangGraph and Gemini. Your input is processed for triage and not kept; "
        "downloaded Excel files are deleted after an hour."
    )

demo.queue(default_concurrency_limit=4)

if __name__ == "__main__":
    demo.launch(ssr_mode=False)
