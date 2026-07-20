#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SYSTEMD_USER_DIR="$HOME/.config/systemd/user"

echo "=== OpenCode WeChat Gateway Install ==="
echo ""

# Create virtual environment if not exists
if [ ! -f "$SCRIPT_DIR/../.venv/bin/python3" ]; then
    echo "[1/4] Creating Python virtual environment..."
    python3 -m venv "$SCRIPT_DIR/../.venv"
    "$SCRIPT_DIR/../.venv/bin/pip" install -r "$SCRIPT_DIR/../requirements.txt" -q
    echo "  Done"
else
    echo "[1/4] Virtual environment already exists"
fi

# Create systemd user directory
echo "[2/4] Installing systemd user units..."
mkdir -p "$SYSTEMD_USER_DIR"
cp "$SCRIPT_DIR/opencode-server.service" "$SYSTEMD_USER_DIR/"
cp "$SCRIPT_DIR/opencode-wechat.service" "$SYSTEMD_USER_DIR/"
systemctl --user daemon-reload
echo "  Done"

# Check if WeChat credentials exist
echo "[3/4] Checking WeChat credentials..."
CONFIG="$SCRIPT_DIR/../config.yaml"
if grep -q 'account_id: ""' "$CONFIG" 2>/dev/null || ! grep -q 'account_id: ' "$CONFIG" 2>/dev/null; then
    echo "  No WeChat credentials found."
    echo "  Run ./scripts/login.sh to scan the QR code."
else
    echo "  WeChat credentials found"
fi

# Enable services
echo "[4/4] Enabling services..."
systemctl --user enable opencode-server.service
systemctl --user enable opencode-wechat.service
echo "  Done"

echo ""
echo "=== Installation complete ==="
echo ""
echo "Start the gateway:"
echo "  systemctl --user start opencode-wechat"
echo ""
echo "View logs:"
echo "  journalctl --user -u opencode-wechat -f"
echo ""
echo "First-time setup (if not logged in yet):"
echo "  ./scripts/login.sh"
