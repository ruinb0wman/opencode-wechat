# OpenCode WeChat Gateway — Agent Guide

## Prerequisite

`opencode serve --port 4096 --hostname 127.0.0.1` must be running. The gateway waits up to 60s in `setup()` for it, then exits if unreachable.

## Entrypoint

`gateway.py` — single async (`asyncio`, `aiohttp`) process. No monorepo, no web framework.

## Dev commands

| Action | Command |
|---|---|
| Dev run | `./run.sh` (creates venv, runs gateway) |
| QR login | `./scripts/login.sh` |
| Install systemd | `./scripts/install.sh` |
| Manual run | `.venv/bin/python3 gateway.py` |

## Config

- `config.yaml` is the source of truth. **It is auto-overwritten** when the app saves credentials (login step, gateway startup). Hand-editing `account_id` or `token` will be lost on next save.
- `config.json` is unrelated (OpenCode project metadata).
- Env overrides: `OPENCODE_SERVER_URL` (default `http://localhost:4096`), `OPENCODE_PROJECT_DIR`.

## Systemd (user-level)

```bash
systemctl --user start/stop/restart/status opencode-wechat
journalctl --user -u opencode-wechat -f
```

`opencode-wechat.service` `Requires=opencode-server.service`.

## Architecture

```
iLink long-poll → process message → opencode prompt_async → SSE /event → poll session → deliver response
```

- Messages: `ilink_client.py` → long-poll GET /getupdates with sync_buf
- AI requests: `opencode_client.py` → POST `/session/{id}/prompt_async` (non-blocking)
- Events: SSE client listens on `/event`; dispatches `permission.updated`, `permission.asked` (route to user for y/n/ya), `session.idle`/`session.status` (fetch result), `session.error`
- Permission responses: POST `/session/{id}/permissions/{perm_id}`

## Quirks

- **No tests, no lint, no typechecking** — pure runtime project. Don't run `pytest`, `ruff`, `mypy`.
- **Message size limit**: 2000 chars; auto-split at paragraph/line boundaries with 1.5s delay between chunks.
- **DM policies**: `open`, `allowlist` (default), `disabled`, `pairing` (`pairing` behaves like `open` in code).
- **Default agent mode**: `plan` (set per-user in `user_modes.json`).
- **Persistence**: JSON files in `~/.opencode-wechat/` — `user_sessions.json`, `context_tokens.json`, `user_modes.json`, `sync_buf.json`.
- **`send_chunk_retries: 4a`** in config.yaml is likely a typo (should be int). This project does not validate config types.
- **Duplicated `poll_info` assignment** in `gateway.py:234-248` — the first dict is immediately replaced by a second that adds `events` + `event_ready`. No functional bug, just dead code.
