"""Run all sample bug reports in sample_bugs/ through the triage agent."""

import os
import time
from pathlib import Path

# Keep reports.jsonl clean when running demonstration samples
os.environ["SAVE_REPORTS"] = "false"

from main import graph, print_report  # noqa: E402


def main() -> None:
    sample_dir = Path(__file__).resolve().parent / "sample_bugs"
    files = sorted(sample_dir.glob("*.txt"))
    if not files:
        print("No sample bug files found in sample_bugs/.")
        return

    for i, path in enumerate(files):
        if i > 0:
            time.sleep(3)
        print(f"\n==================== {path.name} ====================")
        raw_description = path.read_text(encoding="utf-8")
        result = graph.invoke(
            {
                "raw_description": raw_description,
                "is_bug_report": None,
                "message": None,
                "report": None,
                "team": None,
                "team_reason": None,
                "review_note": None,
                "saved_to": None,
            }
        )
        if result["report"] is not None:
            print_report(result["report"])
            print(f"\nTeam:   {result['team']}")
            print(f"Reason: {result['team_reason']}")
        else:
            print(result["message"] or "Rejected.")


if __name__ == "__main__":
    main()
