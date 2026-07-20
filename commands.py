import asyncio
import logging
from typing import Optional

logger = logging.getLogger("commands")


HELP_TEXT = """**OpenCode WeChat 网关命令列表**

**会话管理:**
- `/help` — 显示此帮助
- `/new` — 创建新会话
- `/sessions` — 列出所有会话
- `/switch <id>` — 切换到指定会话
- `/status` — 查看当前会话状态

**AI 控制:**
- `/mode plan` — 切换到 Plan 模式 (只出方案,不改代码)
- `/mode build` — 切换到 Build 模式 (执行代码更改)
- `/abort` — 中止当前正在进行的 AI 任务
- `/undo` — 撤销最近一次操作

**文件/目录:**
- `/dir <path>` — 切换工作目录 (需确认)

**系统:**
- `/reload` — 重新加载配置
"""


class CommandHandler:
    def __init__(self, opencode_client, session_manager, config):
        self.oc = opencode_client
        self.sessions = session_manager
        self.config = config

    async def handle(self, user_id: str, text: str) -> Optional[str]:
        if not text.startswith("/"):
            return None

        parts = text.strip().split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1] if len(parts) > 1 else ""

        session_id = self.sessions.get_session(user_id)

        handlers = {
            "/help": lambda: HELP_TEXT,
            "/new": lambda: self._cmd_new(user_id),
            "/sessions": lambda: self._cmd_sessions(),
            "/switch": lambda: self._cmd_switch(user_id, arg),
            "/status": lambda: self._cmd_status(session_id),
            "/mode": lambda: self._cmd_mode(session_id, arg),
            "/abort": lambda: self._cmd_abort(session_id),
            "/undo": lambda: self._cmd_undo(session_id),
            "/dir": lambda: self._cmd_dir(user_id, session_id, arg),
            "/reload": lambda: self._cmd_reload(),
        }

        handler = handlers.get(cmd)
        if handler:
            result = handler()
            if asyncio.iscoroutine(result):
                return await result
            return result
        return f"未知命令: {cmd}\n发送 /help 查看可用命令。"

    async def _cmd_new(self, user_id: str) -> str:
        session_id = await self.oc.create_session(f"WeChat-{user_id[:8]}")
        if session_id:
            self.sessions.create_new_session(user_id, session_id)
            return f"✅ 已创建新会话: `{session_id[:8]}...`"
        return "❌ 创建会话失败"

    async def _cmd_sessions(self) -> str:
        sessions = self.sessions.list_sessions()
        if not sessions:
            return "暂无会话"
        lines = ["**会话列表:**"]
        for uid, sid in sessions.items():
            lines.append(f"- 用户 `{uid[:8]}...` → 会话 `{sid[:8]}...`")
        return "\n".join(lines)

    async def _cmd_switch(self, user_id: str, arg: str) -> str:
        if not arg:
            return "用法: /switch <session_id>"
        sessions = self.sessions.list_sessions()
        for uid, sid in sessions.items():
            if sid.startswith(arg) or sid == arg:
                self.sessions.set_session(user_id, sid)
                return f"✅ 已切换到会话 `{sid[:8]}...`"
        return f"❌ 未找到匹配的会话: {arg}"

    async def _cmd_status(self, session_id: Optional[str]) -> str:
        if not session_id:
            return "当前无活跃会话"
        session = await self.oc.get_session(session_id)
        if not session:
            return "会话不存在或已过期"
        title = session.get("title", "无标题")
        created = session.get("createdAt", session.get("created_at", "unknown"))
        return f"**会话状态**\nID: `{session_id[:8]}...`\n标题: {title}\n创建时间: {created}"

    async def _cmd_mode(self, session_id: Optional[str], arg: str) -> str:
        if not session_id:
            return "当前无活跃会话, 请先发送 /new 创建"
        if arg not in ("plan", "build"):
            return "用法: /mode plan|build"
        result = await self.oc.switch_mode(session_id, arg)
        if result.get("error"):
            return f"❌ 切换模式失败: {result.get('text', '')}"
        return f"✅ 已切换到 **{arg.capitalize()}** 模式"

    async def _cmd_abort(self, session_id: Optional[str]) -> str:
        if not session_id:
            return "当前无活跃会话"
        ok = await self.oc.abort_session(session_id)
        return "✅ 已中止任务" if ok else "❌ 中止失败"

    async def _cmd_undo(self, session_id: Optional[str]) -> str:
        if not session_id:
            return "当前无活跃会话"
        result = await self.oc.revert(session_id)
        return "✅ 已撤销" if not result.get("error") else "❌ 撤销失败"

    async def _cmd_dir(self, user_id: str, session_id: Optional[str], arg: str) -> str:
        if not arg:
            return "用法: /dir <绝对路径>"
        if not session_id:
            return "当前无活跃会话, 请先发送 /new 创建"
        self._pending_dir_confirms[user_id] = arg
        return (
            f"⚠️ 请求切换工作目录到:\n`{arg}`\n"
            f"当前允许的目录: `{self.config.opencode_project_dir}`\n"
            f"回复 **y** 确认, **n** 拒绝"
        )

    async def _cmd_reload(self) -> str:
        try:
            self.config.reload()
            return "✅ 配置已重新加载"
        except Exception as e:
            return f"❌ 加载配置失败: {e}"

    _pending_dir_confirms: dict[str, str] = {}

    async def handle_dir_confirm(self, user_id: str, response: str) -> Optional[str]:
        path = self._pending_dir_confirms.pop(user_id, None)
        if not path:
            return None
        if response.lower() in ("y", "yes"):
            ok = await self.oc.set_project(path)
            if ok:
                return f"✅ 工作目录已切换到: `{path}`"
            return f"❌ 切换目录失败"
        return "❌ 已拒绝目录切换"
