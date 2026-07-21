import asyncio
import json
import logging
import os
import shutil
import signal
import sys
from pathlib import Path
from typing import Optional

import aiohttp

from config import config
from ilink_client import (
    ILINK_BASE_URL,
    ITEM_IMAGE,
    ITEM_FILE,
    ITEM_VOICE,
    ITEM_VIDEO,
    WeChatSession,
    qr_login,
)
from opencode_client import OpenCodeClient
from session_manager import SessionManager
from commands import CommandHandler, HELP_TEXT

logger = logging.getLogger("gateway")


class Gateway:
    def __init__(self):
        oc_url = os.environ.get("OPENCODE_SERVER_URL") or config.opencode_base_url
        oc_password = os.environ.get("OPENCODE_SERVER_PASSWORD") or config.opencode_password
        self.oc = OpenCodeClient(
            base_url=oc_url,
            password=oc_password,
        )
        self.sessions = SessionManager(config.data_dir)
        self.wx: Optional[WeChatSession] = None
        self.cmd_handler = CommandHandler(self.oc, self.sessions, config)
        self._running = False
        self._poll_task: Optional[asyncio.Task] = None
        self._pending_perm: dict[str, tuple[str, str]] = {}
        self._pending_poll: dict[str, dict] = {}
        self._pending_poll_tasks: dict[str, asyncio.Task] = {}
        self._sse_task: Optional[asyncio.Task] = None
        self._oc_process: Optional[asyncio.subprocess.Process] = None

    async def setup(self):
        log_level = getattr(logging, config.log_level.upper(), logging.INFO)
        logging.basicConfig(
            level=log_level,
            format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
            datefmt="%H:%M:%S",
        )

        project_dir = os.environ.get("OPENCODE_PROJECT_DIR") or config.opencode_project_dir

        try:
            opencode_bin = shutil.which("opencode") or os.path.expanduser("~/.bun/bin/opencode")
            self._oc_process = await asyncio.create_subprocess_exec(
                opencode_bin, "serve", "--port", "4096", "--hostname", "127.0.0.1",
                cwd=project_dir if project_dir else None,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            logger.info("OpenCode server started (PID %d)", self._oc_process.pid)
        except (FileNotFoundError, PermissionError) as e:
            logger.info("Could not start OpenCode server: %s", e)

        logger.info("Checking OpenCode server health...")
        healthy = False
        for i in range(30):
            try:
                healthy = await self.oc.health()
            except aiohttp.ClientError:
                healthy = False
            if healthy:
                break
            logger.info("Waiting for OpenCode server (attempt %d/30)...", i + 1)
            await asyncio.sleep(2)

        if not healthy:
            logger.error(
                "OpenCode server not reachable at %s. "
                "Start it with: opencode serve --port 4096",
                config.opencode_base_url,
            )
            sys.exit(1)
        logger.info("OpenCode server is healthy")

        self.sessions.clear_sessions()
        logger.info("Cleared stale session cache (server was restarted)")

        await self.oc.set_project(project_dir)
        logger.info("Project directory set to: %s", config.opencode_project_dir)

        if config.wechat_account_id and config.wechat_token:
            self.wx = WeChatSession(
                account_id=config.wechat_account_id,
                token=config.wechat_token,
                base_url=config.wechat_base_url,
            )
            self.wx.sync_buf = self.sessions.get_sync_buf()
            logger.info("Using saved WeChat credentials for %s", config.wechat_account_id)
        else:
            logger.info("Starting WeChat QR login...")
            self.wx = await qr_login(config.wechat_base_url)
            if not self.wx:
                logger.error("WeChat login failed")
                sys.exit(1)
            config.wechat_account_id = self.wx.account_id
            config.wechat_token = self.wx.token
            logger.info("WeChat credentials saved")

    async def run(self):
        self._running = True
        self._poll_task = asyncio.create_task(self._poll_loop())
        self._sse_task = asyncio.create_task(self._sse_listener())
        logger.info("Gateway started, listening for WeChat messages...")

        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            pass
        finally:
            await self.shutdown()

    async def shutdown(self):
        self._running = False
        if self._poll_task:
            self._poll_task.cancel()
        if self._sse_task:
            self._sse_task.cancel()
        if self._oc_process and self._oc_process.returncode is None:
            self._oc_process.terminate()
            try:
                await asyncio.wait_for(self._oc_process.wait(), timeout=5)
            except asyncio.TimeoutError:
                logger.warning("OpenCode server did not exit, killing...")
                self._oc_process.kill()
                await self._oc_process.wait()
        if self.wx:
            await self.wx.close()
        await self.oc.close()
        logger.info("Gateway shut down")

    def _check_user_allowed(self, user_id: str) -> bool:
        policy = config.wechat_dm_policy
        if policy == "open":
            return True
        if policy == "disabled":
            return False
        if policy == "allowlist":
            return user_id in config.wechat_allowed_users
        if policy == "pairing":
            return True
        return False

    async def _poll_loop(self):
        while self._running:
            try:
                if not self.wx:
                    await asyncio.sleep(5)
                    continue

                messages = await self.wx.get_updates()
                self.sessions.save_sync_buf(self.wx.sync_buf or "")

                for msg in messages:
                    asyncio.create_task(self._process_message(msg))

            except asyncio.CancelledError:
                break
            except aiohttp.ClientError as e:
                logger.warning("Network error in poll: %s", e)
                await asyncio.sleep(5)
            except Exception as e:
                logger.error("Poll error: %s", e, exc_info=True)
                await asyncio.sleep(10)

    def _extract_text(self, msg: dict) -> str:
        item_list = msg.get("item_list") or msg.get("items") or []
        for item in item_list:
            item_type = item.get("type", 0)
            if item_type == 1:
                return item.get("text_item", {}).get("text", "")
        return ""

    def _extract_media(self, msg: dict) -> Optional[tuple[bytes, int, str]]:
        item_list = msg.get("item_list") or msg.get("items") or []
        for item in item_list:
            item_type = item.get("type", 0)
            media_item = item.get("image_item") or item.get("video_item") or item.get("file_item") or item.get("voice_item") or {}
            media = media_item.get("media", {})
            if not media:
                continue
            return media, item_type, media_item.get("file_name", "")
        return None

    async def _process_message(self, msg: dict):
        try:
            from_user = msg.get("from_user_id", "")
            if not from_user:
                return

            context_token = msg.get("context_token", "")
            if context_token:
                self.sessions.set_context_token(from_user, context_token)

            if not self._check_user_allowed(from_user):
                logger.warning(
                    "Blocked unauthorized user '%s'. "
                    "Add this ID to allowed_users in config.yaml to grant access.",
                    from_user,
                )
                return

            logger.info("Message from %s...%s", from_user[:6], from_user[-4:])
            text = self._extract_text(msg) or ""

            # 权限确认回复
            if text.lower().strip() in ("y", "yes", "n", "no", "ya"):
                if await self._handle_permission_response(from_user, text):
                    return

            # 命令
            if text.startswith("/"):
                response = await self.cmd_handler.handle(from_user, text)
                if response:
                    await self._send_to_user(from_user, response)
                return

            # 检查是否有正在进行的 AI 任务
            if from_user in self._pending_poll and not self._pending_poll[from_user].get("done"):
                pinfo = self._pending_poll[from_user]
                if pinfo.get("waiting_for_perm"):
                    await self._send_to_user(from_user, "⏳ 上一个请求正在处理,请稍候...")
                    return
                # 普通处理态：中断上一个请求，保持会话历史中的消息
                task = self._pending_poll_tasks.pop(from_user, None)
                if task and not task.done():
                    task.cancel()
                    await task
                old_sid = pinfo.get("session_id", "")
                if old_sid:
                    await self.oc.abort_session(old_sid)
                self._pending_poll.pop(from_user, None)
                self._pending_perm.pop(from_user, None)
                await self._send_to_user(from_user, "⏹️ 已终止上一个请求")

            # 会话管理
            session_id = self.sessions.get_session(from_user)
            if not session_id:
                session_id = await self.oc.create_session(f"WeChat-{from_user[:8]}")
                if not session_id:
                    await self._send_to_user(from_user, "❌ 创建会话失败")
                    return
                self.sessions.create_new_session(from_user, session_id)
                if config.welcome_message:
                    await self._send_to_user(from_user, config.welcome_message)

            await self.wx.send_typing(from_user, True)

            agent = self.sessions.get_mode(from_user)
            ok = await self.oc.send_message_async(session_id, text, config.opencode_model, agent)
            if not ok:
                await self._send_to_user(from_user, "❌ 发送请求失败")
                await self.wx.send_typing(from_user, False)
                return

            logger.info(
                "→ AI (session: %s, agent: %s) user: %s msg: %.40s",
                session_id[:8], agent, from_user[:8], text,
            )

            poll_info = {
                "session_id": session_id,
                "done": False,
                "waiting_for_perm": False,
                "started_at": __import__("time").time(),
            }
            poll_info = {
                "session_id": session_id,
                "done": False,
                "waiting_for_perm": False,
                "started_at": __import__("time").time(),
                "events": [],
                "event_ready": asyncio.Event(),
            }
            self._pending_poll[from_user] = poll_info
            self._pending_poll_tasks[from_user] = asyncio.create_task(self._poll_session(from_user))

        except Exception as e:
            logger.error("Error processing message: %s", e, exc_info=True)
            try:
                await self._send_to_user(from_user, f"❌ 处理消息时出错: {e}")
            except Exception:
                pass

    async def _sse_listener(self):
        while self._running:
            try:
                async with self.oc._get_sse_session() as session:
                    url = f"{self.oc.base_url}/event"
                    logger.info("SSE listener connecting to /event...")
                    async with session.get(url) as resp:
                        logger.info("SSE listener connected (status %d)", resp.status)
                        while True:
                            line = await resp.content.readline()
                            if not line:
                                break
                            text = line.decode("utf-8", errors="replace").strip()
                            if text.startswith("data: "):
                                try:
                                    data = json.loads(text[6:])
                                    await self._dispatch_sse(data)
                                except json.JSONDecodeError:
                                    pass
            except asyncio.CancelledError:
                break
            except Exception as e:
                if self._running:
                    logger.warning("SSE reconnect (%.40s)", e)
                    await asyncio.sleep(3)

    async def _dispatch_sse(self, data: dict):
        event_type = data.get("type", "")
        props = data.get("properties", {})
        if not event_type or event_type == "server.connected":
            return
        sid = props.get("sessionID", "")
        if not sid:
            return
        logger.debug("SSE: %s sid=%s", event_type, sid[:16])
        for uid, pinfo in list(self._pending_poll.items()):
            if pinfo["session_id"] == sid and not pinfo.get("done"):
                pinfo["events"].append({"type": event_type, "props": props})
                pinfo["event_ready"].set()
                return
        logger.debug("SSE unmatched: %s sid=%s", event_type, sid[:16])

    async def _poll_session(self, user_id: str):
        try:
            pinfo = self._pending_poll.get(user_id)
            if not pinfo:
                return
            session_id = pinfo["session_id"]
            timeout = 900
            logger.info("Poll started for session %s", session_id[:8])

            while True:
                if pinfo.get("done"):
                    return

                if __import__("time").time() - pinfo["started_at"] > timeout:
                    logger.warning("Poll timeout for session %s (%ds)", session_id[:8], timeout)
                    await self._send_to_user(user_id, "⏰ AI 处理超时,请重试")
                    pinfo["done"] = True
                    await self.wx.send_typing(user_id, False)
                    return

                try:
                    await asyncio.wait_for(pinfo["event_ready"].wait(), timeout=5)
                    pinfo["event_ready"].clear()
                except asyncio.TimeoutError:
                    pass

                if pinfo.get("done"):
                    return

                while pinfo["events"]:
                    evt = pinfo["events"].pop(0)
                    evt_type = evt["type"]
                    props = evt["props"]
                    logger.debug("poll handling: %s", evt_type)

                    if evt_type in ("permission.updated", "permission.asked"):
                        logger.info("perm raw: %s", json.dumps(props, indent=2, ensure_ascii=False)[:600])
                        perm_id = props.get("id", "")
                        perm_name = props.get("permission", "unknown")
                        meta = props.get("metadata", {})
                        if isinstance(meta, str):
                            try:
                                meta = json.loads(meta.replace("'", '"'))
                            except json.JSONDecodeError:
                                meta = {}
                        elif not isinstance(meta, dict):
                            meta = {}
                        fp = meta.get("filepath", "")
                        cmd = meta.get("command", "")
                        patterns = props.get("patterns", [])
                        if isinstance(patterns, list) and patterns:
                            pat_str = patterns[0]
                        elif isinstance(patterns, str):
                            pat_str = patterns
                        else:
                            pat_str = ""
                        self._pending_perm[user_id] = (session_id, perm_id)
                        pinfo["waiting_for_perm"] = True
                        lines = [f"⚠️ **{perm_name} 权限请求**"]
                        if cmd:
                            lines.append(f"命令: `{cmd}`")
                        if fp:
                            lines.append(f"文件: `{fp}`")
                        if pat_str:
                            lines.append(f"路径: `{pat_str}`")
                        lines.append("")
                        lines.append("回复 **y** 允许, **n** 拒绝, **ya** 始终允许")
                        await self._send_to_user(user_id, "\n".join(lines))
                        await self.wx.send_typing(user_id, False)

                    elif evt_type == "session.status":
                        inner = props.get("status", {})
                        if isinstance(inner, dict) and inner.get("type") == "idle":
                            logger.info("Session %s idle (%.0fs)", session_id[:8], __import__("time").time() - pinfo["started_at"])
                            await self._deliver_ai_response(user_id, session_id)
                            pinfo["done"] = True
                            await self.wx.send_typing(user_id, False)
                            return

                    elif evt_type == "session.idle":
                        logger.info("Session %s completed (%.0fs)", session_id[:8], __import__("time").time() - pinfo["started_at"])
                        await self._deliver_ai_response(user_id, session_id)
                        pinfo["done"] = True
                        await self.wx.send_typing(user_id, False)
                        return

                    elif evt_type == "session.error":
                        await self._send_to_user(user_id, "❌ AI 处理出错")
                        pinfo["done"] = True
                        await self.wx.send_typing(user_id, False)
                        return

                if pinfo.get("waiting_for_perm"):
                    continue

                status = await self.oc.get_session_status(session_id)
                if status:
                    t = status.get("type", "?")
                    logger.debug("Session %s fallback type=%s", session_id[:8], t)
                    if t == "idle":
                        await self._deliver_ai_response(user_id, session_id)
                        pinfo["done"] = True
                        await self.wx.send_typing(user_id, False)
                        return
                else:
                    logger.info("Session %s fallback: not in status", session_id[:8])

        except asyncio.CancelledError:
            if pinfo is not None:
                pinfo["done"] = True
        except Exception as e:
            logger.error("Poll error for %s: %s", user_id, e, exc_info=True)
            if pinfo is not None:
                pinfo["done"] = True
            await self.wx.send_typing(user_id, False)
        finally:
            self._pending_poll_tasks.pop(user_id, None)

    async def _deliver_ai_response(self, user_id: str, session_id: str):
        messages = await self.oc.get_messages(session_id)
        sent = False
        for msg_data in messages:
            parts = []
            if isinstance(msg_data, dict):
                parts = msg_data.get("parts", [])
            elif isinstance(msg_data, list):
                for item in msg_data:
                    if isinstance(item, dict):
                        parts.extend(item.get("parts", []))
            for part in parts:
                if part.get("type") == "text" and part.get("text", "").strip():
                    await self._send_to_user(user_id, part["text"])
                    sent = True
        if not sent:
            await self._send_to_user(user_id, "✅ AI 处理完成")

    async def _handle_permission_response(self, user_id: str, text: str) -> bool:
        pending = self._pending_perm.pop(user_id, None)
        if not pending:
            return False

        session_id, permission_id = pending
        poll_info = self._pending_poll.get(user_id)

        resp_map = {"y": "once", "yes": "once", "n": "reject", "no": "reject", "ya": "always"}
        action = resp_map.get(text.lower().strip())
        if not action:
            await self._send_to_user(user_id, "请回复 y/n/ya")
            self._pending_perm[user_id] = (session_id, permission_id)
            return True

        ok = await self.oc.respond_permission(session_id, permission_id, action, text.lower().strip() == "ya")

        label = {"once": "允许(一次)", "always": "始终允许", "reject": "拒绝"}
        if ok:
            await self._send_to_user(user_id, f"✅ 已{label.get(action, action)}")
        else:
            await self._send_to_user(user_id, "❌ 发送确认失败")

        if poll_info:
            poll_info["waiting_for_perm"] = False
            poll_info["started_at"] = __import__("time").time()

        return True

    def _format_tool_detail(self, tool: str, inp: dict) -> str:
        if tool == "bash":
            return f"执行命令:\n```bash\n{inp.get('command', '')}\n```"
        elif tool in ("read", "edit", "write"):
            path = inp.get("filePath", inp.get("path", ""))
            return f"操作文件: `{path}`\n操作: {tool}"
        elif tool == "glob":
            return f"搜索文件: `{inp.get('pattern', '')}`"
        elif tool == "grep":
            return f"搜索内容: `{inp.get('pattern', '')}`"
        return f"{tool}: {json.dumps(inp, ensure_ascii=False)[:200]}"

    def _format_permission_request(self, detail: dict) -> str:
        action = detail.get("action", detail.get("type", "未知操作"))
        target = detail.get("target", detail.get("filePath", detail.get("path", "")))
        description = detail.get("description", detail.get("reason", ""))
        lines = ["⚠️ **OpenCode 请求确认:**"]
        lines.append(f"操作: {action}")
        if target:
            lines.append(f"目标: `{target}`")
        if description:
            lines.append(f"说明: {description}")
        lines.append("")
        lines.append("回复 **y** 允许, **n** 拒绝, **ya** 允许并记住")
        return "\n".join(lines)

    async def _send_to_user(self, user_id: str, text: str):
        if not self.wx:
            return
        context_token = self.sessions.get_context_token(user_id)
        await self.wx.send_message(user_id, text, context_token)


async def main():
    gateway = Gateway()
    try:
        await gateway.setup()
        await gateway.run()
    except KeyboardInterrupt:
        logger.info("Interrupted")
    finally:
        await gateway.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
