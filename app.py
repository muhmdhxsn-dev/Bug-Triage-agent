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
from dotenv import load_dotenv

load_dotenv()

from main import graph  # noqa: E402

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


def format_report(result: dict) -> str:
    report = result["report"]
    steps = "\n".join(
        f"{i}. {step}" for i, step in enumerate(report.steps_to_reproduce, start=1)
    ) or "None provided"
    missing = "\n".join(f"* {item}" for item in report.missing_info) or "None"
    text = (
        f"## {report.title}\n\n"
        f"**Severity:** {report.severity}  \n"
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


with gr.Blocks(title="Bug Triage Agent") as demo:
    gr.Markdown(
        "# Bug Triage Agent\n"
        "Paste a messy bug description. It returns a structured report, "
        "lists what is missing, and suggests which team should get it. "
        "A real bug makes up to three AI calls, so it can take 10 to 60 seconds."
    )
    box = gr.Textbox(label="Describe the bug", lines=5, max_length=MAX_CHARS)
    button = gr.Button("Triage this bug", variant="primary")
    output = gr.Markdown()
    gr.Examples(examples=EXAMPLES, inputs=box)
    button.click(triage, inputs=box, outputs=output)
    gr.Markdown("Built with LangGraph and Gemini. Your input is not stored.")

demo.queue(default_concurrency_limit=4)

if __name__ == "__main__":
    demo.launch(ssr_mode=False)
