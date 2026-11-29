import os

os.environ["SAVE_REPORTS"] = "false"

import argparse
import sys
import time
from datetime import datetime

from dotenv import load_dotenv

load_dotenv()

from main import graph  # noqa: E402

TEST_CASES = [
    {
        "name": "vague crash",
        "input": "app crashes when i click save",
        "expected_accepted": True,
        "expected_team": "unclear",
    },
    {
        "name": "settings freeze",
        "input": (
            "On Windows 11, Chrome 120, I open the settings page, change my email, "
            "and click Save. The page freezes for 10 seconds and then shows a blank "
            "white screen. I expected a Saved message."
        ),
        "expected_accepted": True,
        "expected_team": "frontend",
    },
    {
        "name": "lost phone number",
        "input": "after I save my profile, the new phone number is gone when I reload the page",
        "expected_accepted": True,
        "expected_team": "database",
    },
    {
        "name": "reset email",
        "input": "the password reset email never arrives",
        "expected_accepted": True,
        "expected_team": "backend",
    },
    {
        "name": "greeting",
        "input": "hello",
        "expected_accepted": False,
        "expected_team": None,
    },
    {
        "name": "product question",
        "input": "how can i reset my password ?",
        "expected_accepted": False,
        "expected_team": None,
    },
    {
        "name": "phone login button",
        "input": "the login button is cut off on my phone screen",
        "expected_accepted": True,
        "expected_team": "frontend",
    },
    {
        "name": "500 on order form",
        "input": "I get a 500 error when I submit the order form",
        "expected_accepted": True,
        "expected_team": "backend",
    },
    {
        "name": "duplicate customer",
        "input": "the same customer shows up twice in the orders list",
        "expected_accepted": True,
        "expected_team": "database",
    },
    {
        "name": "startup crash",
        "input": "app crashes on startup",
        "expected_accepted": True,
        "expected_team": "unclear",
    },
    {
        "name": "pizza",
        "input": "can you recommend a good pizza place",
        "expected_accepted": False,
        "expected_team": None,
    },
    {
        "name": "export question",
        "input": "how do I export my data?",
        "expected_accepted": False,
        "expected_team": None,
    },
]


def make_initial_state(description: str) -> dict:
    """Build the same starting state dictionary that app.py uses in triage()."""
    return {
        "raw_description": description,
        "is_bug_report": None,
        "message": None,
        "report": None,
        "saved_to": None,
        "team": None,
        "team_reason": None,
        "review_note": None,
    }


def evaluate_case(case: dict, runs: int, pause: float, is_last_case: bool) -> dict:
    """Run one test case sequentially `runs` times and tally PASS/FAIL/ERROR."""
    passes = 0
    fails = 0
    errors = 0
    wrong_teams: list[str] = []
    error_messages: list[str] = []

    for run_idx in range(1, runs + 1):
        print(f"  [{case['name']}] run {run_idx}/{runs}...", flush=True)
        try:
            result = graph.invoke(make_initial_state(case["input"]))
        except Exception as exc:
            errors += 1
            first_line = str(exc).splitlines()[0] if str(exc) else ""
            short_msg = f"{type(exc).__name__}: {first_line[:100]}".strip(": ")
            error_messages.append(short_msg)
            print(f"    -> ERROR: {short_msg}", flush=True)
        else:
            report = result.get("report")
            team = result.get("team")

            if case["expected_accepted"]:
                passed = report is not None and team == case["expected_team"]
            else:
                passed = report is None

            if passed:
                passes += 1
                print(f"    -> PASS (team={team})", flush=True)
            else:
                fails += 1
                wrong_team = str(team) if team is not None else "None"
                wrong_teams.append(wrong_team)
                print(f"    -> FAIL (got team={wrong_team}, expected={case['expected_team']})", flush=True)

        is_last_run = is_last_case and run_idx == runs
        if pause > 0 and not is_last_run:
            time.sleep(pause)

    return {
        "name": case["name"],
        "runs": runs,
        "passes": passes,
        "fails": fails,
        "errors": errors,
        "wrong_teams": wrong_teams,
        "error_messages": error_messages,
    }


def format_console_table(rows: list[dict], overall_line: str) -> str:
    headers = ["Case", "Runs", "Passes", "Fails", "Errors", "Wrong Teams"]
    table_rows = [
        [
            r["name"],
            str(r["runs"]),
            str(r["passes"]),
            str(r["fails"]),
            str(r["errors"]),
            ", ".join(r["wrong_teams"]) if r["wrong_teams"] else "-",
        ]
        for r in rows
    ]

    widths = [
        max(len(headers[i]), *(len(row[i]) for row in table_rows))
        for i in range(len(headers))
    ]

    def fmt_row(cols: list[str]) -> str:
        return " | ".join(col.ljust(widths[i]) for i, col in enumerate(cols))

    sep = "-+-".join("-" * w for w in widths)
    lines = [fmt_row(headers), sep]
    lines.extend(fmt_row(row) for row in table_rows)
    lines.append("")
    lines.append(overall_line)
    return "\n".join(lines)


def format_markdown_report(rows: list[dict], overall_line: str, runs: int, timestamp: str) -> str:
    lines = [
        "# Routing Evaluation Results",
        "",
        f"- **Date:** {timestamp}",
        f"- **Runs per case:** {runs}",
        "",
        "| Case | Runs | Passes | Fails | Errors | Wrong Teams |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for r in rows:
        wrong = ", ".join(r["wrong_teams"]) if r["wrong_teams"] else "-"
        lines.append(
            f"| {r['name']} | {r['runs']} | {r['passes']} | {r['fails']} | {r['errors']} | {wrong} |"
        )
    lines.extend(["", f"**{overall_line}**", ""])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate bug triage routing behavior.")
    parser.add_argument(
        "--runs",
        type=int,
        default=3,
        help="Number of times to run each test case (default: 3).",
    )
    parser.add_argument(
        "--pause",
        type=float,
        default=2,
        help="Seconds to wait after each run, except the last (default: 2).",
    )
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    if args.pause < 0:
        parser.error("--pause must be 0 or greater")

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"Starting routing evaluation ({args.runs} run(s) per case) at {timestamp}...\n", flush=True)

    rows = [
        evaluate_case(case, args.runs, args.pause, idx == len(TEST_CASES) - 1)
        for idx, case in enumerate(TEST_CASES)
    ]

    total_passes = sum(r["passes"] for r in rows)
    total_fails = sum(r["fails"] for r in rows)
    total_errors = sum(r["errors"] for r in rows)
    non_error_runs = total_passes + total_fails

    if non_error_runs > 0:
        pct = (total_passes / non_error_runs) * 100
        overall_line = (
            f"Overall: {total_passes}/{non_error_runs} ({pct:.1f}%) passed, "
            f"{total_errors} errored"
        )
    else:
        overall_line = f"Overall: 0/0 (N/A) passed, {total_errors} errored"

    print("\n" + format_console_table(rows, overall_line), flush=True)

    md_content = format_markdown_report(rows, overall_line, args.runs, timestamp)
    with open("eval_results.md", "w", encoding="utf-8") as f:
        f.write(md_content)

    return 1 if total_fails > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
