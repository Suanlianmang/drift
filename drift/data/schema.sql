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
    updated_at    TEXT DEFAULT (datetime('now'))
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
    updated_at    TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS flows (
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
    updated_at    TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS screen_variants (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    screen_id      INTEGER NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    file           TEXT NOT NULL,
    label          TEXT,
    ui_description TEXT,
    screenshot     TEXT,
    notes          TEXT,
    rationale      TEXT,
    flag           TEXT,
    flag_reason    TEXT,
    created_at     TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS component_variants (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    component_id   INTEGER NOT NULL REFERENCES components(id) ON DELETE CASCADE,
    file           TEXT NOT NULL,
    label          TEXT,
    ui_description TEXT,
    screenshot     TEXT,
    notes          TEXT,
    rationale      TEXT,
    flag           TEXT,
    flag_reason    TEXT,
    created_at     TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS flow_variants (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    flow_id        INTEGER NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    file           TEXT NOT NULL,
    label          TEXT,
    ui_description TEXT,
    screenshot     TEXT,
    notes          TEXT,
    rationale      TEXT,
    flag           TEXT,
    flag_reason    TEXT,
    created_at     TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS flow_screens (
    flow_id   INTEGER NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    screen_id INTEGER NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    PRIMARY KEY (flow_id, screen_id)
);

-- component_usage: manual links (origin='manual', file NULL) and
-- scanner-derived links (origin='scanned', file/variant_id set) coexist.
-- A surrogate key lets both kinds of row exist for the same pair.
CREATE TABLE IF NOT EXISTS component_usage (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    component_id INTEGER NOT NULL REFERENCES components(id) ON DELETE CASCADE,
    screen_id    INTEGER NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    origin       TEXT NOT NULL DEFAULT 'manual' CHECK(origin IN ('manual','scanned')),
    variant_id   INTEGER,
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
    variant_id   INTEGER,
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
-- Suggestions / rules (P8)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS suggestions (
    kind          TEXT NOT NULL,
    fingerprint   TEXT NOT NULL UNIQUE,
    payload       TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','dismissed','applied')),
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at    TEXT DEFAULT (datetime('now')),
    dismissed_at  TEXT
);

CREATE TABLE IF NOT EXISTS rules (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    target                TEXT NOT NULL,
    to_val                TEXT NOT NULL,
    description           TEXT,
    source_suggestion_id  INTEGER REFERENCES suggestions(id) ON DELETE SET NULL,
    created_at            TEXT DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------------
-- Checklist gate (P10)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS checklist_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type TEXT NOT NULL CHECK(entity_type IN ('screen','component','flow')),
    entity_id   INTEGER NOT NULL,
    item        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','done','na')),
    created_at  TEXT DEFAULT (datetime('now')),
    updated_at  TEXT DEFAULT (datetime('now')),
    UNIQUE(entity_type, entity_id, item)
);

CREATE TABLE IF NOT EXISTS impl_links (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    screen_id       INTEGER NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    path            TEXT NOT NULL,
    hash            TEXT,
    linked_at       TEXT DEFAULT (datetime('now')),
    last_checked_at TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- ---------------------------------------------------------------------------
-- Color reference (P9)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS color_refs (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    hex  TEXT NOT NULL UNIQUE,
    name TEXT
);

CREATE TABLE IF NOT EXISTS color_combos (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS color_combo_members (
    combo_id     INTEGER NOT NULL REFERENCES color_combos(id) ON DELETE CASCADE,
    color_ref_id INTEGER NOT NULL REFERENCES color_refs(id) ON DELETE CASCADE,
    position     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (combo_id, color_ref_id)
);

-- ---------------------------------------------------------------------------
-- Board positions (g-016): where a variant frame sits on its entity's board.
-- Keyed (entity_type, variant_id); rows go away with their variant (triggers).
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS board_positions (
    entity_type TEXT    NOT NULL CHECK (entity_type IN ('screen', 'component')),
    variant_id  INTEGER NOT NULL CHECK (variant_id > 0),
    x           REAL    NOT NULL CHECK (x BETWEEN -1e9 AND 1e9),
    y           REAL    NOT NULL CHECK (y BETWEEN -1e9 AND 1e9),
    PRIMARY KEY (entity_type, variant_id)
) WITHOUT ROWID;

CREATE TRIGGER IF NOT EXISTS board_positions_screen_variant_delete
AFTER DELETE ON screen_variants
BEGIN
    DELETE FROM board_positions WHERE entity_type = 'screen' AND variant_id = OLD.id;
END;

CREATE TRIGGER IF NOT EXISTS board_positions_component_variant_delete
AFTER DELETE ON component_variants
BEGIN
    DELETE FROM board_positions WHERE entity_type = 'component' AND variant_id = OLD.id;
END;

CREATE TRIGGER IF NOT EXISTS board_positions_screen_variant_move
AFTER UPDATE OF screen_id ON screen_variants
WHEN NEW.screen_id IS NOT OLD.screen_id
BEGIN
    DELETE FROM board_positions WHERE entity_type = 'screen' AND variant_id = OLD.id;
END;

CREATE TRIGGER IF NOT EXISTS board_positions_component_variant_move
AFTER UPDATE OF component_id ON component_variants
WHEN NEW.component_id IS NOT OLD.component_id
BEGIN
    DELETE FROM board_positions WHERE entity_type = 'component' AND variant_id = OLD.id;
END;
