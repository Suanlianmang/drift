#!/bin/sh
set -e

REPO="https://raw.githubusercontent.com/Suanlianmang/drift/main"
DEST="$HOME/.claude/commands"

if command -v curl >/dev/null 2>&1; then
    dl() { curl -fsSL "$1" -o "$2"; }
elif command -v wget >/dev/null 2>&1; then
    dl() { wget -qO "$2" "$1"; }
else
    echo "Error: curl or wget required." >&2
    exit 1
fi

mkdir -p "$DEST"
dl "$REPO/drift.md" "$DEST/drift.md"

echo "drift skill installed. Type /drift in Claude Code to start."
echo "Claude will install the drift CLI automatically on first use."
