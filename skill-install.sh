#!/bin/sh
# Shim kept for older drift CLIs that download this script: the skill now ships
# inside the CLI package, so installing it is `drift skill install`.
if [ -x "$HOME/.drift/bin/drift" ]; then
    exec "$HOME/.drift/bin/drift" skill install
fi
echo "drift is not installed: curl -fsSL https://raw.githubusercontent.com/Suanlianmang/drift/main/get.sh | bash" >&2
exit 1
