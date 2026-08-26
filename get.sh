#!/bin/sh
set -e

REPO="https://raw.githubusercontent.com/Suanlianmang/drift/main"
LIB="$HOME/.drift/lib"
BIN="$HOME/.drift/bin"

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 not found. Install Python 3 and try again." >&2
    exit 1
fi

if ! command -v git >/dev/null 2>&1; then
    echo "Error: git not found. Install git and try again." >&2
    exit 1
fi

mkdir -p "$BIN"

# The drift package is a directory tree (drift/db, drift/cli, drift/ui, ...)
# rather than a handful of flat files, so a shallow clone into a temp dir
# and a directory copy is simpler and more robust than downloading file by
# file the way the old flat-file get.sh did.
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

git clone --depth 1 "https://github.com/Suanlianmang/drift.git" "$TMP_DIR" >/dev/null 2>&1

rm -rf "$LIB/drift"
mkdir -p "$LIB"
cp -R "$TMP_DIR/drift" "$LIB/drift"

cat > "$BIN/drift" <<'EOF'
#!/bin/sh
PYTHONPATH="$HOME/.drift/lib:$PYTHONPATH" exec python3 -m drift.cli "$@"
EOF
chmod +x "$BIN/drift"

RC_FILE=""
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

echo "drift installed. Restart your shell or run: source ~/$(basename "$RC_FILE")"
