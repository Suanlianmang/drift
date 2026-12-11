d-003 | rejected | analysis | Do not replace drift/analysis DOM/CSS approximation with Chrome now: lint would then need the server and Chrome.
d-001 | rejected | install | No separate Python version check in install.sh/get.sh: g-002 (uv install) enforces requires-python instead.
d-005 | accepted | process | CLAUDE.md stays gitignored; g-001 updates it locally only, tracking it is left to the owner.
d-002 | rejected | stack | drift stays Python: bottleneck is Chrome and the LLM, a rewrite has no user-visible gain.
d-004 | accepted | stack | Moving to uv adds no runtime dependencies; drift stays stdlib-only.
