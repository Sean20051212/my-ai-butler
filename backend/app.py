from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.config import CONVERSATIONS_DB_PATH, MCP_SERVERS_PATH
from backend.confirmations import ConfirmationBroker
from backend.models.character import CharacterState
from backend.routes.chat import router as chat_router
from backend.routes.conversations import router as conversations_router
from backend.routes.settings import router as settings_router
from backend.routes.tools import router as tools_router
from backend.routes.ws import router as ws_router
from backend.services.memory import MemoryService
from backend.storage.conversations import ConversationStore
from backend.tools.manager import ToolManager, builtin_servers


@asynccontextmanager
async def lifespan(app: FastAPI):
    # ── Startup ────────────────────────────────────────────────────────
    app.state.character = CharacterState()
    app.state.memory    = MemoryService()
    app.state.conversations = ConversationStore(CONVERSATIONS_DB_PATH)
    app.state.tools = ToolManager(builtin_servers(), MCP_SERVERS_PATH)
    app.state.confirmations = ConfirmationBroker()
    await app.state.tools.start()
    print("Hiyori is ready.")
    yield
    # ── Shutdown ───────────────────────────────────────────────────────
    await app.state.tools.close()
    app.state.conversations.close()
    print("Hiyori shutting down.")


app = FastAPI(title="my-ai-butler", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(chat_router)
app.include_router(ws_router)
app.include_router(settings_router)
app.include_router(conversations_router)
app.include_router(tools_router)
