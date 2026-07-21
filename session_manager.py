import json
import logging
import os
from pathlib import Path
from typing import Optional

logger = logging.getLogger("sessions")


class SessionManager:
    def __init__(self, data_dir: str):
        self.data_dir = Path(os.path.expanduser(data_dir))
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._sessions_path = self.data_dir / "user_sessions.json"
        self._context_tokens_path = self.data_dir / "context_tokens.json"
        self._user_modes_path = self.data_dir / "user_modes.json"
        self._sync_buf_path = self.data_dir / "sync_buf.json"
        self._user_sessions: dict[str, str] = {}
        self._context_tokens: dict[str, str] = {}
        self._user_modes: dict[str, str] = {}
        self._sync_buf: Optional[str] = None
        self._load()

    def _load(self):
        if self._sessions_path.exists():
            try:
                with open(self._sessions_path) as f:
                    self._user_sessions = json.load(f)
            except (json.JSONDecodeError, OSError) as e:
                logger.warning("Failed to load sessions: %s", e)

        if self._context_tokens_path.exists():
            try:
                with open(self._context_tokens_path) as f:
                    self._context_tokens = json.load(f)
            except (json.JSONDecodeError, OSError) as e:
                logger.warning("Failed to load context tokens: %s", e)

        if self._user_modes_path.exists():
            try:
                with open(self._user_modes_path) as f:
                    self._user_modes = json.load(f)
            except (json.JSONDecodeError, OSError) as e:
                logger.warning("Failed to load user modes: %s", e)

        if self._sync_buf_path.exists():
            try:
                with open(self._sync_buf_path) as f:
                    self._sync_buf = json.load(f).get("buf")
            except (json.JSONDecodeError, OSError) as e:
                logger.warning("Failed to load sync buf: %s", e)

    def _save_sessions(self):
        with open(self._sessions_path, "w") as f:
            json.dump(self._user_sessions, f, indent=2)

    def _save_context_tokens(self):
        with open(self._context_tokens_path, "w") as f:
            json.dump(self._context_tokens, f, indent=2)

    def save_sync_buf(self, buf: str):
        self._sync_buf = buf
        with open(self._sync_buf_path, "w") as f:
            json.dump({"buf": buf}, f, indent=2)

    def get_sync_buf(self) -> Optional[str]:
        return self._sync_buf

    def get_session(self, user_id: str) -> Optional[str]:
        return self._user_sessions.get(user_id)

    def set_session(self, user_id: str, session_id: str):
        self._user_sessions[user_id] = session_id
        self._save_sessions()

    def get_context_token(self, user_id: str) -> Optional[str]:
        return self._context_tokens.get(user_id)

    def set_context_token(self, user_id: str, token: str):
        self._context_tokens[user_id] = token
        self._save_context_tokens()

    def create_new_session(self, user_id: str, session_id: str):
        self.set_session(user_id, session_id)
        self._context_tokens.pop(user_id, None)
        self._save_context_tokens()

    def clear_sessions(self):
        self._user_sessions.clear()
        self._save_sessions()

    def list_sessions(self) -> dict[str, str]:
        return dict(self._user_sessions)

    def remove_user(self, user_id: str):
        self._user_sessions.pop(user_id, None)
        self._context_tokens.pop(user_id, None)
        self._user_modes.pop(user_id, None)
        self._save_sessions()
        self._save_context_tokens()
        self._save_modes()

    def get_mode(self, user_id: str) -> str:
        return self._user_modes.get(user_id, "plan")

    def set_mode(self, user_id: str, mode: str):
        self._user_modes[user_id] = mode
        self._save_modes()

    def _save_modes(self):
        with open(self._user_modes_path, "w") as f:
            json.dump(self._user_modes, f, indent=2)
