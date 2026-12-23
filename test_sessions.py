import os

# Avoid appending test runs to reports.jsonl
os.environ.setdefault("SAVE_REPORTS", "false")

from sessions import parse_bugs, run_session

SAMPLE_INPUT = """  app crashes when i click save

login button is unresponsive on Safari 17
app crashes when i click save
"""


def main() -> None:
    parsed = parse_bugs(SAMPLE_INPUT)
    print(f"Parsed {len(parsed)} unique bugs: {parsed}\n")

    session = run_session(SAMPLE_INPUT)
    print(
        f"Triaged: {session.triaged_count} | "
        f"Not a bug: {session.rejected_count} | "
        f"Failed: {session.failed_count} | "
        f"Skipped: {session.skipped_count}"
    )
    print(f"Excel exported to: {session.excel_path}\n")
    print(session.df.to_string())


if __name__ == "__main__":
    main()
