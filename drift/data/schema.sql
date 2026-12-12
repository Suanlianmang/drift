-- drift/data/schema.sql — full schema, applied wholesale at `drift init`.
-- No migrations: this is a fresh rebuild, existing dev data is disposable.

-- ---------------------------------------------------------------------------
-- Entities: screens / components / flows
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS screens (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    description   TEXT,
    usage         TEXT,
    parent_id     INTEGER REFERENCES screens(id) ON DELETE SET NULL,
    selected_file TEXT,
    rationale     TEXT,
    hypothesis    TEXT,
    focus         TEXT,
    needs_review  INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'exploring'
                  CHECK(status IN ('exploring','approved','finalised')),
    created_at    TEXT DEFAULT (datetime('now')),
    updated_at    TEXT DEFAULT (datetime('now')),
    sort_order    INTEGER
);

CREATE TABLE IF NOT EXISTS components (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    description   TEXT,
    usage         TEXT,
    selected_file TEXT,
    rationale     TEXT,
    hypothesis    TEXT,
    focus         TEXT,
    needs_review  INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'exploring'
                  CHECK(status IN ('exploring','approved','finalised')),
    created_at    TEXT DEFAULT (datetime('now')),
    updated_at    TEXT DEFAULT (datetime('now')),
    sort_order    INTEGER
);

CREATE TABLE IF NOT EXISTS flows (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    description   TEXT,
    usage         TEXT,
    rationale     TEXT,
    hypothesis    TEXT,
    focus         TEXT,
    needs_review  INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'exploring'
                  CHECK(status IN ('exploring','approved','finalised')),
    created_at    TEXT DEFAULT (datetime('now')),
    updated_at    TEXT DEFAULT (datetime('now')),
    sort_order    INTEGER
);

CREATE TABLE IF NOT EXISTS screen_types (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL UNIQUE CHECK (length(name) BETWEEN 1 AND 40 AND name GLOB '[a-z0-9]*' AND name NOT GLOB '*[^a-z0-9-]*'),
    width      INTEGER NOT NULL CHECK (width BETWEEN 1 AND 10000),
    height     INTEGER NOT NULL CHECK (height BETWEEN 1 AND 10000),
    created_at TEXT DEFAULT (datetime('now'))
);
INSERT INTO screen_types (name, width, height) VALUES ('desktop', 1280, 800);

-- A screen marked N/A for a screen type does not need a variant of that type (v6).
-- Never coexists with a variant of that type: db.screen_types keeps the two in step.
CREATE TABLE IF NOT EXISTS screen_type_na (
    screen_id      INTEGER NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    screen_type_id INTEGER NOT NULL REFERENCES screen_types(id) ON DELETE CASCADE,
    PRIMARY KEY (screen_id, screen_type_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS variants (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    screen_id      INTEGER REFERENCES screens(id) ON DELETE CASCADE,
    component_id   INTEGER REFERENCES components(id) ON DELETE CASCADE,
    file           TEXT NOT NULL,
    label          TEXT,
    ui_description TEXT,
    screenshot     TEXT,
    notes          TEXT,
    rationale      TEXT,
    flag           TEXT,
    flag_reason    TEXT,
    created_at     TEXT DEFAULT (datetime('now')),
    screen_type_id INTEGER REFERENCES screen_types(id) ON DELETE RESTRICT,
    CHECK ((screen_id IS NOT NULL) + (component_id IS NOT NULL) = 1),
    CHECK ((screen_type_id IS NULL) = (screen_id IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_variants_screen ON variants(screen_id);
CREATE INDEX IF NOT EXISTS idx_variants_component ON variants(component_id);
CREATE INDEX IF NOT EXISTS idx_variants_screen_type ON variants(screen_type_id);

-- A flow is a graph: steps (a screen may appear in several) joined by arrows.
-- position orders the steps (numbering, layout rows); arrows carry an optional label.
CREATE TABLE IF NOT EXISTS flow_steps (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    flow_id    INTEGER NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    screen_id  INTEGER NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    position   INTEGER NOT NULL,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_flow_steps_flow ON flow_steps(flow_id);

CREATE TABLE IF NOT EXISTS flow_edges (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    flow_id    INTEGER NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    from_step  INTEGER NOT NULL REFERENCES flow_steps(id) ON DELETE CASCADE,
    to_step    INTEGER NOT NULL REFERENCES flow_steps(id) ON DELETE CASCADE,
    label      TEXT,
    UNIQUE (from_step, to_step),
    CHECK (from_step <> to_step)
);
CREATE INDEX IF NOT EXISTS idx_flow_edges_flow ON flow_edges(flow_id);

-- component_usage: manual links (origin='manual', file NULL) and
-- scanner-derived links (origin='scanned', file/variant_id set) coexist.
-- A surrogate key lets both kinds of row exist for the same pair.
CREATE TABLE IF NOT EXISTS component_usage (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    component_id INTEGER NOT NULL REFERENCES components(id) ON DELETE CASCADE,
    screen_id    INTEGER NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    origin       TEXT NOT NULL DEFAULT 'manual' CHECK(origin IN ('manual','scanned')),
    variant_id   INTEGER REFERENCES variants(id) ON DELETE SET NULL,
    file         TEXT,
    UNIQUE(component_id, screen_id, origin, file)
);

-- ---------------------------------------------------------------------------
-- Deltas — the iteration log
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS deltas (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type  TEXT NOT NULL CHECK(entity_type IN ('screen','component','flow')),
    entity_id    INTEGER NOT NULL,
    variant_id   INTEGER REFERENCES variants(id) ON DELETE SET NULL,
    type         TEXT NOT NULL,
    target       TEXT,
    from_val     TEXT,
    to_val       TEXT,
    reason       TEXT,
    outcome_type TEXT CHECK(outcome_type IS NULL OR outcome_type IN ('accepted','rejected','revised')),
    created_at   TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_deltas_entity ON deltas(entity_type, entity_id);

-- ---------------------------------------------------------------------------
-- Element identity — data-drift="role/variant"
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS elements (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    key           TEXT NOT NULL UNIQUE,
    role          TEXT NOT NULL,
    variant       TEXT NOT NULL,
    parent_id     INTEGER REFERENCES elements(id) ON DELETE SET NULL,
    origin        TEXT NOT NULL DEFAULT 'scanned' CHECK(origin IN ('scanned','manual')),
    status        TEXT NOT NULL DEFAULT 'exploring'
                  CHECK(status IN ('exploring','approved','finalised')),
    fork_reason   TEXT,
    approve_count INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT DEFAULT (datetime('now')),
    updated_at    TEXT DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_elements_key ON elements(key);

-- Current value per (element, param name) — one row is the live value.
CREATE TABLE IF NOT EXISTS element_params (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    element_id INTEGER NOT NULL REFERENCES elements(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    value      TEXT NOT NULL,
    source     TEXT NOT NULL CHECK(source IN ('set','scan','fork')),
    updated_at TEXT DEFAULT (datetime('now')),
    UNIQUE(element_id, name)
);

-- Append-only history of every param write, for "what changed" and rule
-- promotion (P8).
CREATE TABLE IF NOT EXISTS element_param_history (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    element_id INTEGER NOT NULL REFERENCES elements(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    value      TEXT NOT NULL,
    source     TEXT NOT NULL CHECK(source IN ('set','scan','fork')),
    created_at TEXT DEFAULT (datetime('now'))
);

-- Preferred (approved) values, resolved element -> role -> global.
CREATE TABLE IF NOT EXISTS param_prefs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    scope         TEXT NOT NULL CHECK(scope IN ('element','role','global')),
    scope_key     TEXT NOT NULL,
    param         TEXT NOT NULL,
    value         TEXT NOT NULL,
    approve_count INTEGER NOT NULL DEFAULT 0,
    updated_at    TEXT DEFAULT (datetime('now')),
    UNIQUE(scope, scope_key, param)
);

CREATE INDEX IF NOT EXISTS idx_param_prefs_scope ON param_prefs(scope, scope_key);

-- Where an element identity is referenced — derived cache, rebuilt by scan.
CREATE TABLE IF NOT EXISTS element_usage (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    element_id INTEGER NOT NULL REFERENCES elements(id) ON DELETE CASCADE,
    host_type  TEXT NOT NULL CHECK(host_type IN ('screen','component','flow')),
    host_id    INTEGER NOT NULL,
    file       TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now')),
    UNIQUE(element_id, host_type, host_id, file)
);

CREATE INDEX IF NOT EXISTS idx_element_usage_element ON element_usage(element_id);
CREATE INDEX IF NOT EXISTS idx_element_usage_host ON element_usage(host_type, host_id);

-- Incremental-scan cache: skip files whose (mtime, size) match.
CREATE TABLE IF NOT EXISTS file_signatures (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    file           TEXT NOT NULL UNIQUE,
    mtime          REAL NOT NULL,
    size           INTEGER NOT NULL,
    structural_sig TEXT NOT NULL,
    shingles       TEXT NOT NULL,
    scanned_at     TEXT DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------------
-- Board positions (g-016): where a variant frame sits on its entity's board.
-- Keyed by variant id; a row goes with its variant (FK) or when it moves parent (trigger).
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS board_positions (
    variant_id INTEGER PRIMARY KEY REFERENCES variants(id) ON DELETE CASCADE,
    x          REAL    NOT NULL CHECK (x BETWEEN -1e9 AND 1e9),
    y          REAL    NOT NULL CHECK (y BETWEEN -1e9 AND 1e9)
) WITHOUT ROWID;

CREATE TRIGGER IF NOT EXISTS board_positions_variant_move
AFTER UPDATE OF screen_id, component_id ON variants
WHEN NEW.screen_id IS NOT OLD.screen_id OR NEW.component_id IS NOT OLD.component_id
BEGIN
    DELETE FROM board_positions WHERE variant_id = OLD.id;
END;
