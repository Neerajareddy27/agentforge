"""Public demo mode (AGENTFORGE_DEMO=1): visitors get a read-only workspace and a capped amount of chat.

The demo runs on the owner's model key, so every write is refused and chat is limited per visitor session and per
day overall. Counters live in memory: a restart resets them, which is fine for a demo (and a restart is rare)."""

import os
import re
import threading
from datetime import date

ENABLED = os.getenv("AGENTFORGE_DEMO") == "1"
DEMO_EMAIL = os.getenv("AGENTFORGE_DEMO_EMAIL", "demo@northwind.example")
SESSION_CHATS = int(os.getenv("AGENTFORGE_DEMO_SESSION_CHATS", "10"))
DAILY_CHATS = int(os.getenv("AGENTFORGE_DEMO_DAILY_CHATS", "60"))
MAX_MESSAGE_CHARS = 400

# the only writes a demo visitor may make
_ALLOWED_WRITES = [re.compile(p) for p in (r"^/api/auth/(demo|logout)$", r"^/api/agents/\d+/chat$")]

_lock = threading.Lock()
_day = [date.today()]
_total = [0]
_per_session: dict[str, int] = {}


def write_allowed(method: str, path: str) -> bool:
    return method in ("GET", "HEAD", "OPTIONS") or any(p.match(path) for p in _ALLOWED_WRITES)


def take_chat(session_key: str) -> str | None:
    """Count one chat; return why it is refused, or None if allowed."""
    with _lock:
        if _day[0] != date.today():
            _day[0], _total[0] = date.today(), 0
            _per_session.clear()
        if _total[0] >= DAILY_CHATS:
            return "The live demo has used today's chat budget. It resets tomorrow; or run AgentForge yourself (see GitHub)."
        if _per_session.get(session_key, 0) >= SESSION_CHATS:
            return f"Demo visitors can send {SESSION_CHATS} messages a day. Run AgentForge yourself for unlimited use."
        _total[0] += 1
        _per_session[session_key] = _per_session.get(session_key, 0) + 1
        return None


def remaining(session_key: str) -> int:
    with _lock:
        return max(0, min(SESSION_CHATS - _per_session.get(session_key, 0), DAILY_CHATS - _total[0]))
