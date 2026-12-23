import json
import os
from datetime import datetime
from pathlib import Path
from typing import Literal, Optional, TypedDict

from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

# Load GOOGLE_API_KEY from the .env file into environment variables
load_dotenv()


# 1. Structured output schema: defines the exact shape Gemini must return
class BugReport(BaseModel):
    title: str = Field(description="Short, clear summary of the bug.")
    steps_to_reproduce: list[str] = Field(
        description="Ordered steps to reproduce the bug, only if stated in the description."
    )
    expected_result: str = Field(
        description="What should happen, or 'Not specified' if omitted."
    )
    actual_result: str = Field(
        description="What actually happened, or 'Not specified' if omitted."
    )
    severity: Literal["low", "medium", "high", "critical", "unknown"] = Field(
        description="Estimated severity based only on the provided details."
    )
    priority: Literal["low", "medium", "high", "urgent", "unknown"] = Field(
        default="unknown",
        description="Estimated priority based only on the provided details, or 'unknown' if there is not enough context to judge.",
    )
    severity_reason: str = Field(
        default="",
        description="One sentence explaining the severity rating.",
    )
    priority_reason: str = Field(
        default="",
        description="One sentence explaining the priority rating.",
    )
    missing_info: list[str] = Field(
        description="Details the reporter did not provide (e.g., steps, OS, expected behavior)."
    )
    environment: str = Field(
        description="OS, browser, device, or app version stated in the description, or 'Not specified' if omitted."
)
    
class InputCheck(BaseModel):
    is_bug_report: bool = Field(
        description="True if the text describes a software problem, even a vague or incomplete one. False for greetings, questions, or unrelated text."
    )
    reason: str = Field(description="One short sentence explaining the decision.")


class TeamAssignment(BaseModel):
    team: Literal["frontend", "backend", "database", "unclear"] = Field(
        description="The team that should receive this bug. Use 'unclear' if the description does not give enough information to decide."
    )
    reason: str = Field(description="One short sentence explaining the choice.")


# 2. Graph state: the shared dictionary passed into and out of every node
class TriageState(TypedDict):
    raw_description: str
    is_bug_report: Optional[bool]
    message: Optional[str]
    report: Optional[BugReport]
    team: Optional[str]
    team_reason: Optional[str]
    review_note: Optional[str]
    saved_to: Optional[str]


# 3. Model setup: use Gemini Flash (free tier) configured for structured output
def build_model(name: str, timeout: int) -> ChatGoogleGenerativeAI:
    """Create a Gemini model with the same settings every time."""
    return ChatGoogleGenerativeAI(
        model=name,
        temperature=0,  # Keep output deterministic and faithful to the input
        timeout=timeout,
        max_retries=1,
    )
def structured_with_backup(schema):
    primary = build_model("gemini-3.5-flash-lite", 30).with_structured_output(schema)
    backup = build_model("gemini-3.8-flash", 60).with_structured_output(schema)
    return primary.with_fallbacks([backup])

structured_llm = structured_with_backup(BugReport)
checker_llm = structured_with_backup(InputCheck)
team_llm = structured_with_backup(TeamAssignment)

SYSTEM_PROMPT = (
    "You are a careful bug report triage assistant. "
    "Extract a structured BugReport from the user's raw bug description. "
    "NEVER invent, guess, or assume details that are not in the description. "
    "If any important detail (such as steps to reproduce, expected result, "
    "actual result, environment/OS, or version) is not provided, do not make "
    "it up—list what is missing in `missing_info` instead. "
    "Even when the description is detailed, still list anything a developer would "
    "need that is not stated, such as app version, whether it happens every time, "
    "the exact input used, and any error message or console log. Only leave "
    "`missing_info` empty if nothing useful is absent. "
    "Reason about `severity` and `priority` separately—they can disagree. "
    "Severity is based on what the bug does when it happens (a crash, data loss, or a wrong money amount is high; use 'unknown' only when the text is too vague to judge). "
    "A workaround or a small number of affected users must lower priority only, never severity. "
    "Priority is how soon it should be fixed, based on how many users are affected, whether a workaround exists, and any time pressure mentioned in the report (such as a launch or deadline). "
    "Do not invent business context that the report does not mention; if you cannot judge priority from the text alone, set `priority` to 'unknown'. "
    "Write one clear sentence for `severity_reason` and one clear sentence for `priority_reason`.\n"
    "Examples:\n"
    "- A mobile app crashes when a user taps Share on an old Android version; only about 2% of users are on that version and they can copy the link manually -> severity: high (it crashes), priority: low (few users, workaround exists).\n"
    "- A button label says \"Submt\" instead of \"Submit\" on the signup page and the marketing launch is tomorrow -> severity: low (cosmetic), priority: urgent (launch deadline)."
)


# 4. Graph node: reads raw_description from state, calls Gemini, and returns the report
def analyze_bug(state: TriageState) -> dict:
    messages = [
        ("system", SYSTEM_PROMPT),
        ("human", state["raw_description"]),
    ]
    report = structured_llm.invoke(messages)
    # Return only the state key(s) we want to update
    return {"report": report}

CHECK_PROMPT = (
    "Decide whether the user's text is a description of a software bug or problem. "
    "Vague or incomplete bug descriptions still count as bug reports. "
    "Greetings, general questions, and unrelated text do not."
)


def check_input(state: TriageState) -> dict:
    messages = [
        ("system", CHECK_PROMPT),
        ("human", state["raw_description"]),
    ]
    check = checker_llm.invoke(messages)
    return {"is_bug_report": check.is_bug_report}


def reject(state: TriageState) -> dict:
    return {
        "message": "That doesn't look like a bug report. Please describe the problem you ran into."
    }


def route_after_check(state: TriageState) -> str:
    if state["is_bug_report"]:
        return "analyze_bug"
    return "reject"


TEAM_PROMPT = (
    "You route bug reports to the right team. Use only the information in the report. "
    "frontend: the report describes how a page or screen looks or behaves in the browser, "
    "such as layout problems, blank screens, freezing pages or browser-specific issues. "
    "backend: the report points to server logic, APIs, slow responses, login or email sending. "
    "database: the report points to missing, wrong or duplicated data, slow queries, "
    "or data lost after saving. "
    "The mere fact that a user clicked a button or saved something is NOT evidence for any team. "
    "A crash with no screen, error message or other context is 'unclear'. "
    "If the missing info says the screen or context is unknown, choose 'unclear'. "
    "NEVER guess, and never mention causes the report does not state. "
    "Your reason must only use facts that appear in the report."
) 


def assign_team(state: TriageState) -> dict:
    report = state["report"]
    text = (
        f"Title: {report.title}\n"
        f"Environment: {report.environment}\n"
        f"Steps: {report.steps_to_reproduce}\n"
        f"Expected: {report.expected_result}\n"
        f"Actual: {report.actual_result}\n"
        f"Missing info: {report.missing_info}"
    )
    result = team_llm.invoke([("system", TEAM_PROMPT), ("human", text)])
    return {"team": result.team, "team_reason": result.reason}


def flag_unclear(state: TriageState) -> dict:
    return {"review_note": "Team could not be decided. A person should review this report."}


def route_after_team(state: TriageState) -> str:
    return state["team"]


REPORTS_FILE = Path("reports.jsonl")


def save_report(state: TriageState) -> dict:
    if os.getenv("SAVE_REPORTS", "true").lower() == "false":
        return {"saved_to": None}
    record = state["report"].model_dump()
    record["raw_description"] = state["raw_description"]
    record["team"] = state["team"]
    record["team_reason"] = state["team_reason"]
    record["review_note"] = state["review_note"]
    record["saved_at"] = datetime.now().isoformat(timespec="seconds")
    with REPORTS_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {"saved_to": str(REPORTS_FILE)}


# Build and compile the LangGraph workflow
builder = StateGraph(TriageState)
builder.add_node("check_input", check_input)
builder.add_node("analyze_bug", analyze_bug)
builder.add_node("assign_team", assign_team)
builder.add_node("flag_unclear", flag_unclear)
builder.add_node("reject", reject)
builder.add_node("save_report", save_report)

builder.add_edge(START, "check_input")
builder.add_conditional_edges(
    "check_input",
    route_after_check,
    {"analyze_bug": "analyze_bug", "reject": "reject"},
)
builder.add_edge("analyze_bug", "assign_team")
builder.add_conditional_edges(
    "assign_team",
    route_after_team,
    {
        "frontend": "save_report",
        "backend": "save_report",
        "database": "save_report",
        "unclear": "flag_unclear",
    },
)
builder.add_edge("flag_unclear", "save_report")
builder.add_edge("save_report", END)
builder.add_edge("reject", END)
graph = builder.compile()


def print_report(report: BugReport) -> None:
    """Print the structured BugReport in a clean, readable format."""
    print("\n=== Triage Bug Report ===")
    print(f"Title:    {report.title}")
    print(f"Severity: {report.severity} ({report.severity_reason})")
    print(f"Priority: {report.priority} ({report.priority_reason})")
    print(f"Environment: {report.environment}")

    print("\nSteps to Reproduce:")
    if report.steps_to_reproduce:
        for i, step in enumerate(report.steps_to_reproduce, start=1):
            print(f"  {i}. {step}")
    else:
        print("  (None provided)")

    print(f"\nExpected Result: {report.expected_result}")
    print(f"Actual Result:   {report.actual_result}")

    print("\nMissing Info:")
    if report.missing_info:
        for item in report.missing_info:
            print(f"  - {item}")
    else:
        print("  (None)")


def main() -> None:
    # Ask the user for a bug description in the terminal
    raw_description = input("Describe the bug: ").strip()
    if not raw_description:
        print("No bug description entered. Exiting.")
        return

    # Run the graph with the initial state (now includes the new keys)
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
        if result["review_note"]:
            print(f"Note:   {result['review_note']}")
        if result["saved_to"] is not None:
            print(f"\nSaved to {result['saved_to']}")
    else:
        print(result["message"] or "Failed to generate a bug report.")


if __name__ == "__main__":
    main()
