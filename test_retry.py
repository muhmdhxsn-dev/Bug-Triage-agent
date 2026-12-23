import os
from unittest.mock import patch

# Avoid appending anything to reports.jsonl
os.environ.setdefault("SAVE_REPORTS", "false")

from main import BugReport
import sessions


def _fake_success_result(title: str = "Sample bug") -> dict:
    return {
        "is_bug_report": True,
        "message": None,
        "report": BugReport(
            title=title,
            steps_to_reproduce=["Click Save"],
            expected_result="Saves without error",
            actual_result="Crashes",
            severity="high",
            missing_info=["App version"],
            environment="Not specified",
        ),
        "team": "frontend",
        "team_reason": "UI action on screen.",
        "review_note": None,
        "saved_to": None,
    }


def test_retries_twice_on_503_then_succeeds() -> None:
    calls = 0

    def fake_graph(_state: dict) -> dict:
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise RuntimeError("503 UNAVAILABLE: temporary spike")
        return _fake_success_result()

    with patch("sessions.time.sleep") as mock_sleep:
        session = sessions.run_session(
            "app crashes on save",
            pause_seconds=0,
            invoker=fake_graph,
        )

    row = session.df.iloc[0]
    assert row["status"] == "triaged", f"Expected triaged, got {row['status']}"
    assert row["attempts"] == 3, f"Expected 3 attempts, got {row['attempts']}"
    assert session.triaged_count == 1
    assert session.failed_count == 0
    assert [c.args[0] for c in mock_sleep.call_args_list] == [2, 4]
    print("PASS: test_retries_twice_on_503_then_succeeds (attempts=3, sleeps=[2, 4])")


def test_exhausts_retries_on_persistent_503() -> None:
    def fake_graph(_state: dict) -> dict:
        raise RuntimeError("503 UNAVAILABLE: still down")

    with patch("sessions.time.sleep") as mock_sleep:
        session = sessions.run_session(
            "app crashes on save",
            pause_seconds=0,
            invoker=fake_graph,
        )

    row = session.df.iloc[0]
    assert row["status"] == "error", f"Expected error, got {row['status']}"
    assert row["attempts"] == 4, f"Expected 4 attempts, got {row['attempts']}"
    assert "503 UNAVAILABLE" in row["error"]
    assert session.failed_count == 1
    assert [c.args[0] for c in mock_sleep.call_args_list] == [2, 4, 8]
    print("PASS: test_exhausts_retries_on_persistent_503 (attempts=4, sleeps=[2, 4, 8])")


def test_fails_immediately_on_non_transient_error() -> None:
    def fake_graph(_state: dict) -> dict:
        raise ValueError("bad input")

    with patch("sessions.time.sleep") as mock_sleep:
        session = sessions.run_session(
            "app crashes on save",
            pause_seconds=0,
            invoker=fake_graph,
        )

    row = session.df.iloc[0]
    assert row["status"] == "error", f"Expected error, got {row['status']}"
    assert row["attempts"] == 1, f"Expected 1 attempt, got {row['attempts']}"
    assert "bad input" in row["error"]
    assert session.failed_count == 1
    assert mock_sleep.call_count == 0
    print("PASS: test_fails_immediately_on_non_transient_error (attempts=1, sleeps=[])")


if __name__ == "__main__":
    test_retries_twice_on_503_then_succeeds()
    test_exhausts_retries_on_persistent_503()
    test_fails_immediately_on_non_transient_error()
    print("All retry tests passed.")
