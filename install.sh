#!/bin/sh
set -e

# Verify python3 is available.
if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 not found. Install Python 3 and try again." >&2
    exit 1
fi

# Create target directories.
mkdir -p "$HOME/.drift/lib"
mkdir -p "$HOME/.drift/bin"

# Copy the drift package wholesale (recursive — the old flat-copy approach
# dropped ui/css and ui/js subdirectories; this doesn't).
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
rm -rf "$HOME/.drift/lib/drift"
cp -R "$SCRIPT_DIR/drift" "$HOME/.drift/lib/drift"

# Write the drift wrapper script.
cat > "$HOME/.drift/bin/drift" <<'EOF'
#!/bin/sh
PYTHONPATH="$HOME/.drift/lib:$PYTHONPATH" exec python3 -m drift.cli "$@"
EOF
chmod +x "$HOME/.drift/bin/drift"

# Detect shell rc file.
RC_FILE=""
case "$SHELL" in
    */zsh)
        RC_FILE="$HOME/.zshrc"
        ;;
    */bash)
        if [ -f "$HOME/.bash_profile" ]; then
            RC_FILE="$HOME/.bash_profile"
        else
            RC_FILE="$HOME/.bashrc"
        fi
        ;;
    *)
        RC_FILE="$HOME/.profile"
        ;;
esac

# Append PATH export only if not already present.
if ! grep -q '\.drift/bin' "$RC_FILE" 2>/dev/null; then
    printf '\nexport PATH="$HOME/.drift/bin:$PATH"\n' >> "$RC_FILE"
fi

RC_NAME="$(basename "$RC_FILE")"
echo "drift installed. Restart your shell or run: source ~/$RC_NAME"
