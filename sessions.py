from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import tempfile
import time
from typing import Callable, Optional, get_args

from openpyxl import load_workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
import pandas as pd

from main import BugReport, TeamAssignment, graph

MAX_BUGS_PER_SESSION = 10
DEFAULT_PAUSE_SECONDS = 1.0
MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = (2, 4, 8)
TEMP_FILE_MAX_AGE_SECONDS = 3600

VALID_SEVERITIES = tuple(get_args(BugReport.model_fields["severity"].annotation))
VALID_TEAMS = tuple(get_args(TeamAssignment.model_fields["team"].annotation))
REVIEW_STATUS_OPTIONS = ("To review", "Confirmed", "Changed")

RESULT_COLUMNS = [
    "original_text",
    "status",
    "title",
    "severity",
    "team",
    "team_reason",
    "steps_to_reproduce",
    "expected_result",
    "actual_result",
    "environment",
    "missing_info",
    "review_note",
    "note",
    "error",
    "attempts",
    "reviewed_team",
    "review_status",
]

HEADER_LABELS = {
    "original_text": "Original text",
    "status": "Status",
    "title": "Title",
    "severity": "Severity",
    "team": "Team",
    "team_reason": "Team reason",
    "steps_to_reproduce": "Steps to reproduce",
    "expected_result": "Expected result",
    "actual_result": "Actual result",
    "environment": "Environment",
    "missing_info": "Missing info",
    "review_note": "Review note",
    "note": "Note",
    "error": "Error",
    "attempts": "Attempts",
    "reviewed_team": "Reviewed team",
    "review_status": "Review status",
}

COLUMN_WIDTHS = {
    "original_text": 40,
    "status": 12,
    "title": 28,
    "severity": 12,
    "team": 14,
    "team_reason": 38,
    "steps_to_reproduce": 38,
    "expected_result": 30,
    "actual_result": 30,
    "environment": 22,
    "missing_info": 36,
    "review_note": 28,
    "note": 32,
    "error": 38,
    "attempts": 10,
    "reviewed_team": 16,
    "review_status": 15,
}


@dataclass
class SessionResult:
    df: pd.DataFrame
    triaged_count: int
    failed_count: int
    skipped_count: int
    rejected_count: int
    cap_limited_count: int
    excel_path: Optional[str]


def parse_bugs(raw_text: str) -> list[str]:
    """Split pasted text into unique, non-empty, stripped bug lines."""
    seen: set[str] = set()
    bugs: list[str] = []
    for line in (raw_text or "").splitlines():
        cleaned = line.strip()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        bugs.append(cleaned)
    return bugs


def _is_transient_error(exc: Exception) -> bool:
    """Return True only for transient rate-limit, availability, or timeout errors."""
    if isinstance(exc, TimeoutError):
        return True
    text = f"{type(exc).__name__}: {exc}".upper()
    transient_markers = (
        "503",
        "429",
        "UNAVAILABLE",
        "RESOURCE_EXHAUSTED",
        "TIMEOUT",
        "TIMED OUT",
    )
    return any(marker in text for marker in transient_markers)


def _empty_row(
    original_text: str,
    status: str,
    attempts: int,
    *,
    note: str = "",
    error: str = "",
) -> dict:
    row = {col: "" for col in RESULT_COLUMNS}
    row["original_text"] = original_text
    row["status"] = status
    row["attempts"] = attempts
    row["note"] = note
    row["error"] = error
    return row


def _build_initial_state(description: str) -> dict:
    return {
        "raw_description": description,
        "is_bug_report": None,
        "message": None,
        "report": None,
        "team": None,
        "team_reason": None,
        "review_note": None,
        "saved_to": None,
    }


def _row_from_graph_result(original_text: str, result: dict, attempts: int) -> dict:
    report = result.get("report")
    if report is None:
        return _empty_row(
            original_text=original_text,
            status="rejected",
            attempts=attempts,
            note=result.get("message") or "Not recognized as a bug report.",
        )

    return {
        "original_text": original_text,
        "status": "triaged",
        "title": report.title,
        "severity": report.severity,
        "team": result.get("team") or "",
        "team_reason": result.get("team_reason") or "",
        "steps_to_reproduce": "; ".join(report.steps_to_reproduce),
        "expected_result": report.expected_result,
        "actual_result": report.actual_result,
        "environment": report.environment,
        "missing_info": "; ".join(report.missing_info),
        "review_note": result.get("review_note") or "",
        "note": "",
        "error": "",
        "attempts": attempts,
        "reviewed_team": "",
        "review_status": "To review",
    }


def cleanup_old_exports(max_age_seconds: int = TEMP_FILE_MAX_AGE_SECONDS) -> None:
    """Delete exported bug triage Excel files older than max_age_seconds from temp."""
    cutoff = time.time() - max_age_seconds
    temp_dir = Path(tempfile.gettempdir())
    for path in temp_dir.glob("bug_triage_results_*.xlsx"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
        except OSError:
            pass


def _configure_print_layout(ws) -> None:
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def _add_conditional_formatting(ws, max_row: int) -> None:
    end_row = max(max_row, 2)
    severity_col = get_column_letter(RESULT_COLUMNS.index("severity") + 1)
    status_col = get_column_letter(RESULT_COLUMNS.index("status") + 1)

    severity_styles = {
        "critical": ("FECACA", "7F1D1D"),
        "high": ("FEE2E2", "991B1B"),
        "medium": ("FEF3C7", "92400E"),
        "low": ("DCFCE7", "166534"),
        "unknown": ("E5E7EB", "374151"),
    }
    sev_range = f"{severity_col}2:{severity_col}{end_row}"
    for value in VALID_SEVERITIES:
        bg, fg = severity_styles.get(value, ("E5E7EB", "374151"))
        ws.conditional_formatting.add(
            sev_range,
            CellIsRule(
                operator="equal",
                formula=[f'"{value}"'],
                fill=PatternFill("solid", fgColor=bg),
                font=Font(color=fg, bold=True),
            ),
        )

    status_styles = {
        "triaged": ("DCFCE7", "166534"),
        "rejected": ("E5E7EB", "374151"),
        "error": ("FEE2E2", "991B1B"),
    }
    status_range = f"{status_col}2:{status_col}{end_row}"
    for value, (bg, fg) in status_styles.items():
        ws.conditional_formatting.add(
            status_range,
            CellIsRule(
                operator="equal",
                formula=[f'"{value}"'],
                fill=PatternFill("solid", fgColor=bg),
                font=Font(color=fg, bold=True),
            ),
        )


def _add_data_validations(ws, max_row: int) -> None:
    end_row = max(max_row, 2)
    validations = [
        ("reviewed_team", VALID_TEAMS),
        ("review_status", REVIEW_STATUS_OPTIONS),
        ("severity", VALID_SEVERITIES),
    ]
    for col_name, options in validations:
        col_letter = get_column_letter(RESULT_COLUMNS.index(col_name) + 1)
        dv = DataValidation(
            type="list",
            formula1=f'"{",".join(options)}"',
            allow_blank=True,
        )
        ws.add_data_validation(dv)
        dv.add(f"{col_letter}2:{col_letter}{end_row}")


def _build_summary_sheet(wb, data_max_row: int) -> None:
    summary_ws = wb.create_sheet("Summary")
    status_col = get_column_letter(RESULT_COLUMNS.index("status") + 1)
    severity_col = get_column_letter(RESULT_COLUMNS.index("severity") + 1)
    team_col = get_column_letter(RESULT_COLUMNS.index("team") + 1)
    end_row = max(data_max_row, 2)

    header_fill = PatternFill("solid", fgColor="1F2937")
    header_font = Font(bold=True, color="FFFFFF")

    sections = [
        ("By Status", status_col, ("triaged", "rejected", "error")),
        ("By Severity", severity_col, VALID_SEVERITIES),
        ("By Team", team_col, VALID_TEAMS),
    ]

    row_idx = 1
    for title, col_letter, values in sections:
        c1 = summary_ws.cell(row=row_idx, column=1, value=title)
        c2 = summary_ws.cell(row=row_idx, column=2, value="Count")
        for cell in (c1, c2):
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
        summary_ws.row_dimensions[row_idx].height = 24
        row_idx += 1

        for val in values:
            summary_ws.cell(row=row_idx, column=1, value=val)
            summary_ws.cell(
                row=row_idx,
                column=2,
                value=f"=COUNTIF('Triage Results'!${col_letter}$2:${col_letter}${end_row}, A{row_idx})",
            )
            row_idx += 1
        row_idx += 1

    summary_ws.column_dimensions["A"].width = 22
    summary_ws.column_dimensions["B"].width = 14
    _configure_print_layout(summary_ws)


def export_to_excel(df: pd.DataFrame) -> str:
    """Write the triage results DataFrame to a formatted temporary Excel workbook."""
    cleanup_old_exports()

    timestamp = datetime.now().strftime("%Y%m%d_%H%M")
    filename = f"bug_triage_results_{timestamp}.xlsx"
    output_path = Path(tempfile.gettempdir()) / filename

    export_df = df.reindex(columns=RESULT_COLUMNS)
    export_df.to_excel(
        output_path,
        index=False,
        sheet_name="Triage Results",
        engine="openpyxl",
    )

    wb = load_workbook(output_path)
    ws = wb["Triage Results"]
    max_row = ws.max_row
    max_col = len(RESULT_COLUMNS)

    header_fill = PatternFill("solid", fgColor="1F2937")
    header_font = Font(bold=True, color="FFFFFF")
    header_alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for col_idx, col_name in enumerate(RESULT_COLUMNS, start=1):
        cell = ws.cell(row=1, column=col_idx)
        cell.value = HEADER_LABELS[col_name]
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment
        col_letter = get_column_letter(col_idx)
        ws.column_dimensions[col_letter].width = COLUMN_WIDTHS[col_name]
    ws.row_dimensions[1].height = 28

    body_alignment = Alignment(vertical="top", wrap_text=True)
    for row_idx in range(2, max_row + 1):
        max_lines = 1
        for col_idx, col_name in enumerate(RESULT_COLUMNS, start=1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.alignment = body_alignment
            text = str(cell.value or "")
            width = max(COLUMN_WIDTHS[col_name] - 2, 8)
            lines = sum(
                max(1, (len(line) + width - 1) // width)
                for line in (text.splitlines() or [""])
            )
            max_lines = max(max_lines, lines)
        ws.row_dimensions[row_idx].height = max(24, min(120, max_lines * 15 + 6))

    ws.freeze_panes = "B2"
    ws.auto_filter.ref = f"A1:{get_column_letter(max_col)}{max_row}"

    _add_conditional_formatting(ws, max_row)
    _add_data_validations(ws, max_row)
    _configure_print_layout(ws)
    _build_summary_sheet(wb, max_row)

    wb.save(output_path)
    return str(output_path)


def _invoke_with_retry(
    run_graph: Callable[[dict], dict], bug_text: str
) -> tuple[Optional[dict], int, Optional[Exception]]:
    """Invoke the graph with exponential backoff on transient errors only."""
    max_attempts = 1 + MAX_RETRIES
    for attempt in range(1, max_attempts + 1):
        try:
            result = run_graph(_build_initial_state(bug_text))
            return result, attempt, None
        except Exception as exc:
            if attempt <= MAX_RETRIES and _is_transient_error(exc):
                wait_seconds = RETRY_BACKOFF_SECONDS[
                    min(attempt - 1, len(RETRY_BACKOFF_SECONDS) - 1)
                ]
                time.sleep(wait_seconds)
                continue
            return None, attempt, exc
    return None, max_attempts, RuntimeError("Exhausted retries")


def run_session(
    raw_text: str,
    *,
    max_bugs: int = MAX_BUGS_PER_SESSION,
    pause_seconds: float = DEFAULT_PAUSE_SECONDS,
    invoker: Optional[Callable[[dict], dict]] = None,
    reserve_requests_fn: Optional[Callable[[int], int]] = None,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> SessionResult:
    """Parse pasted bug lines, triage up to max_bugs sequentially, and export to Excel."""
    all_bugs = parse_bugs(raw_text)
    session_bugs = all_bugs[:max_bugs]
    session_limit_skipped = max(0, len(all_bugs) - max_bugs)

    if not session_bugs:
        return SessionResult(
            df=pd.DataFrame(columns=RESULT_COLUMNS),
            triaged_count=0,
            failed_count=0,
            skipped_count=0,
            rejected_count=0,
            cap_limited_count=0,
            excel_path=None,
        )

    if reserve_requests_fn is not None:
        granted = reserve_requests_fn(len(session_bugs))
        bugs_to_run = session_bugs[:granted]
        cap_limited_count = max(0, len(session_bugs) - granted)
    else:
        bugs_to_run = session_bugs
        cap_limited_count = 0

    total_skipped = session_limit_skipped + cap_limited_count

    if not bugs_to_run:
        return SessionResult(
            df=pd.DataFrame(columns=RESULT_COLUMNS),
            triaged_count=0,
            failed_count=0,
            skipped_count=total_skipped,
            rejected_count=0,
            cap_limited_count=cap_limited_count,
            excel_path=None,
        )

    run_graph = invoker or graph.invoke
    rows: list[dict] = []
    triaged_count = 0
    failed_count = 0
    rejected_count = 0
    total = len(bugs_to_run)

    for idx, bug_text in enumerate(bugs_to_run):
        if on_progress is not None:
            on_progress(idx, total, bug_text)

        result, attempts, exc = _invoke_with_retry(run_graph, bug_text)
        if exc is not None or result is None:
            rows.append(
                _empty_row(
                    original_text=bug_text,
                    status="error",
                    attempts=attempts,
                    error=str(exc),
                )
            )
            failed_count += 1
        else:
            row = _row_from_graph_result(bug_text, result, attempts)
            rows.append(row)
            if row["status"] == "triaged":
                triaged_count += 1
            else:
                rejected_count += 1

        if pause_seconds > 0 and idx < total - 1:
            time.sleep(pause_seconds)

    if on_progress is not None:
        on_progress(total, total, "Done")

    df = pd.DataFrame(rows, columns=RESULT_COLUMNS)
    excel_path = export_to_excel(df)
    return SessionResult(
        df=df,
        triaged_count=triaged_count,
        failed_count=failed_count,
        skipped_count=total_skipped,
        rejected_count=rejected_count,
        cap_limited_count=cap_limited_count,
        excel_path=excel_path,
    )
