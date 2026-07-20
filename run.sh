#!/bin/bash
set -e

VENV="$HOME/Workspace/opencode-wechat/.venv"
PROJECT_DIR="$HOME/Workspace/opencode-wechat"

if [ ! -f "$VENV/bin/python3" ]; then
    echo "Creating virtual environment..."
    python3 -m venv "$VENV"
    "$VENV/bin/pip" install -r "$PROJECT_DIR/requirements.txt" -q
fi

echo "=== OpenCode WeChat Gateway (Dev Mode) ==="
echo ""
echo "Ensure opencode serve is running:"
echo "  opencode serve --port 4096"
echo ""

exec "$VENV/bin/python3" "$PROJECT_DIR/gateway.py"
