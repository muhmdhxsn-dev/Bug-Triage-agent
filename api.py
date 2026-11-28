from datetime import date
import logging
import os
from pathlib import Path
import threading

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

load_dotenv()

from main import graph  # noqa: E402

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(title="Bug Triage Agent")

STATIC_DIR = Path(__file__).resolve().parent / "static"

_rate_limit_lock = threading.Lock()
_request_date = date.today()
_request_count = 0


class TriageRequest(BaseModel):
    description: str = Field(..., max_length=2000)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/triage")
def triage(payload: TriageRequest) -> dict:
    global _request_date, _request_count

    description = payload.description.strip()
    if not description:
        raise HTTPException(
            status_code=400,
            detail="Please enter a bug description.",
        )

    max_requests = int(os.getenv("MAX_REQUESTS_PER_DAY", "100"))
    with _rate_limit_lock:
        today = date.today()
        if today != _request_date:
            _request_date = today
            _request_count = 0
        if _request_count >= max_requests:
            raise HTTPException(
                status_code=429,
                detail="Daily request limit reached. Please try again tomorrow.",
            )
        _request_count += 1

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
        logger.exception("Error while running bug triage graph")
        raise HTTPException(
            status_code=503,
            detail="The AI service is busy right now. Please try again in a minute.",
        )

    if result["report"] is not None:
        return {
            "is_bug_report": True,
            "report": result["report"].model_dump(),
            "team": result["team"],
            "team_reason": result["team_reason"],
            "review_note": result["review_note"],
        }

    return {
        "is_bug_report": False,
        "message": result["message"],
    }
