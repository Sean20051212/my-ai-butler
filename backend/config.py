import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# Absolute path of the project root (stable across --reload restarts)
PROJECT_DIR = Path(__file__).parent.parent.resolve()

# --- LLM provider selection ---
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "ollama")

# --- Ollama ---
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
CHAT_MODEL      = os.getenv("CHAT_MODEL",      "qwen2.5:7b")
VISION_MODEL    = os.getenv("VISION_MODEL",    "llava")
# Higher temperature + frequency penalty make replies less canned/robotic.
# Tune CHAT_TEMPERATURE up (livelier, riskier) or down (safer) to taste.
CHAT_TEMPERATURE = float(os.getenv("CHAT_TEMPERATURE", "0.7"))
# Context window for local tool-using turns (Ollama's own default is only 4096,
# too small once file contents or web pages are in the conversation).
OLLAMA_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "16384"))

# --- Agent tools ---
BRAVE_API_KEY = os.getenv("BRAVE_API_KEY", "").strip()
# Runtime settings written by the settings UI (API keys of external models live here).
SETTINGS_PATH = Path(os.getenv("SETTINGS_PATH", str(PROJECT_DIR / "data" / "settings.json")))

# Local access token shared with the Electron app (see backend/auth.py).
AUTH_TOKEN_PATH = Path(os.getenv("AUTH_TOKEN_PATH", str(PROJECT_DIR / "data" / "auth_token")))

# Copy of the backend console (see backend/logfile.py). Empty = don't write a file.
BACKEND_LOG_PATH = os.getenv("BACKEND_LOG_PATH", str(PROJECT_DIR / "logs" / "backend.log")).strip()

# Google (Calendar / Gmail) — an OAuth client of type "Desktop app" with
# "Use this client for an AI-powered agent" ticked. Blank = Google not offered.
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
# The user's Google refresh token after they connect (never commit this file).
GOOGLE_TOKEN_PATH = Path(os.getenv("GOOGLE_TOKEN_PATH", str(PROJECT_DIR / "data" / "google_token.json")))

# User-added MCP servers (same format as Claude Desktop's "mcpServers").
MCP_SERVERS_PATH = Path(os.getenv("MCP_SERVERS_PATH", str(PROJECT_DIR / "data" / "mcp_servers.json")))

# --- Cloud LLM (LLM_PROVIDER=cloud) ---
# Any OpenAI-compatible endpoint: OpenAI / DeepSeek / OpenRouter / Groq / Qwen …
# Sends conversation to an external service — needs internet, costs money,
# and is no longer local/private.
# .strip() so a stray space in .env (e.g. a trailing space after the URL)
# doesn't produce a malformed request.
CLOUD_API_KEY  = os.getenv("CLOUD_API_KEY",  "").strip()
CLOUD_BASE_URL = os.getenv("CLOUD_BASE_URL", "https://api.openai.com/v1").strip()
CLOUD_MODEL    = os.getenv("CLOUD_MODEL",    "gpt-4o-mini").strip()

# --- Vision (on-demand perception) ---
# CDP endpoint of the user's browser for DOM-based perception (highest
# priority). Requires the browser launched with --remote-debugging-port.
VISION_CDP_URL   = os.getenv("VISION_CDP_URL", "http://localhost:9222")
# Seconds a capture stays cached while the same window is in focus.
VISION_CACHE_TTL = float(os.getenv("VISION_CACHE_TTL", "5"))

# --- TTS ---
TTS_PROVIDER = os.getenv("TTS_PROVIDER", "cloud")
# CosyVoice2 fukalos inference server (runs in WSL cosyvoice conda env).
COSYVOICE_TTS_URL = os.getenv("COSYVOICE_TTS_URL", "http://localhost:9880/tts")

# --- STT (speech-to-text, voice input) ---
STT_PROVIDER = os.getenv("STT_PROVIDER", "whisper")
# faster-whisper runs on the CPU by default to stay off the already-tight GPU
# (CosyVoice2 + Ollama). int8 keeps the small model fast enough for short clips.
WHISPER_MODEL_SIZE   = os.getenv("WHISPER_MODEL_SIZE",   "small")
WHISPER_DEVICE       = os.getenv("WHISPER_DEVICE",       "cpu")
WHISPER_COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8")
# Transcription language. "zh" for the Chinese-primary butler; "" = auto-detect.
WHISPER_LANGUAGE     = os.getenv("WHISPER_LANGUAGE",     "zh")
# Biases the decoder toward these words (proper nouns whisper otherwise mangles,
# e.g. the name 芙寧娜). Treated as prior context; keep it short. "" disables.
WHISPER_INITIAL_PROMPT = os.getenv("WHISPER_INITIAL_PROMPT", "芙寧娜、芙卡洛斯")

# --- Audio cache ---
AUDIO_CACHE_DIR = Path(os.getenv("AUDIO_CACHE_DIR", str(PROJECT_DIR / "cache" / "audio")))

# --- Memory / Obsidian ---
OBSIDIAN_VAULT_PATH = os.getenv("OBSIDIAN_VAULT_PATH", "")
EMBED_MODEL         = os.getenv("EMBED_MODEL",         "nomic-embed-text")
# Remote OpenAI-compatible embeddings API (e.g. bge-m3). When EMBED_API_BASE_URL
# is set, memory text is sent there instead of the local Ollama EMBED_MODEL.
EMBED_API_BASE_URL  = os.getenv("EMBED_API_BASE_URL", "").strip()
EMBED_API_KEY       = os.getenv("EMBED_API_KEY", "").strip()
EMBED_API_MODEL     = os.getenv("EMBED_API_MODEL", "").strip()
CHROMA_DB_PATH      = Path(os.getenv("CHROMA_DB_PATH", str(PROJECT_DIR / "data" / "chroma")))
# Layered memory (phase 3): entities, relations, facts, episodes.
MEMORY_DB_PATH      = Path(os.getenv("MEMORY_DB_PATH", str(PROJECT_DIR / "data" / "memory.db")))

# --- Persona cards (phase 4): one JSON file per card ---
PERSONAS_DIR = Path(os.getenv("PERSONAS_DIR", str(PROJECT_DIR / "data" / "personas")))

# --- Chat conversations (SQLite) ---
CONVERSATIONS_DB_PATH = Path(os.getenv("CONVERSATIONS_DB_PATH", str(PROJECT_DIR / "data" / "conversations.db")))
