#!/bin/sh
# Install drift into ~/.drift: a uv-managed venv with its dependencies,
# plus a ~/.drift/bin/drift wrapper on PATH.
#
#   sh install.sh            install from this checkout
#   sh install.sh <source>   install from any pip source (path, tarball URL, git+URL)
set -e

if ! command -v uv >/dev/null 2>&1; then
    echo "Error: uv not found. Install it first:" >&2
    echo "  curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
    exit 1
fi

SOURCE="${1:-$(cd "$(dirname "$0")" && pwd)}"
VENV="$HOME/.drift/venv"
BIN="$HOME/.drift/bin"

# Fresh venv each time: re-running is the update path.
rm -rf "$VENV" "$HOME/.drift/lib"   # lib/ is the old copy-the-package install
uv venv --quiet --python ">=3.11" "$VENV"
uv pip install --quiet --python "$VENV/bin/python" "$SOURCE"
"$VENV/bin/python" -m playwright install chromium   # screenshots; cached, so a re-run is quick

mkdir -p "$BIN"
cat > "$BIN/drift" <<'EOF'
#!/bin/sh
exec "$HOME/.drift/venv/bin/drift" "$@"
EOF
chmod +x "$BIN/drift"

case "$SHELL" in
    */zsh)  RC_FILE="$HOME/.zshrc" ;;
    */bash)
        if [ -f "$HOME/.bash_profile" ]; then
            RC_FILE="$HOME/.bash_profile"
        else
            RC_FILE="$HOME/.bashrc"
        fi
        ;;
    *) RC_FILE="$HOME/.profile" ;;
esac

if ! grep -q '\.drift/bin' "$RC_FILE" 2>/dev/null; then
    printf '\nexport PATH="$HOME/.drift/bin:$PATH"\n' >> "$RC_FILE"
fi

CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
if [ -d "$CLAUDE_DIR" ]; then
    "$VENV/bin/drift" skill install || echo "warning: drift skill install failed; run 'drift skill install' later" >&2
else
    echo "Claude Code config not found at $CLAUDE_DIR; run 'drift skill install' after installing Claude Code."
fi

echo "drift installed. Restart your shell or run: source ~/$(basename "$RC_FILE")"
