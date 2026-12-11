"""Connecting the user's Google account (Calendar, Gmail).

GET  /google             → {"configured", "services": [{name, label, connected, status}], "login"}
POST /google/connect     {"services": ["calendar", ...]} → {"auth_url"}; open it in the browser,
                         then poll GET /google until login.pending is false
POST /google/disconnect  → revoke the token and drop the Google tools
"""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from backend.tools.google import GoogleAuthError

router = APIRouter(prefix="/google")


class ConnectBody(BaseModel):
    services: list[str]


@router.get("")
def google_status(request: Request):
    return request.app.state.google.status()


@router.post("/connect")
async def google_connect(body: ConnectBody, request: Request):
    try:
        url = await request.app.state.google.begin_login(body.services)
    except GoogleAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"auth_url": url}


@router.post("/disconnect")
async def google_disconnect(request: Request):
    await request.app.state.google.disconnect()
    return request.app.state.google.status()
