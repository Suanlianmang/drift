#!/bin/sh
# Install or update drift from GitHub main. Same steps as install.sh,
# with the source set to the main-branch tarball (no git needed).
set -e

REPO="https://raw.githubusercontent.com/Suanlianmang/drift/main"
TARBALL="https://github.com/Suanlianmang/drift/archive/refs/heads/main.tar.gz"

curl -fsSL "$REPO/install.sh" | sh -s -- "$TARBALL"
