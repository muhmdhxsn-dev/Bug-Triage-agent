import os
from openpyxl import load_workbook

# Avoid appending anything to reports.jsonl
os.environ.setdefault("SAVE_REPORTS", "false")

from main import BugReport
import sessions


def test_excel_formatting_and_summary() -> None:
    def fake_graph(state: dict) -> dict:
        text = state["raw_description"]
        if text == "hello":
            return {
                "is_bug_report": False,
                "message": "That doesn't look like a bug report. Please describe the problem you ran into.",
                "report": None,
                "team": None,
                "team_reason": None,
                "review_note": None,
                "saved_to": None,
            }
        if text == "boom":
            raise ValueError("bad input")
        return {
            "is_bug_report": True,
            "message": None,
            "report": BugReport(
                title="Crash on save",
                steps_to_reproduce=["Open settings", "Click save"],
                expected_result="Settings saved",
                actual_result="App crashes",
                severity="high",
                missing_info=["App version"],
                environment="Windows 11",
            ),
            "team": "frontend",
            "team_reason": "Occurs in the UI.",
            "review_note": None,
            "saved_to": None,
        }

    sample = "app crashes on save\nhello\nboom"
    result = sessions.run_session(sample, pause_seconds=0, invoker=fake_graph)
    assert result.excel_path is not None

    wb = load_workbook(result.excel_path)
    assert "Triage Results" in wb.sheetnames
    assert "Summary" in wb.sheetnames

    ws = wb["Triage Results"]
    headers = [ws.cell(row=1, column=i).value for i in range(1, len(sessions.RESULT_COLUMNS) + 1)]
    expected_headers = [sessions.HEADER_LABELS[c] for c in sessions.RESULT_COLUMNS]
    assert headers == expected_headers, f"Headers mismatch: {headers}"

    assert ws.freeze_panes == "B2", f"Expected freeze_panes B2, got {ws.freeze_panes}"
    assert ws.auto_filter.ref == "A1:Q4", f"Expected autofilter A1:Q4, got {ws.auto_filter.ref}"

    # Verify note vs error separation and review_status prefill
    note_col = sessions.RESULT_COLUMNS.index("note") + 1
    error_col = sessions.RESULT_COLUMNS.index("error") + 1
    review_status_col = sessions.RESULT_COLUMNS.index("review_status") + 1

    assert ws.cell(row=2, column=review_status_col).value == "To review"
    assert "bug report" in str(ws.cell(row=3, column=note_col).value)
    assert (ws.cell(row=3, column=error_col).value or "") == ""
    assert "bad input" in str(ws.cell(row=4, column=error_col).value)
    assert (ws.cell(row=4, column=note_col).value or "") == ""

    # Verify data validations exist on severity, reviewed_team, review_status
    dvs = list(ws.data_validations.dataValidation)
    assert len(dvs) == 3, f"Expected 3 data validations, got {len(dvs)}"
    dv_formulas = {dv.formula1 for dv in dvs}
    assert f'"{",".join(sessions.VALID_TEAMS)}"' in dv_formulas
    assert f'"{",".join(sessions.REVIEW_STATUS_OPTIONS)}"' in dv_formulas
    assert f'"{",".join(sessions.VALID_SEVERITIES)}"' in dv_formulas

    # Verify Summary sheet has COUNTIF formulas
    summary_ws = wb["Summary"]
    assert summary_ws.cell(row=1, column=1).value == "By Status"
    formula = summary_ws.cell(row=2, column=2).value
    assert isinstance(formula, str) and formula.startswith("=COUNTIF('Triage Results'!"), (
        f"Expected COUNTIF formula, got {formula}"
    )

    print("PASS: test_excel_formatting_and_summary")
    print(f"  Excel path: {result.excel_path}")
    print(f"  Sheets: {wb.sheetnames}")
    print(f"  Headers: {headers}")
    print(f"  Freeze panes: {ws.freeze_panes}, Autofilter: {ws.auto_filter.ref}")
    print(f"  Data validations: {len(dvs)} ({sorted(dv_formulas)})")
    print(f"  Sample Summary formula: {formula}")


if __name__ == "__main__":
    test_excel_formatting_and_summary()
