g-002 | proposed | Install drift via uv | Users install with uv tool install, replacing install.sh/get.sh. uv enforces Python >=3.11. Done when a fresh install and drift update both go through uv.
g-003 | proposed | Server lifecycle fixed | Stale PID no longer blocks serve, --stop kills only a drift process, server files live per project. Done when two projects can be served at once and a killed server restarts cleanly.
g-004 | proposed | Safe upgrades | PRAGMA user_version plus a migration runner, drift update pulls tagged releases. Done when a schema change upgrades an existing project DB without loss.
g-005 | proposed | API hardening | Replace assert-as-validation with real checks; fix upload Origin check, JSON array body, bad ?limit, unbounded Content-Length. Done when each case returns 4xx under python -O.
g-006 | proposed | One variants table | Merge the three variant tables into one ID space and drop type:id ambiguity code. Needs Safe upgrades first. Done when screenshot, compare and /compare take a plain variant id.
g-007 | proposed | Shrink drift.md | Move checks from the 555-line skill file into CLI output. Done when drift.md is markedly shorter and no check is lost.
