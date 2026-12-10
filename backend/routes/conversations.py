"""Conversation management API for the chat UI.

GET    /conversations                  → all conversations, most recent activity first
POST   /conversations                  → create one (optional title) → 201
GET    /conversations/{id}             → one conversation
PATCH  /conversations/{id}             → rename
DELETE /conversations/{id}             → delete it and its messages → 204
GET    /conversations/{id}/messages    → its messages, oldest first

Sending a message (streamed reply) is added separately.
"""

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from backend.storage.conversations import ConversationNotFound, ConversationStore

router = APIRouter(prefix="/conversations", tags=["conversations"])


class ConversationCreate(BaseModel):
    title: str | None = None


class ConversationRename(BaseModel):
    title: str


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
