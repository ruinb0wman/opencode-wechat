import asyncio
import json
import logging
from typing import AsyncGenerator, Optional

import aiohttp

logger = logging.getLogger("opencode")


class OpenCodeClient:
    def __init__(self, base_url: str = "http://localhost:4096", password: str = ""):
        self.base_url = base_url.rstrip("/")
        self.password = password
        self._session: Optional[aiohttp.ClientSession] = None
        self._sse_task: Optional[asyncio.Task] = None
        self._permission_handlers: list = []

    @property
    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.password:
            import base64
            creds = base64.b64encode(f"opencode:{self.password}".encode()).decode()
            h["Authorization"] = f"Basic {creds}"
        return h

    def _get_sse_session(self) -> aiohttp.ClientSession:
        timeout = aiohttp.ClientTimeout(total=None, sock_read=None, sock_connect=30)
        return aiohttp.ClientSession(headers=self._headers, timeout=timeout)

    async def _request(self, method: str, path: str, **kwargs) -> dict:
        if self._session is None:
            timeout = aiohttp.ClientTimeout(total=0, sock_read=300, sock_connect=30)
            self._session = aiohttp.ClientSession(headers=self._headers, timeout=timeout)
        url = f"{self.base_url}{path}"
        async with self._session.request(method, url, **kwargs) as resp:
            if resp.status >= 400:
                text = await resp.text()
                logger.error("OpenCode API error [%d] %s: %s", resp.status, path, text[:500])
                return {"error": True, "status": resp.status, "text": text[:500]}
            if resp.content_type == "application/json" or "json" in str(resp.content_type):
                return await resp.json()
            text = await resp.text()
            try:
                return json.loads(text)
            except (json.JSONDecodeError, TypeError):
                return {"data": text}

    async def health(self) -> bool:
        data = await self._request("GET", "/global/health")
        return data.get("healthy", False)

    async def create_session(self, title: str = "") -> str:
        body = {}
        if title:
            body["title"] = title
        data = await self._request("POST", "/session", json=body)
        return data.get("id") or data.get("data", {}).get("id", "")

    async def list_sessions(self) -> list:
        data = await self._request("GET", "/session")
        if isinstance(data, list):
            return data
        return data.get("data", [])

    async def get_session(self, session_id: str) -> Optional[dict]:
        data = await self._request("GET", f"/session/{session_id}")
        if isinstance(data, dict) and "id" in data:
            return data
        return None

    async def send_message(self, session_id: str, text: str, model: str = "") -> dict:
        body = {
            "parts": [{"type": "text", "text": text}],
        }
        if model:
            body["model"] = {"modelID": model}
        data = await self._request("POST", f"/session/{session_id}/message", json=body)
        return data

    async def send_message_async(self, session_id: str, text: str, model: str = "", agent: str = "") -> bool:
        body = {
            "parts": [{"type": "text", "text": text}],
        }
        if model:
            body["model"] = {"modelID": model}
        if agent:
            body["agent"] = agent
        data = await self._request("POST", f"/session/{session_id}/prompt_async", json=body)
        return not data.get("error", False)

    async def get_session_status(self, session_id: str) -> Optional[dict]:
        data = await self._request("GET", "/session/status")
        if isinstance(data, dict):
            return data.get(session_id)
        return None

    async def get_messages(self, session_id: str, limit: int = 1) -> list[dict]:
        data = await self._request("GET", f"/session/{session_id}/message", params={"limit": str(limit)})
        if isinstance(data, list):
            return data
        info = data.get("info", {}) if isinstance(data, dict) else {}
        parts = data.get("parts", []) if isinstance(data, dict) else []
        if info or parts:
            return [{"info": info, "parts": parts}]
        return []

    async def abort_session(self, session_id: str) -> bool:
        data = await self._request("POST", f"/session/{session_id}/abort")
        return data.get("data", True) is True

    async def switch_mode(self, session_id: str, mode: str) -> dict:
        cmd = f"/mode {mode}"
        body = {"command": cmd, "arguments": mode}
        data = await self._request("POST", f"/session/{session_id}/command", json=body)
        return data

    async def revert(self, session_id: str) -> dict:
        data = await self._request("POST", f"/session/{session_id}/unrevert")
        return data

    async def shell(self, session_id: str, command: str) -> dict:
        body = {"command": command}
        data = await self._request("POST", f"/session/{session_id}/shell", json=body)
        return data

    async def read_file(self, path: str) -> Optional[str]:
        data = await self._request("GET", "/file/content", params={"path": path})
        if isinstance(data, dict):
            return data.get("content") or data.get("data", {}).get("content")
        return None

    async def set_project(self, directory: str) -> bool:
        data = await self._request("PATCH", "/config", json={"project_dir": directory})
        return not data.get("error", False)

    async def respond_permission(self, session_id: str, permission_id: str, response: str, remember: bool = False) -> bool:
        body = {"response": response, "remember": remember}
        data = await self._request(
            "POST", f"/session/{session_id}/permissions/{permission_id}", json=body
        )
        if isinstance(data, bool):
            return data
        return not data.get("error", False)

    def get_session(self) -> Optional[aiohttp.ClientSession]:
        return self._session

    async def close(self):
        if self._session:
            await self._session.close()
            self._session = None
