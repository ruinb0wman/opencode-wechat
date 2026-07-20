#!/bin/bash
set -e

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$PROJECT_DIR/.venv"

if [ ! -f "$VENV/bin/python3" ]; then
    echo "Creating virtual environment..."
    python3 -m venv "$VENV"
    "$VENV/bin/pip" install -r "$PROJECT_DIR/requirements.txt" -q
fi

echo "=== OpenCode WeChat Login ==="
echo ""
echo "Scan the QR code with WeChat to log in."
echo ""

cd "$PROJECT_DIR"
exec "$VENV/bin/python3" -c "
import asyncio
import sys
sys.path.insert(0, '.')
from ilink_client import qr_login
from config import config

wx = asyncio.run(qr_login())
if wx:
    config.wechat_account_id = wx.account_id
    config.wechat_token = wx.token
    print('')
    print('Login successful! Credentials saved to config.yaml')
    print('Bot account ID: ' + wx.account_id)
    print('')
    print('Next: get your WeChat user ID')
    print('  1. Set dm_policy to \"open\" in config.yaml')
    print('  2. systemctl --user start opencode-wechat')
    print('  3. Send any message to the bot from WeChat')
    print('  4. Check logs: journalctl --user -u opencode-wechat --since \"1 min ago\"')
    print('  5. Look for \"from_user_id\" and add it to allowed_users in config.yaml')
    print('')
    print('Or run: journalctl --user -u opencode-wechat -f')
else:
    print('Login failed')
    sys.exit(1)
"
