import asyncio
import json
import logging
import secrets
import time
import uuid
from pathlib import Path
from typing import Optional

import aiohttp

logger = logging.getLogger("ilink")

ILINK_BASE_URL = "https://ilinkai.weixin.qq.com"
ILINK_APP_ID = "bot"
CHANNEL_VERSION = "2.2.0"
CLIENT_VERSION = (2 << 16) | (2 << 8) | 0

MAX_MESSAGE_LENGTH = 2000
LONG_POLL_TIMEOUT_MS = 35000

SEND_CHUNK_DELAY = 1.5
SEND_CHUNK_RETRIES = 4


ITEM_TEXT = 1
ITEM_IMAGE = 2
ITEM_VOICE = 3
ITEM_FILE = 4
ITEM_VIDEO = 5


class QRLoginState:
    WAIT = "wait"
    SCANNED = "scaned"
    CONFIRMED = "confirmed"
    EXPIRED = "expired"
    SCANNED_REDIRECT = "scaned_but_redirect"


class WeChatSession:
    def __init__(self, account_id: str, token: str, base_url: str = ILINK_BASE_URL):
        self.account_id = account_id
        self.token = token
        self.base_url = base_url
        self.sync_buf: Optional[str] = None
        self.context_tokens: dict[str, str] = {}
        self._client: Optional[aiohttp.ClientSession] = None
        self._typing_ticket: Optional[str] = None
        self._typing_ticket_expiry: float = 0

    @property
    def _headers(self) -> dict:
        uin = str(secrets.randbelow(2**32))
        return {
            "Authorization": f"Bearer {self.token}",
            "AuthorizationType": "ilink_bot_token",
            "X-WECHAT-UIN": uin,
            "iLink-App-Id": ILINK_APP_ID,
            "iLink-App-ClientVersion": str(CLIENT_VERSION),
            "Content-Type": "application/json",
        }

    async def _request(self, endpoint: str, payload: dict = None) -> dict:
        if self._client is None:
            self._client = aiohttp.ClientSession(
                base_url=self.base_url,
                headers=self._headers,
            )
        if payload is None:
            payload = {}
        payload.setdefault("base_info", {"channel_version": CHANNEL_VERSION})

        url = f"ilink/bot/{endpoint}"
        async with self._client.post(url, json=payload) as resp:
            data = await resp.json(content_type=None)
            if isinstance(data, dict):
                ret = data.get("ret", data.get("errcode", 0))
                if ret != 0 and ret != -14:
                    logger.warning("iLink API error [%s]: %s", endpoint, data.get("errmsg", data))
            return data

    async def get_updates(self, timeout_ms: int = LONG_POLL_TIMEOUT_MS) -> list[dict]:
        payload = {
            "get_updates_buf": self.sync_buf or "",
            "base_info": {"channel_version": CHANNEL_VERSION},
        }
        data = await self._request("getupdates", payload)
        if isinstance(data, dict):
            msgs = data.get("msgs") or data.get("messages") or []
            if data.get("get_updates_buf"):
                self.sync_buf = data["get_updates_buf"]
            return msgs
        return []

    async def send_message(
        self,
        to_user: str,
        text: str,
        context_token: Optional[str] = None,
    ) -> bool:
        if len(text) > MAX_MESSAGE_LENGTH:
            return await self._send_split(to_user, text, context_token)

        message = {
            "from_user_id": "",
            "to_user_id": to_user,
            "client_id": f"opencode-wechat-{uuid.uuid4().hex[:8]}",
            "message_type": 2,
            "message_state": 2,
            "item_list": [{"type": ITEM_TEXT, "text_item": {"text": text}}],
        }
        if context_token:
            message["context_token"] = context_token

        payload = {"msg": message, "base_info": {"channel_version": CHANNEL_VERSION}}
        data = await self._request("sendmessage", payload)
        ret = data.get("ret", data.get("errcode", 0)) if isinstance(data, dict) else -1
        if ret == -14:
            logger.warning("Session expired, retrying without context_token")
            message.pop("context_token", None)
            data = await self._request("sendmessage", {"msg": message, "base_info": {"channel_version": CHANNEL_VERSION}})
            ret = data.get("ret", data.get("errcode", 0)) if isinstance(data, dict) else -1
        return ret == 0

    async def _send_split(self, to_user: str, text: str, context_token: Optional[str] = None) -> bool:
        chunks = self._split_text(text)
        ok = True
        for i, chunk in enumerate(chunks):
            ok = ok and await self.send_message(to_user, chunk, context_token if i == 0 else None)
            await asyncio.sleep(SEND_CHUNK_DELAY)
        return ok

    def _split_text(self, text: str) -> list[str]:
        if len(text) <= MAX_MESSAGE_LENGTH:
            return [text]

        chunks = []
        while text:
            if len(text) <= MAX_MESSAGE_LENGTH:
                chunks.append(text)
                break
            split_at = text.rfind("\n\n", 0, MAX_MESSAGE_LENGTH)
            if split_at == -1:
                split_at = text.rfind("\n", 0, MAX_MESSAGE_LENGTH)
            if split_at == -1:
                split_at = MAX_MESSAGE_LENGTH
            chunks.append(text[:split_at])
            text = text[split_at:].lstrip("\n")
        return chunks

    async def _ensure_typing_ticket(self):
        if self._typing_ticket and time.time() < self._typing_ticket_expiry:
            return
        try:
            data = await self._request("getconfig", {"base_info": {"channel_version": CHANNEL_VERSION}})
            if isinstance(data, dict):
                ticket = data.get("typing_ticket")
                if ticket:
                    self._typing_ticket = ticket
                    self._typing_ticket_expiry = time.time() + 600
        except Exception:
            pass

    async def send_typing(self, to_user: str, typing: bool = True):
        await self._ensure_typing_ticket()
        typ = 1 if typing else 2
        payload = {
            "to_user_id": to_user,
            "status": typ,
            "base_info": {"channel_version": CHANNEL_VERSION},
        }
        if self._typing_ticket:
            payload["typing_ticket"] = self._typing_ticket
        elif typing:
            return
        await self._request("sendtyping", payload)

    async def send_media(self, to_user: str, file_bytes: bytes, media_type: int, file_name: str = "") -> bool:
        import hashlib
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.hazmat.primitives import padding

        aes_key = secrets.token_bytes(16)
        raw_size = len(file_bytes)

        padder = padding.PKCS7(128).padder()
        padded = padder.update(file_bytes) + padder.finalize()

        cipher = Cipher(algorithms.AES(aes_key), modes.ECB())
        encryptor = cipher.encryptor()
        ciphertext = encryptor.update(padded) + encryptor.finalize()

        raw_md5 = hashlib.md5(file_bytes).hexdigest()

        upload_payload = {
            "filekey": file_name or f"file_{int(time.time())}",
            "media_type": media_type,
            "to_user_id": to_user,
            "rawsize": raw_size,
            "rawfilemd5": raw_md5,
            "filesize": len(ciphertext),
            "aeskey_hex": aes_key.hex(),
            "no_need_thumb": True,
            "base_info": {"channel_version": CHANNEL_VERSION},
        }
        upload_data = await self._request("getuploadurl", upload_payload)
        if not isinstance(upload_data, dict):
            return False

        upload_url = upload_data.get("upload_full_url") or upload_data.get("upload_param")
        if not upload_url:
            logger.error("No upload URL from iLink")
            return False

        async with aiohttp.ClientSession() as session:
            async with session.post(
                upload_url, data=ciphertext, headers={"Content-Type": "application/octet-stream"}
            ) as resp:
                if resp.status != 200:
                    logger.error("CDN upload failed: %d", resp.status)
                    return False
                encrypted_param = resp.headers.get("x-encrypted-param", "")

        aes_key_b64 = __import__("base64").b64encode(aes_key.hex().encode("ascii")).decode("ascii")

        type_map = {1: "image_item", 2: "video_item", 3: "file_item", 4: "voice_item"}
        item_key = type_map.get(media_type, "file_item")
        media_item = {
            "type": media_type,
            item_key: {
                "media": {
                    "encrypt_query_param": encrypted_param,
                    "aes_key": aes_key_b64,
                    "encrypt_type": 1,
                },
                "file_name": file_name,
            },
        }
        if media_type == ITEM_IMAGE:
            media_item[item_key]["mid_size"] = len(ciphertext)

        message = {
            "from_user_id": "",
            "to_user_id": to_user,
            "client_id": f"opencode-wechat-{uuid.uuid4().hex[:8]}",
            "message_type": 2,
            "message_state": 2,
            "item_list": [media_item],
        }
        payload = {"msg": message, "base_info": {"channel_version": CHANNEL_VERSION}}
        data = await self._request("sendmessage", payload)
        ret = data.get("ret", data.get("errcode", 0)) if isinstance(data, dict) else -1
        return ret == 0

    async def close(self):
        if self._client:
            await self._client.close()
            self._client = None


async def qr_login(base_url: str = ILINK_BASE_URL) -> Optional[WeChatSession]:
    import qrcode
    from PIL import Image

    logger.info("Requesting QR code from iLink...")
    qr_url = f"{base_url}/ilink/bot/get_bot_qrcode?bot_type=3"
    async with aiohttp.ClientSession() as session:
        async with session.get(qr_url) as resp:
            data = await resp.json(content_type=None)
            if not isinstance(data, dict):
                logger.error("Invalid QR response")
                return None
            qrcode_val = data.get("qrcode")
            qr_img_content = data.get("qrcode_img_content")
            if not qrcode_val or not qr_img_content:
                logger.error("No qrcode in response: %s", data)
                return None

            logger.info("QR code obtained! Scan with WeChat:")
            print(f"\nQR Code URL: {qr_img_content}\n")

            qr = qrcode.QRCode(border=1)
            qr.add_data(qr_img_content)
            qr.print_ascii(invert=True)

            redirect_host = None
            refresh_count = 0
            max_refresh = 3

            while True:
                status_url = f"{base_url}/ilink/bot/get_qrcode_status"
                params = {"qrcode": qrcode_val}
                if redirect_host:
                    params["redirect_host"] = redirect_host

                async with session.get(status_url, params=params) as resp:
                    status_data = await resp.json(content_type=None)
                    if not isinstance(status_data, dict):
                        await asyncio.sleep(2)
                        continue

                    status = status_data.get("status", "wait")
                    if status == QRLoginState.WAIT:
                        await asyncio.sleep(1.5)
                    elif status == QRLoginState.SCANNED:
                        logger.info("QR code scanned! Confirm on your phone...")
                        await asyncio.sleep(2)
                    elif status == QRLoginState.CONFIRMED:
                        account_id = status_data.get("ilink_bot_id")
                        token = status_data.get("bot_token")
                        new_base = status_data.get("baseurl", base_url)
                        if account_id and token:
                            logger.info("Login successful! account_id=%s", account_id)
                            return WeChatSession(account_id, token, new_base)
                        logger.error("Login confirmed but missing credentials: %s", status_data)
                        return None
                    elif status == QRLoginState.SCANNED_REDIRECT:
                        redirect_host = status_data.get("redirect_host")
                        logger.info("Redirecting to: %s", redirect_host)
                    elif status == QRLoginState.EXPIRED:
                        refresh_count += 1
                        if refresh_count > max_refresh:
                            logger.error("QR code expired too many times")
                            return None
                        logger.info("QR expired, refreshing...")
                        async with session.get(qr_url) as refresh_resp:
                            refresh_data = await refresh_resp.json(content_type=None)
                            qrcode_val = refresh_data.get("qrcode")
                            qr_img_content = refresh_data.get("qrcode_img_content")
                            if qrcode_val and qr_img_content:
                                qr = qrcode.QRCode(border=1)
                                qr.add_data(qr_img_content)
                                qr.print_ascii(invert=True)
                        await asyncio.sleep(1)
                    else:
                        await asyncio.sleep(2)
