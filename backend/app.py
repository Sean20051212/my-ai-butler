from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend import conversation as convo
from backend.auth import TokenAuthMiddleware, get_token
from backend.config import CONVERSATIONS_DB_PATH, MCP_SERVERS_PATH, MEMORY_DB_PATH, PERSONAS_DIR
from backend.confirmations import ConfirmationBroker
from backend.models.character import CharacterState
from backend.routes.chat import router as chat_router
from backend.routes.conversations import router as conversations_router
from backend.routes.google import router as google_router
from backend.routes.memory import router as memory_router
from backend.routes.personas import router as personas_router
from backend.routes.settings import router as settings_router
from backend.routes.tools import router as tools_router
from backend.routes.stt import router as stt_router
from backend.routes.tts import router as tts_router
from backend.routes.ws import router as ws_router
from backend.memory.service import LayeredMemory
from backend.persona.store import PersonaStore
from backend.storage.conversations import ConversationStore
from backend.tools.google import GoogleConnector
from backend.tools.manager import ToolManager, builtin_servers


@asynccontextmanager
async def lifespan(app: FastAPI):
    # ── Startup ────────────────────────────────────────────────────────
    get_token()   # make sure data/auth_token exists before any window asks for it
    app.state.character = CharacterState()
    # Layered memory (backend/memory/); see docs/plan-phase3-memory.md.
    app.state.memory    = LayeredMemory.create(MEMORY_DB_PATH)
    app.state.memory.sync_index_async()
    app.state.conversations = ConversationStore(CONVERSATIONS_DB_PATH)
    app.state.personas = PersonaStore(PERSONAS_DIR)
    convo.persona_store = app.state.personas
    app.state.tools = ToolManager(builtin_servers(app.state.memory), MCP_SERVERS_PATH)
    app.state.confirmations = ConfirmationBroker()
    await app.state.tools.start()
    app.state.google = GoogleConnector(app.state.tools)
    await app.state.google.sync()          # reconnect Calendar / Gmail if signed in
    print("my-ai-butler is ready.")
    yield
    # ── Shutdown ───────────────────────────────────────────────────────
    await app.state.google.close()
    await app.state.tools.close()
    app.state.conversations.close()
    app.state.memory.close()
    print("my-ai-butler shutting down.")


app = FastAPI(title="my-ai-butler", lifespan=lifespan)

# Order matters: the middleware added last runs first. CORS must be outermost so
# browser preflight requests are answered before the token check.
app.add_middleware(TokenAuthMiddleware)
app.add_middleware(
    CORSMiddleware,
    # The token (not the origin) is what grants access; no cookies are used, so
    # credentials stay off and a page can't ride on any browser session.
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "X-Butler-Token"],
)

app.include_router(chat_router)
app.include_router(ws_router)
app.include_router(settings_router)
app.include_router(conversations_router)
app.include_router(tools_router)
app.include_router(google_router)
app.include_router(memory_router)
app.include_router(personas_router)
app.include_router(tts_router)
app.include_router(stt_router)
