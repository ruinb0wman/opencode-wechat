# OpenCode WeChat Gateway

通过微信远程控制 OpenCode AI 来管理你的电脑。

```
微信 → iLink API → Gateway → OpenCode Server → AI → 文件/Shell/...
```

## 特性

- **微信扫码登录** — 通过 iLink Bot API 连接个人微信,无需公网 IP
- **远程 AI 编程** — 微信发消息即可让 AI 读写文件、执行命令、重构代码
- **远程确认** — AI 请求权限(文件编辑、Shell 执行等)实时推送到微信让你审批
- **Plan / Build 模式切换** — 让 AI 先出方案,确认后再改代码
- **多会话管理** — 通过 `/new` `/switch` 管理多个上下文会话
- **Systemd 守护** — 开机自启,崩溃自动恢复
- **安全访问** — 用户白名单 + 目录隔离

## 架构

```
┌──────────────┐    iLink Bot API (长轮询)    ┌──────────────────┐
│  微信 App     │ ◄────────────────────────► │  opencode-wechat  │
│  (你的手机)    │    扫码登录 / 收发消息       │  gateway.py       │
└──────────────┘                             └────────┬─────────┘
                                                      │ HTTP API
                                                      ▼
┌──────────────┐    systemd user service    ┌──────────────────┐
│  OpenCode    │ ◄───────────────────────── │  opencode-server  │
│  AI (LLM)    │    项目文件 / Shell 操作     │  (opencode serve) │
└──────────────┘                            └──────────────────┘
```

### 消息流程

```
1. 你在微信发: "帮我重构 src/main.py"
2. Gateway 收到消息,转发给 OpenCode Server
3. OpenCode AI 处理,需要编辑文件 → 发出权限请求
4. Gateway 收到 SSE 事件 → 微信推送: "⚠️ 编辑 src/main.py? 回复 y/n"
5. 你回复 "y" → Gateway 回调 OpenCode 允许执行
6. OpenCode 完成重构 → 回复推送到微信
```

## 项目结构

```
opencode-wechat/
├── gateway.py               # 主程序: iLink + OpenCode 桥接
├── ilink_client.py          # iLink Bot API 客户端
├── opencode_client.py       # OpenCode Server HTTP 客户端
├── session_manager.py       # 用户↔会话映射 (持久化)
├── commands.py              # 自定义命令处理器
├── config.py                # 配置加载器
├── config.yaml              # 配置文件
├── requirements.txt         # Python 依赖
├── run.sh                   # 开发模式启动脚本
├── scripts/
│   ├── login.sh             # 首次扫码登录
│   ├── install.sh           # 一键安装 systemd 服务
│   ├── opencode-server.service   # systemd user unit
│   └── opencode-wechat.service   # systemd user unit
└── README.md
```

## 前置条件

- Python 3.10+
- [OpenCode](https://opencode.ai) 已安装并配置好 API Key (`opencode auth login`)
- 一个个人微信账号
- 可选: `systemctl --user` (使用 systemd 守护)

## 快速开始

### 1. 初始化项目

```bash
cd opencode-wechat
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 2. 启动 OpenCode Server

```bash
opencode serve --port 4096 --hostname 127.0.0.1
```

> 建议后续通过 systemd 自动管理（见下方"安装系统服务"）。

### 3. 微信扫码登录

```bash
./scripts/login.sh
```

首次运行会在终端显示二维码,用微信扫码并确认。凭据自动保存到 `config.yaml`。

### 4. 获取你的微信用户 ID

扫码登录后,你的个人微信 ID **不在登录结果中**(iLink API 不返回),需要在第一次发消息时从日志获取:

**a) 临时放行所有用户**

```yaml
# config.yaml
wechat:
  dm_policy: "open"          # 临时改为 open,允许所有人发消息
```

**b) 启动网关,发一条消息**

```bash
# 开发模式
./run.sh

# 或 systemd
systemctl --user start opencode-wechat
```

在微信里给这个 bot 发送任意消息(如 "hello")。

**c) 从日志复制你的用户 ID**

终端启动的日志中会出现:

```
WARNING Blocked unauthorized user 'wxid_abc123def456'. Add this ID to allowed_users in config.yaml to grant access.
```

或通过 `journalctl` 查看:

```bash
journalctl --user -u opencode-wechat --since "1 min ago"
```

> 你的微信 ID 是类似 `wxid_xxxx` 或 `wx_xxxx` 的一串字符。

**d) 改回白名单模式**

```yaml
# config.yaml
wechat:
  dm_policy: "allowlist"
  allowed_users:
    - "wxid_abc123def456"    # 你的微信用户 ID
```

### 5. 启动网关

```bash
# 开发模式
./run.sh

# 或使用 systemd (推荐)
./scripts/install.sh
systemctl --user start opencode-wechat
```

## 可用命令

在微信中发送以下命令控制 AI:

| 命令 | 功能 |
|------|------|
| `/help` | 显示命令列表 |
| `/new` | 创建新会话 |
| `/sessions` | 列出所有会话 |
| `/switch <id>` | 切换到指定会话 |
| `/status` | 查看当前会话/项目信息 |
| `/mode plan` | 切换到 Plan 模式(只出方案不改代码) |
| `/mode build` | 切换到 Build 模式(执行代码更改) |
| `/abort` | 中止当前 AI 任务 |
| `/undo` | 撤销最近一次修改 |
| `/dir <path>` | 切换工作目录(需确认) |
| `/reload` | 重新加载配置 |

非命令消息会直接发送给 AI 处理。

## 权限确认流程

当 AI 需要执行敏感操作时,网关会推送到微信:

```
⚠️ OpenCode 请求确认:
操作: edit
目标: `src/main.py`
说明: 将 max_retries 从 3 改为 5

回复 y 允许, n 拒绝, ya 允许并记住
```

## 配置文件

`config.yaml` 主要字段:

```yaml
opencode:
  base_url: "http://localhost:4096"    # OpenCode Server 地址
  project_dir: "/path/to/project"      # 工作目录
  password: ""                         # Server 密码 (如需)
  model: ""                            # 默认模型 (可选)

wechat:
  account_id: ""                       # iLink 账号 (自动保存)
  token: ""                            # iLink Token (自动保存)
  base_url: "https://ilinkai.weixin.qq.com"
  dm_policy: "allowlist"               # open / allowlist / disabled
  allowed_users: []                    # 白名单用户 ID
  poll_timeout: 35                     # 长轮询超时(秒)

gateway:
  data_dir: "~/.opencode-wechat"       # 数据持久化目录
  log_level: "INFO"                    # DEBUG / INFO / WARN / ERROR
  welcome_message: "..."               # 新用户欢迎消息
```

## Systemd 服务管理

安装后:

```bash
# 控制
systemctl --user start opencode-wechat      # 启动
systemctl --user stop opencode-wechat       # 停止
systemctl --user restart opencode-wechat    # 重启
systemctl --user status opencode-wechat     # 状态

# 日志
journalctl --user -u opencode-wechat -f     # 实时日志
journalctl --user -u opencode-server -f     # OpenCode 日志

# 开机自启
systemctl --user enable opencode-wechat     # 已由 install.sh 自动启用

# 查看服务文件位置
systemctl --user cat opencode-wechat
```

两个服务的关系:

```
opencode-server.service ──(Requires)──► opencode-wechat.service
   (opencode serve 4096)                   (gateway.py)
```

## 开发调试

```bash
# 手动运行 (不通过 systemd)
OPENCODE_SERVER_URL=http://localhost:4096 \
OPENCODE_PROJECT_DIR=/path/to/project \
.venv/bin/python3 gateway.py

# 查看 OpenCode 日志 (stderr)
opencode serve --port 4096 --log-level DEBUG 2>&1 | head -100
```

## 安全注意事项

- iLink Bot 身份 (`...@im.bot`) 不是完整的个人微信账号,无法被拉进普通微信群
- 建议将 `dm_policy` 设为 `allowlist` 并只添加你自己的微信 ID
- 工作目录默认为项目目录,切换目录需要你在微信确认
- AI 执行 Shell 命令和文件编辑前会请求权限,默认不自动放行

## 许可

MIT License

Copyright (c) 2024

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
