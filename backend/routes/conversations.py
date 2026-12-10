"""Conversation management API for the chat UI.

GET    /conversations                  → all conversations, most recent activity first
POST   /conversations                  → create one (optional title) → 201
GET    /conversations/{id}             → one conversation
PATCH  /conversations/{id}             → rename
DELETE /conversations/{id}             → delete it and its messages → 204
GET    /conversations/{id}/messages    → its messages, oldest first
POST   /conversations/{id}/messages    → send a message; the reply streams back
                                         as Server-Sent Events (see backend.chat_turn)
POST   /conversations/{id}/confirm     → answer a pending "may I run this tool?"
                                         {"id": <tool call id>, "approve": true|false}
"""

import json

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend.chat_turn import stream_reply
from backend.storage.conversations import ConversationNotFound, ConversationStore

router = APIRouter(prefix="/conversations", tags=["conversations"])


class ConversationCreate(BaseModel):
    title: str | None = None


class ConversationRename(BaseModel):
    title: str


class MessageIn(BaseModel):
    content: str


class ConfirmIn(BaseModel):
    id: str
    approve: bool


def _store(request: Request) -> ConversationStore:
    return request.app.state.conversations


def _not_found(conversation_id: str) -> HTTPException:
    return HTTPException(status_code=404, detail=f"conversation not found: {conversation_id}")


@router.get("")
def list_conversations(request: Request):
    return _store(request).list()


@router.post("", status_code=201)
def create_conversation(request: Request, body: ConversationCreate | None = None):
    return _store(request).create(body.title if body else None)


@router.get("/{conversation_id}")
def get_conversation(conversation_id: str, request: Request):
    conv = _store(request).get(conversation_id)
    if conv is None:
        raise _not_found(conversation_id)
    return conv


@router.patch("/{conversation_id}")
def rename_conversation(conversation_id: str, body: ConversationRename, request: Request):
    try:
        return _store(request).rename(conversation_id, body.title)
    except ConversationNotFound:
        raise _not_found(conversation_id)


@router.delete("/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: str, request: Request):
    try:
        _store(request).delete(conversation_id)
    except ConversationNotFound:
        raise _not_found(conversation_id)
    return Response(status_code=204)


@router.get("/{conversation_id}/messages")
def list_messages(conversation_id: str, request: Request):
    try:
        return _store(request).messages(conversation_id)
    except ConversationNotFound:
        raise _not_found(conversation_id)


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


@router.post("/{conversation_id}/messages")
async def send_message(conversation_id: str, body: MessageIn, request: Request):
    text = body.content.strip()
    if not text:
        raise HTTPException(status_code=422, detail="message is empty")
    store = _store(request)
    if store.get(conversation_id) is None:
        raise _not_found(conversation_id)

    events = stream_reply(store, conversation_id, text,
                          request.app.state.character, request.app.state.memory,
                          tools=getattr(request.app.state, "tools", None),
                          confirm=getattr(request.app.state, "confirmations", None))

    async def body_iter():
        try:
            async for event in events:
                yield _sse(event)
        finally:
            await events.aclose()   # client gone → stop the model, keep the partial reply

    return StreamingResponse(body_iter(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/{conversation_id}/confirm")
def confirm_tool(conversation_id: str, body: ConfirmIn, request: Request):
    broker = getattr(request.app.state, "confirmations", None)
    if broker is None or not broker.answer(conversation_id, body.id, body.approve):
        raise HTTPException(status_code=404, detail="這個確認已經失效（可能已逾時、已回答或已停止）。")
    return {"ok": True}
