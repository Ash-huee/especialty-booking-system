"""Local web chat & staff dashboard UI routes (Phase 5).

Serves lightweight HTML/CSS/JS testbed pages directly from FastAPI without
embedding any server-side secrets.
"""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, RedirectResponse

_UI_DIR = Path(__file__).resolve().parents[2] / "ui"

router = APIRouter(tags=["ui"])


@router.get("/", include_in_schema=False)
def root_redirect() -> RedirectResponse:
    """Redirect root browser visits to the Customer Chat testbed."""
    return RedirectResponse(url="/chat", status_code=307)


@router.get("/chat", response_class=HTMLResponse)
def get_chat_ui() -> HTMLResponse:
    """Serve the local_test AI Customer Chat UI."""
    html = (_UI_DIR / "chat.html").read_text(encoding="utf-8")
    return HTMLResponse(content=html)


@router.get("/staff-ui", response_class=HTMLResponse)
def get_staff_ui() -> HTMLResponse:
    """Serve the Staff Approval, Handoff, Excel Export & Reporting UI."""
    html = (_UI_DIR / "staff.html").read_text(encoding="utf-8")
    return HTMLResponse(content=html)
