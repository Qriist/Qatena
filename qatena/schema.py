"""Full DDL from SPEC 2, made idempotent.

CREATE TABLE -> CREATE TABLE IF NOT EXISTS
CREATE INDEX -> CREATE INDEX IF NOT EXISTS
seed INSERTs   -> INSERT OR IGNORE

Column definitions, constraints, comments, and seed values are verbatim from
the spec (modulo the idempotency keywords).
"""

# The seeded register vocabularies -- the SINGLE source for both the seed
# statements below and the acquire seed-guarantee pass (guarantee_seeds):
# the two can never drift. Sorted housekeeping order (the order is the
# assignment mechanism only -- standing rule 2026-12-24: the ordinals are
# INTERNAL, nothing cares about the sort; sortedness exists for
# findability). Ordinal-free seeds: the rowid auto-assigns dense in
# statement order; INSERT OR IGNORE dedupes on the UNIQUE value.
SEED_REBLADE_KINDS = ("conflict", "depends-on", "name-ref", "part-of",
                      "ruled-at", "see", "source", "supersedes")
SEED_OPEN_ITEM_STATES = ("open", "resolved", "shelved")
SEED_RULING_STATES = ("active", "corrected", "deferred", "final", "obsolete",
                      "proposed", "rejected", "retracted", "superseded")


def _seed_stmt(table, col, values):
    """The ordinal-free seed statement for a register (the statement
    shape the seed constants produce)."""
    return (f"INSERT OR IGNORE INTO {table} ({col}) VALUES "
            + ", ".join(f"('{v}')" for v in values))


def guarantee_seeds(conn):
    """The register phase of the seed-guarantee pass (user ruling
    2026-12-24): INSERT OR IGNORE each seed value into the live register
    AND its sidecar twin -- idempotent (lands nothing when present),
    catching vocabulary drift on the import path (an older mythos
    carrying a subset of the current seed set; the bootstrap seeding
    stays as-is -- this is the belt-and-braces on top). The op vocabulary
    is EXCLUDED -- history is not transported, nothing to guarantee.
    Call inside the import's spanning tx (hist attached)."""
    for table, col, values in (
            ("ruling_states", "ruling_state", SEED_RULING_STATES),
            ("reblade_kinds", "reblade_kind", SEED_REBLADE_KINDS),
            ("open_item_states", "open_item_state", SEED_OPEN_ITEM_STATES),
            ("hist.historical_ruling_states", "ruling_state",
             SEED_RULING_STATES),
            ("hist.historical_reblade_kinds", "reblade_kind",
             SEED_REBLADE_KINDS),
            ("hist.historical_open_item_states", "open_item_state",
             SEED_OPEN_ITEM_STATES)):
        for v in values:
            conn.execute(f"INSERT OR IGNORE INTO {table} ({col}) VALUES (?)",
                         (v,))


STATEMENTS = [
    # chain_uuid_ordinal (walk 2 pass C, user rulings 2026-12-19):
    # the entity PK is the uuid registry's ORDINAL (FK onto `uuids`;
    # lockstep registration at mint). The blade / order / map reference
    # columns ordinalize WITH it (this pass). Views + render boundaries
    # keep the external key `chain_id` (the uuid string -- the x_id
    # ruling).
    """CREATE TABLE IF NOT EXISTS chains (
  chain_uuid_ordinal INTEGER PRIMARY KEY REFERENCES uuids(uuid_ordinal),
  chain_name TEXT NOT NULL UNIQUE COLLATE NOCASE,  -- alias
  created INTEGER NOT NULL,                        -- Unix ns
  updated INTEGER NOT NULL
)""",
    # intention_uuid_ordinal (walk 2 pass B, user rulings 2026-12-19):
    # the entity PK is the uuid registry's ORDINAL (FK onto `uuids`;
    # lockstep registration at mint). The map's intention side
    # ordinalizes WITH it (the JOIN side rides this pass; the chain side
    # rides pass C). Views + render boundaries keep the external key
    # `intention_id` (the uuid string -- the x_id ruling).
    """CREATE TABLE IF NOT EXISTS intentions (
  intention_uuid_ordinal INTEGER PRIMARY KEY REFERENCES uuids(uuid_ordinal),
  intention_name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  no_autolink INTEGER NOT NULL DEFAULT 0,          -- 1 = excluded from the alias registry
  created     INTEGER NOT NULL,
  updated     INTEGER NOT NULL
)""",
    # walk 2 pass B: the intention side ordinalizes (the chain side
    # rides pass C). The FK onto uuids REPLACES the FK onto intentions
    # (the ON DELETE CASCADE intent is covered by the delete GATE --
    # a member-less intention is deletable and its map rows are empty).
    # walk 2 pass C: the chain side ordinalizes with the chains PK.
    """CREATE TABLE IF NOT EXISTS chain_intention_map (
  chain_uuid_ordinal INTEGER NOT NULL REFERENCES chains(chain_uuid_ordinal) ON DELETE CASCADE,
  intention_uuid_ordinal INTEGER NOT NULL REFERENCES uuids(uuid_ordinal),
  PRIMARY KEY (chain_uuid_ordinal, intention_uuid_ordinal)
)""",
    "CREATE INDEX IF NOT EXISTS idx_csm_intention ON chain_intention_map (intention_uuid_ordinal)",
    # blade_uuid_ordinal (walk 2 pass D, user rulings 2026-12-19):
    # the entity PK is the uuid registry's ORDINAL (FK onto `uuids`;
    # lockstep registration at mint). The blade_order reference
    # ordinalizes with it (this pass). Views + render boundaries
    # keep the external key `blade_id` (the uuid string -- the x_id
    # ruling).
    # The epithets register (user ruling 2026-12-28): the blade's optional
    # key-like label, ordinalized like every normalized value. VERB-ASSIGNED
    # GROWTH (the uuids-registry pattern, NOT a seeded register): no seeds,
    # the register starts empty and each write registers a new distinct
    # epithet on demand (the resolvers _epithet_ordinal /
    # _hist_epithet_ordinal). CASE-SENSITIVE -- a DELIBERATE break from the
    # house NOCASE: the UNIQUE keeps SQLite's default BINARY collation, so
    # "Name" and "name" are DISTINCT register entries / distinct ordinals
    # (the other strata keep NOCASE; the whole-project case-sensitivity move
    # is a separate consideration). The sidecar twin historical_epithets
    # mirrors the shape (the self-contained-lookup pattern).
    """CREATE TABLE IF NOT EXISTS epithets (
  epithet_ordinal INTEGER PRIMARY KEY,  -- dense, verb-assigned (rowid alias)
  epithet         TEXT NOT NULL UNIQUE  -- BINARY collation: case-SENSITIVE
)""",
    """CREATE TABLE IF NOT EXISTS blades (
  blade_uuid_ordinal INTEGER PRIMARY KEY REFERENCES uuids(uuid_ordinal),
  chain_uuid_ordinal INTEGER NOT NULL REFERENCES chains(chain_uuid_ordinal) ON DELETE CASCADE,
  blade_body TEXT    NOT NULL,
  blade_epithet_ordinal INTEGER REFERENCES epithets(epithet_ordinal),
  created  INTEGER NOT NULL,
  updated  INTEGER NOT NULL,
  -- blade_epithet_ordinal (user ruling 2026-12-28): the optional
  -- working-reference label -- NULL is the ABSENT sentinel (an
  -- empty/whitespace-only epithet records as NULL). The per-chain UNIQUE
  -- gives the label its key-like scope; the constraint is ordinal-based,
  -- so case-sensitivity flows from the register's BINARY equality. A
  -- collision retries once verb-side with the epithet mangled to
  -- `epithet::blade_id` (the dedupe retry); NULLs are distinct in SQLite
  -- UNIQUE, so unlabeled blades never collide.
  UNIQUE (chain_uuid_ordinal, blade_epithet_ordinal)
)""",
    "CREATE INDEX IF NOT EXISTS idx_blades_chain ON blades (chain_uuid_ordinal)",
    # walk 2 pass D: the blade side ordinalizes with the blades PK.
    """CREATE TABLE IF NOT EXISTS blade_order (
  chain_uuid_ordinal INTEGER NOT NULL REFERENCES chains(chain_uuid_ordinal) ON DELETE CASCADE,
  blade_uuid_ordinal INTEGER NOT NULL REFERENCES blades(blade_uuid_ordinal)  ON DELETE CASCADE,
  blade_pos INTEGER NOT NULL,
  PRIMARY KEY (chain_uuid_ordinal, blade_pos),
  UNIQUE (chain_uuid_ordinal, blade_uuid_ordinal)
)""",
    # The fourth ordering axis (ruled 2026-12-03, the ruling build): the
    # per-parent slot list of a ruling's live ruled-at parents --
    # essentially identical to blade_order (0-based gapless per parent).
    # walk 2 pass E: BOTH sides ordinalize -- the ruling side carries the
    # rulings PK's FK (the blade_order blade-side precedent); the FK is
    # ON DELETE CASCADE (user ruling 2026-12-20, item 16) -- purely
    # DECLARATIVE: the verbs still sweep the slots BEFORE a ruling row
    # dies, so the cascade never fires at runtime. The parent side is
    # POLYMORPHIC (chain / blade / open_item / intention -- all
    # ordinalized by passes A-D), so NO FK: the uuids registry is the
    # shared namespace. The three delete verbs still sweep the slots of a
    # dying parent explicitly (intention delete GATES on ruling parents --
    # user ruling 2026-12-18 -- so it never sweeps).
    """CREATE TABLE IF NOT EXISTS ruling_order (
  parent_uuid_ordinal INTEGER NOT NULL,  -- the ruling's parent entity (polymorphic)
  ruling_uuid_ordinal INTEGER NOT NULL REFERENCES rulings(ruling_uuid_ordinal)
    ON DELETE CASCADE,
    -- the slot rows BELONG to the ruling: when it dies they die with it
    -- (user ruling 2026-12-20, item 16). ZERO runtime change: under the
    -- prior bare NO ACTION every ruling death was ALREADY preceded by its
    -- slot-row drop (the force1 rebuild, the cascade-kill sweeps), so the
    -- cascade never fires -- it is purely declarative. The parent side
    -- stays polymorphic / FK-less (the uuids registry is the shared
    -- namespace).
  ruling_pos INTEGER NOT NULL,
  PRIMARY KEY (parent_uuid_ordinal, ruling_pos),
  UNIQUE (parent_uuid_ordinal, ruling_uuid_ordinal)
)""",
    """CREATE TABLE IF NOT EXISTS reblade_kinds (                        -- seeded register, extensible
  reblade_kind_ordinal INTEGER PRIMARY KEY,  -- dense value ordinal (Phase 3 normalization,
                                             -- user ruling 2026-12-18: "like history" --
                                             -- the rowid alias; new values auto-assign max+1)
  reblade_kind  TEXT    NOT NULL UNIQUE     -- the value (renamed from `kind`,
                                             -- user ruling 2026-12-18: the
                                             -- indexed-value normalization --
                                             -- reblades now references the
                                             -- ORDINAL, not the value)
)""",
    _seed_stmt("reblade_kinds", "reblade_kind", SEED_REBLADE_KINDS),
    """CREATE TABLE IF NOT EXISTS reblades (
  src_uuid_ordinal INTEGER NOT NULL REFERENCES uuids(uuid_ordinal),
                                             -- endpoint, validated server-side
                                             -- (polymorphic); walk 2 pass F:
                                             -- the ordinal into the uuids
                                             -- registry (the shared namespace)
  dst_uuid_ordinal INTEGER NOT NULL REFERENCES uuids(uuid_ordinal),
                                             -- the same walk 2 pass F treatment
  reblade_kind_ordinal INTEGER NOT NULL REFERENCES reblade_kinds(reblade_kind_ordinal),
                                             -- the indexed-value reference (user ruling
                                             -- 2026-12-18: normalization step 2 -- the
                                             -- edge carries the register's ORDINAL, not
                                             -- the value string; the API boundary keeps
                                             -- the value vocabulary)
  note     TEXT,
  created  INTEGER NOT NULL,
  PRIMARY KEY (src_uuid_ordinal, dst_uuid_ordinal, reblade_kind_ordinal)
                                             -- walk 2 pass F: the endpoint
                                             -- ordinals (uuids registry)
)""",
    # The uuid registry (content-normalization walk 2's uuid leg; user
    # word 2026-12-19: "add `uuids` to the live table, just for
    # placeholder parity"). Same shape as the sidecar's historical_uuids
    # (the self-contained-lookup pattern: the registry lives in each db
    # for whatever that db looks up). BORN as a placeholder; walk 2's
    # write_id lineage pass (op 2) ACTIVATED it: the lockstep
    # registration writes every request's write_id here (the resolver
    # `_main_uuid_ordinal`); the entity-family passes ordinalize the
    # entity references into it.
    """CREATE TABLE IF NOT EXISTS uuids (
  uuid_ordinal INTEGER PRIMARY KEY,
  uuid         TEXT NOT NULL UNIQUE
)""",
    # The live PASSTHROUGH placeholder views (user ruling 2026-12-19:
    # "create placeholder views on the live tables as you go ... mainly
    # so I can observe what's getting (ostensibly) touched in the live
    # tables" + "structural tables, too"). Plain `SELECT *` mirrors --
    # no denormalization yet; walk 2 (the uuid leg) upgrades the entity
    # views (and the structural ones whose uuid columns ordinalize)
    # into the denormalizing surface. The families that already carry
    # denormalized views (vReblades / vOpen_items / vRulings -- the
    # state/kind legs) are NOT re-created here.
    """CREATE VIEW IF NOT EXISTS vChains AS
SELECT u.uuid AS chain_id, c.chain_name, c.created, c.updated
FROM chains c JOIN uuids u ON u.uuid_ordinal = c.chain_uuid_ordinal""",
    """CREATE VIEW IF NOT EXISTS vBlades AS
SELECT g.uuid AS blade_id, u.uuid AS chain_id, b.blade_body,
       e.epithet AS blade_epithet, b.created, b.updated
FROM blades b
JOIN uuids u ON u.uuid_ordinal = b.chain_uuid_ordinal
JOIN uuids g ON g.uuid_ordinal = b.blade_uuid_ordinal
LEFT JOIN epithets e ON e.epithet_ordinal = b.blade_epithet_ordinal""",
    """CREATE VIEW IF NOT EXISTS vIntentions AS
SELECT u.uuid AS intention_id, i.intention_name, i.no_autolink, i.created, i.updated
FROM intentions i JOIN uuids u ON u.uuid_ordinal = i.intention_uuid_ordinal""",
    """CREATE VIEW IF NOT EXISTS vBlade_order AS
SELECT u.uuid AS chain_id, g.uuid AS blade_id, o.blade_pos
FROM blade_order o
JOIN uuids u ON u.uuid_ordinal = o.chain_uuid_ordinal
JOIN uuids g ON g.uuid_ordinal = o.blade_uuid_ordinal""",
    # walk 2 pass E: ruling_order's uuid columns ordinalize, so this
    # placeholder view joins into the denormalizing surface (the
    # vBlade_order precedent).
    """CREATE VIEW IF NOT EXISTS vRuling_order AS
SELECT p.uuid AS parent_id, g.uuid AS ruling_id, o.ruling_pos
FROM ruling_order o
JOIN uuids p ON p.uuid_ordinal = o.parent_uuid_ordinal
JOIN uuids g ON g.uuid_ordinal = o.ruling_uuid_ordinal""",
    """CREATE VIEW IF NOT EXISTS vChain_intention_map AS
SELECT w.uuid AS chain_id, u.uuid AS intention_id
FROM chain_intention_map m
JOIN uuids u ON u.uuid_ordinal = m.intention_uuid_ordinal
JOIN uuids w ON w.uuid_ordinal = m.chain_uuid_ordinal""",
    # The view convention (user ruling 2026-12-19): `v<Table>` -- the v
    # prefix disambiguates views from tables in the db viewer. A view
    # denormalizes an ordinal reference back to its register's TEXT
    # value: the CHECK/REVIEW surfaces read the views and expect plain
    # text ("checking against ordinals ... doesn't tell us if we're
    # storing correctly"). Production rendering keeps the JOIN shape.
    # NO stripping aliases: the view exposes the register's
    # DISAMBIGUATED column name as-is (user correction 2026-12-19:
    # "don't strip away the type label in the view. That completely
    # defeats the renames we did" -- `reblade_kind`, never `kind`).
    """CREATE VIEW IF NOT EXISTS vReblades AS
SELECT s.uuid AS src_uuid, d.uuid AS dst_uuid, k.reblade_kind, r.note, r.created
FROM reblades r JOIN reblade_kinds k
  ON k.reblade_kind_ordinal = r.reblade_kind_ordinal
JOIN uuids s ON s.uuid_ordinal = r.src_uuid_ordinal
JOIN uuids d ON d.uuid_ordinal = r.dst_uuid_ordinal""",
    "CREATE INDEX IF NOT EXISTS idx_reblades_dst ON reblades (dst_uuid_ordinal)",
    # No `logs` table: the timeline lives in the sidecar <key>.history.db
    # (history + genesis, SPEC 3.17, three-id model). The main db carries the
    # live projection plus the 1:1 event mirror below: the SAME history_ordinal
    # set as the sidecar's history table, never out of sync (one spanning
    # transaction over both files).
    """CREATE TABLE IF NOT EXISTS history_refs (
  history_ordinal INTEGER PRIMARY KEY,      -- dense per-event ordinal, global emission order
  write_uuid_ordinal INTEGER NOT NULL REFERENCES uuids(uuid_ordinal),
                                             -- the request's UUIDv7 as a registry ordinal
                                             -- (walk 2 op 3); indexed, NOT unique; the uuid
                                             -- string lives in the `uuids` registry
  write_rank_ordinal INTEGER NOT NULL,        -- the event's 1-based ordinal within its request
  subject_uuid_ordinal INTEGER NOT NULL
    REFERENCES uuids(uuid_ordinal)         -- the SUBJECT entity as a registry ordinal
                                             -- (walk 2 pass G); the uuid string lives
                                             -- in the `uuids` registry
)""",
    # vHistory_refs -- the main mirror's denormalized CHECK/REVIEW surface
    # (view convention): write_id + subject_uuid render as uuid strings.
    """CREATE VIEW IF NOT EXISTS vHistory_refs AS
SELECT r.history_ordinal, w.uuid AS write_id, r.write_rank_ordinal,
       s.uuid AS subject_uuid
FROM history_refs r
JOIN uuids w ON w.uuid_ordinal = r.write_uuid_ordinal
JOIN uuids s ON s.uuid_ordinal = r.subject_uuid_ordinal""",
    "CREATE INDEX IF NOT EXISTS idx_history_refs_write_uuid_ordinal ON history_refs (write_uuid_ordinal)",
    "CREATE INDEX IF NOT EXISTS idx_history_refs_subject_uuid ON history_refs (subject_uuid_ordinal, write_uuid_ordinal)",
    """CREATE TABLE IF NOT EXISTS open_item_states (
  open_item_state_ordinal INTEGER PRIMARY KEY,  -- dense value ordinal (Phase 3
                                             -- normalization, "like history"; the
                                             -- rowid alias -- new values auto-assign max+1)
  open_item_state TEXT NOT NULL UNIQUE
)""",
    _seed_stmt("open_item_states", "open_item_state", SEED_OPEN_ITEM_STATES),
    # open_item_uuid_ordinal (walk 2 pass A, user rulings 2026-12-19):
    # the entity PK is the uuid registry's ORDINAL (FK onto `uuids`;
    # lockstep registration at mint). The views + render boundaries
    # keep the external key `open_item_id` (the uuid string -- user
    # ruling: retain rendering as x_id where it already exists).
    """CREATE TABLE IF NOT EXISTS open_items (
  open_item_uuid_ordinal INTEGER PRIMARY KEY REFERENCES uuids(uuid_ordinal),
  open_item_name    TEXT    NOT NULL UNIQUE COLLATE NOCASE,
  open_item_state_ordinal INTEGER NOT NULL REFERENCES open_item_states(open_item_state_ordinal),
                                             -- the indexed-value reference (normalization
                                             -- pass 1, user rulings 2026-12-19: the item
                                             -- carries the register's ORDINAL; the API
                                             -- boundary keeps the value vocabulary)
  open_item_body TEXT,
  created INTEGER NOT NULL,
  updated INTEGER NOT NULL,
  freeform_current  INTEGER DEFAULT NULL,
  freeform_pending  INTEGER DEFAULT NULL,
  freeform_total    INTEGER DEFAULT NULL,
  freeform_next     TEXT    DEFAULT NULL,
  freeform_last     TEXT    DEFAULT NULL,
  freeform_due      TEXT    DEFAULT NULL,
  freeform_priority TEXT    DEFAULT NULL
)""",
    # The view convention (user rulings 2026-12-19): `v<Table>` -- the
    # denormalized CHECK/REVIEW surface; NO stripping aliases (the view
    # exposes the register's disambiguated column name as-is).
    """CREATE VIEW IF NOT EXISTS vOpen_items AS
SELECT u.uuid AS open_item_id, o.open_item_name, k.open_item_state, o.open_item_body,
       o.created, o.updated, o.freeform_current, o.freeform_pending,
       o.freeform_total, o.freeform_next, o.freeform_last, o.freeform_due,
       o.freeform_priority
FROM open_items o JOIN open_item_states k
  ON k.open_item_state_ordinal = o.open_item_state_ordinal
JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal""",
    """CREATE TABLE IF NOT EXISTS ruling_states (
  ruling_state_ordinal INTEGER PRIMARY KEY,  -- dense value ordinal (Phase 3
                                             -- normalization, "like history"; the
                                             -- rowid alias -- new values auto-assign max+1)
  ruling_state TEXT NOT NULL UNIQUE
)""",
    _seed_stmt("ruling_states", "ruling_state", SEED_RULING_STATES),
    # ruling_uuid_ordinal (walk 2 pass E, user rulings 2026-12-19):
    # the entity PK is the uuid registry's ORDINAL (FK onto `uuids`;
    # lockstep registration at mint). The ruling_order references
    # ordinalize with it (this pass). Views + render boundaries
    # keep the external key `ruling_id` (the uuid string -- the x_id
    # ruling).
    """CREATE TABLE IF NOT EXISTS rulings (
  ruling_uuid_ordinal INTEGER PRIMARY KEY REFERENCES uuids(uuid_ordinal),
  ruling_name    TEXT    NOT NULL UNIQUE COLLATE NOCASE,
  ruling_state_ordinal INTEGER NOT NULL REFERENCES ruling_states(ruling_state_ordinal),
                                             -- the indexed-value reference (normalization
                                             -- pass 2, user rulings 2026-12-19: the ruling
                                             -- carries the register's ORDINAL; the API
                                             -- boundary keeps the value vocabulary)
  ruling_body    TEXT,
  created INTEGER NOT NULL,
  updated INTEGER NOT NULL
)""",
    # The view convention (user rulings 2026-12-19): `v<Table>` -- the
    # denormalized CHECK/REVIEW surface; NO stripping aliases (the view
    # exposes the register's disambiguated column name as-is).
    """CREATE VIEW IF NOT EXISTS vRulings AS
SELECT g.uuid AS ruling_id, r.ruling_name, k.ruling_state, r.ruling_body,
       r.created, r.updated
FROM rulings r JOIN ruling_states k
  ON k.ruling_state_ordinal = r.ruling_state_ordinal
JOIN uuids g ON g.uuid_ordinal = r.ruling_uuid_ordinal""",

    """CREATE TABLE IF NOT EXISTS autoexport_registers (
  root_uuid_ordinal INTEGER NOT NULL REFERENCES uuids(uuid_ordinal),
                                             -- walk 2 scope miss fixed
                                             -- (user-approved 2026-12-19):
                                             -- the register root is a LIVE
                                             -- entity (intention/chain/blade,
                                             -- all ordinalized) -- the uuid
                                             -- registry is the FK target.
  emit_path        TEXT     NOT NULL,
  emit_format      TEXT     NOT NULL,
  reblade_fidelity TEXT     NOT NULL DEFAULT 'out',  -- none | in | out | both
  last_sig         TEXT,                -- NULL until first successful export
  last_emitted     INTEGER,             -- Unix ns of last successful export
  created          INTEGER NOT NULL,
  PRIMARY KEY (root_uuid_ordinal, emit_path)
)""",
    # the register's denormalized CHECK/REVIEW surface (view convention):
    # root_uuid renders as the uuid string under the existing key.
    """CREATE VIEW IF NOT EXISTS vAutoexport_registers AS
SELECT u.uuid AS root_uuid, r.emit_path, r.emit_format, r.reblade_fidelity,
       r.last_sig, r.last_emitted, r.created
FROM autoexport_registers r
JOIN uuids u ON u.uuid_ordinal = r.root_uuid_ordinal""",
    """CREATE TABLE IF NOT EXISTS deflected_writes (
  deflected_write_ordinal INTEGER PRIMARY KEY AUTOINCREMENT,  -- dense ordinal (digit-based, per the 2026-12-18 naming convention: <thing>_ordinal); NOT a UUID; never a reblade endpoint
  created     INTEGER NOT NULL,                   -- Unix ns
  group_id    TEXT(36),                           -- UUIDv7; shared by the ops of one failed batch; NULL for a single call
  op          TEXT    NOT NULL,                   -- verb name; for batch rows: the op's name
  args        TEXT    NOT NULL,                   -- canonical JSON (sort_keys, compact; lists keep order)
  error       TEXT,                               -- 'code: message'; NULL on batch siblings
  state       TEXT    NOT NULL CHECK (state IN ('pending', 'cleared')),
  cleared_at  INTEGER
)""",
    "CREATE INDEX IF NOT EXISTS idx_deflected_writes_state ON deflected_writes (state)",
    """CREATE TABLE IF NOT EXISTS meta (
  k TEXT PRIMARY KEY,   -- armory-level key (k='saga' = the human-facing name; the in-db copy is the source of truth, the armory registry mirrors it)
  v TEXT NOT NULL
)""",
]


def _migrate_autoexport_registers(conn):
    """Idempotent migration for vambraces bootstrapped before reblade_fidelity
    existed: the table above was created without the column, so add it.
    SQLite allows ADD COLUMN with NOT NULL when the default is a constant."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(autoexport_registers)")}
    if "reblade_fidelity" not in cols:
        conn.execute(
            "ALTER TABLE autoexport_registers "
            "ADD COLUMN reblade_fidelity TEXT NOT NULL DEFAULT 'out'"
        )


def _migrate_open_items_freeform(conn):
    """Idempotent migration for vambraces bootstrapped before the seven
    freeform tracking columns existed: add any missing one to open_items
    (guarded per column, so a db missing any or all seven migrates safely).
    Fresh vambraces get all seven from the DDL above, so this no-ops there."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(open_items)")}
    for name, decl in (
        ("freeform_current", "INTEGER DEFAULT NULL"),
        ("freeform_pending", "INTEGER DEFAULT NULL"),
        ("freeform_total", "INTEGER DEFAULT NULL"),
        ("freeform_next", "TEXT DEFAULT NULL"),
        ("freeform_last", "TEXT DEFAULT NULL"),
        ("freeform_due", "TEXT DEFAULT NULL"),
        ("freeform_priority", "TEXT DEFAULT NULL"),
    ):
        if name not in cols:
            conn.execute("ALTER TABLE open_items ADD COLUMN %s %s" % (name, decl))


def _migrate_intentions_autolink(conn):
    """Idempotent migration for vambraces bootstrapped before no_autolink
    existed: the table above was created without the column, so add it.
    SQLite allows ADD COLUMN with NOT NULL when the default is a constant."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(intentions)")}
    if "no_autolink" not in cols:
        conn.execute(
            "ALTER TABLE intentions "
            "ADD COLUMN no_autolink INTEGER NOT NULL DEFAULT 0"
        )


def migrate_history_timestamp(conn, schema="hist"):
    """Idempotent migration for sidecars whose `history` table still carries
    the `created` column (renamed to `timestamp`, user ruling 2026-12-06 --
    `created` is not unique to the history table; genesis and every entity
    table keep their own `created` columns). Runs at every routed open via
    `_attach_history` -- bootstrap_sidecar fires only on a MISSING sidecar,
    so an existing one would never see it otherwise. RENAME COLUMN rewrites
    index definitions that reference the column (idx_history_subject_uuid
    follows along automatically); SQLite >= 3.35 required."""
    prefix = schema + "." if schema else ""
    cols = {r["name"] for r in conn.execute(
        "PRAGMA " + prefix + "table_info(history)")}
    if "created" in cols:
        conn.execute(
            "ALTER TABLE " + prefix + "history "
            "RENAME COLUMN created TO timestamp")


def _migrate_intentions_orientation(conn):
    """Idempotent migration for vambraces that still carry the excised
    `orientation` column (removed 2026-12-05): the W/B tier was a
    reference-system import with no live consumer — the autoexport register
    + reblades supersede it. DROP COLUMN in place; nothing else in the schema
    or the code touches the column, so no value travel is needed."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(intentions)")}
    if "orientation" in cols:
        conn.execute("ALTER TABLE intentions DROP COLUMN orientation")


def _migrate_terminology(conn):
    """Idempotent terminology-tightening migration for pre-existing vambraces
    (the 2026-11-27 rename: intention/reblade/armory vocabulary).

    Renames the four tables (dropping their old-named indexes) and renames
    the two affected columns, carrying the stored values along (register
    root_space). Each step is guarded, so fresh vambraces (the DDL in
    STATEMENTS already carries the new names) and already-migrated ones
    no-op. Table/column identifiers are static code constants; no
    user-supplied value ever reaches the SQL text.
    """
    tables = {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    for old, new in (
        ("chain_sections", "intentions"),
        ("chain_section_map", "chain_intention_map"),
        ("pointers", "reblades"),
        ("pointer_kinds", "reblade_kinds"),
    ):
        if old in tables and new not in tables:
            conn.execute("ALTER TABLE %s RENAME TO %s" % (old, new))
            tables.discard(old)
            tables.add(new)
    # SQLite does not rename index objects when their table is renamed; drop
    # the old-named ones so the DDL in STATEMENTS creates the new-named ones.
    indexes = {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index'")}
    for old_idx in ("idx_csm_section", "idx_pointers_dst"):
        if old_idx in indexes:
            conn.execute("DROP INDEX %s" % old_idx)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(chain_intention_map)")}
    if "section_id" in cols:
        conn.execute("ALTER TABLE chain_intention_map "
                     "RENAME COLUMN section_id TO intention_id")
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(autoexport_registers)")}
    if "pointer_fidelity" in cols:
        conn.execute("ALTER TABLE autoexport_registers "
                     "RENAME COLUMN pointer_fidelity TO reblade_fidelity")
    if "root_space" in cols:
        conn.execute("UPDATE autoexport_registers "
                     "SET root_space = 'intention' WHERE root_space = 'section'")


def bootstrap(conn):
    """Create the full schema on a fresh DB; no-op on an existing one.

    Idempotent: safe to run on every server start. Pre-existing vambraces are
    migrated in place (terminology rename first, then autoexport_registers
    gains reblade_fidelity if it predates that column too, then open_items
    gains the seven freeform tracking columns if it predates any of them,
    then intentions gains no_autolink if it predates the flag, then
    loses the excised orientation column if it predates the 2026-12-05
    excision).
    """
    _migrate_terminology(conn)
    for stmt in STATEMENTS:
        conn.execute(stmt)
    _migrate_autoexport_registers(conn)
    _migrate_open_items_freeform(conn)
    _migrate_intentions_autolink(conn)
    _migrate_intentions_orientation(conn)


# The per-vambrace history sidecar <key>.history.db (SPEC 3.17): a
# separate SQLite file beside <key>.db, ATTACHed at every routed open so
# an event row and the request it records land or roll back in ONE
# spanning BEGIN IMMEDIATE..COMMIT (SPEC 1.4). All-scalar, no JSON, no
# reason column: the row carries its own event identity (the write's op),
# and there is no raw body anywhere -- the write IS the why (the logs
# table retired with P2 of the proper-logs build).

SIDECAR_STATEMENTS = [
    # the append-only birth-frame index: one row per lineage birth
    # (equip / acquire today; regenesis = the deferred rewind appends its
    # own row without touching the earlier ones); it references the birth
    # event by history_ordinal only (same file as history)
    """CREATE TABLE IF NOT EXISTS genesis (
  kind       TEXT NOT NULL CHECK (kind IN ('equip', 'acquire', 'regenesis')),
  detail     TEXT,               -- acquire: the mythos source path; equip: NULL
  history_ordinal INTEGER,      -- the birth event (1 on a fresh lineage); the rows are the truth, this is the index
  created    INTEGER NOT NULL    -- Unix ns
)""",
    # the op-token register (walk 2 pass H, user rulings 2026-12-19):
    # stage 2 of the two-stage op-token ruling (2026-12-03) -- the
    # lookup register with DISTINCT class / action fields; history.op_id
    # records the normalized lookup index. The (class, action,
    # qualifier) triples mirror verbs.py's CLOSED vocabulary (_OP_TOKENS
    # + _OP_CLASSES x the action verbs' action enums x the qualified
    # variants -- 2026-12-01 ruling: the vocabulary is closed, no new
    # tokens). The op-qualifier rulings (2026-12-24): phase 1 added the
    # THIRD axis -- op_qualifier TEXT NOT NULL DEFAULT ''; phase 2 made
    # every minted token three-component (the base form's qualifier is
    # an explicit ''); phase 3 (seed surgery) made the seeds
    # ORDINAL-FREE -- the INSERT carries (op_class, op_action,
    # op_qualifier) only and the rowid auto-assigns DENSE ordinals in
    # statement order (sorted; the PK-collision hazard with renumbered
    # lists is eliminated and INSERT OR IGNORE dedupes on the VALUE
    # triple -- existing sidecars append safely). The base `ruling /
    # put` row is DROPPED -- dead under the op-token SHAPE rule (the
    # qualified set is exhaustive; no shape maps to it). Phase 4 (the
    # reorder fold, ruled 2026-12-24) drops the SIX base rows of the
    # ordering verbs (blade delete/insert/move, ruling delete/detach/
    # move -- dead under the shape rule: their footprints vary) and
    # seeds each verb's qualified pair -- `simple` (no twin: the
    # shift gate did not gap) and `reordered` (the rebuild recording:
    # a mid-chain insert's position
    # rides historical_blade_inserts, user ruling 2026-12-26) --
    # 33 rows total. FIVE bases are RESTORED (user rulings
    # 2026-12-26): `blade / delete` (delete records NOTHING beyond
    # its claimed row -- no family row, no twin), `blade / move`
    # (every move writes the SAME footprint -- ONE
    # historical_blade_moves row), `ruling / move` (pass 2),
    # `ruling / detach` (pass 3), and `ruling / delete` (pass 4: the
    # reorder set is retired) -- the qualified pairs never vary their
    # footprints -- 28 rows total. The register
    # is seeded at every sidecar bootstrap and FROZEN per vambrace;
    # the op value is SEEDED, not verb-aware. Old-shape sidecars are
    # NOT altered by CREATE IF NOT EXISTS -- per the no-installed-base
    # ruling the fix is direct (re-equip/rewrite); no migration
    # machinery.
    """CREATE TABLE IF NOT EXISTS historical_ops (
  op_id        INTEGER PRIMARY KEY,  -- rowid alias, dense
  op_class     TEXT NOT NULL,
  op_action    TEXT NOT NULL,
  op_qualifier TEXT NOT NULL DEFAULT '',
  UNIQUE (op_class, op_action, op_qualifier)
)""",
    """INSERT OR IGNORE INTO historical_ops (op_class, op_action, op_qualifier) VALUES
  ('blade', 'delete', ''),
  ('blade', 'edit', ''),
  ('blade', 'insert', 'reordered'), ('blade', 'insert', 'simple'),
  ('blade', 'move', ''),
  ('chain', 'delete', ''), ('chain', 'merge', ''),
  ('chain', 'put', ''), ('chain', 'split', ''),
  ('intention', 'attach', ''), ('intention', 'delete', ''),
  ('intention', 'detach', ''), ('intention', 'move', ''),
  ('intention', 'put', ''), ('intention', 'rename', ''),
  ('open_item', 'delete', ''), ('open_item', 'put', ''),
  ('reblade', 'delete', ''), ('reblade', 'put', ''),
  ('ruling', 'delete', ''),
  ('ruling', 'detach', ''),
  ('ruling', 'move', ''),
  ('ruling', 'put', 'body'), ('ruling', 'put', 'full'),
  ('ruling', 'put', 'parent'),
  ('vambrace', 'acquire', ''), ('vambrace', 'equip', ''),
  ('vambrace', 'saga', '')""",
    """CREATE TABLE IF NOT EXISTS history (
  history_ordinal INTEGER PRIMARY KEY, -- dense per-event ordinal, append-only, global emission order
  write_uuid_ordinal INTEGER NOT NULL REFERENCES historical_uuids(uuid_ordinal),
                                             -- the request's UUIDv7 as a registry ordinal
                                             -- (walk 2 op 3); every event of the request
                                             -- shares it; the uuid string lives in the
                                             -- sidecar's `historical_uuids` register
  write_rank_ordinal INTEGER NOT NULL,   -- the event's 1-based ordinal within its request
  op_id       INTEGER NOT NULL REFERENCES historical_ops(op_id),
                                     -- the event's op token as its register ordinal
                                     -- (walk 2 pass H; the timeline table carries
                                     -- FKs -- the op-3 shape; the register is
                                     -- SEEDED, not verb-aware -- the
                                     -- historical_reblade_kinds precedent). The
                                     -- rendered vocabulary stays `class / action`.
  subject_uuid_ordinal INTEGER NOT NULL
    REFERENCES historical_uuids(uuid_ordinal),
                                      -- the SUBJECT entity as a registry ordinal
                                      -- (walk 2 pass G); the uuid string lives in
                                      -- the sidecar's `historical_uuids` register
  timestamp   INTEGER NOT NULL      -- Unix ns (renamed from `created`,
                                     -- user ruling 2026-12-06: `created`
                                     -- is not unique to this table)
)""",
    # Phase-3 condensation (user directive 2026-12-20): the history table
    # is IDENTITY-ONLY -- the field / old_val / new_val value slots are
    # DROPPED (no migration machinery; re-emit policy). They carried only
    # Phase-2 stamp literals (the stamps themselves are REMOVED with the
    # condensation) or vestigial values; every family's payload lives in
    # its family table -- the slots were dead scaffolding. The row's
    # meaning is fully carried by (op, subject) + its write coordinates;
    # replay re-fires the verb.
    "CREATE INDEX IF NOT EXISTS idx_history_write_uuid_ordinal ON history (write_uuid_ordinal)",
    "CREATE INDEX IF NOT EXISTS idx_history_subject_uuid ON history (subject_uuid_ordinal, timestamp)",
    # The timeline's denormalized CHECK/REVIEW surface (user request
    # 2026-12-19): the view convention applied to the history table --
    # every registry reference renders back to its value: write_uuid_ordinal
    # -> the uuid under the EXISTING external key write_id (the x_id
    # ruling), op_id -> the token string (the rendered vocabulary:
    # `class / action`, with ` / qualifier` appended when non-empty --
    # op-qualifier phase 1), subject_uuid_ordinal -> the uuid under
    # subject_uuid.
    # The dense integers render as-is (they ARE the values). The
    # Phase-3 condensation dropped the field / old_val / new_val value
    # slots from the table -- the view renders identity only.
    """CREATE VIEW IF NOT EXISTS vHistory AS
SELECT h.history_ordinal, w.uuid AS write_id, h.write_rank_ordinal,
       o.op_class || ' / ' || o.op_action || CASE WHEN o.op_qualifier <> '' THEN ' / ' || o.op_qualifier ELSE '' END AS op,
       s.uuid AS subject_uuid,
       h.timestamp
FROM history h
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN historical_ops o ON o.op_id = h.op_id
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal""",
    # The blade-order twin (historical_blade_order, user-penned DDL
    # 2026-12-01) is RETIRED AND DROPPED (user ruling 2026-12-26): the
    # recording arc that emptied it -- chain_split's travel rode
    # historical_split_travel (M4, 2026-12-25); mid-chain inserts'
    # positions rode historical_blade_inserts (2026-12-26); deletes
    # record NOTHING beyond their claimed row (2026-12-26); moves'
    # landings ride historical_blade_moves (2026-12-26, below). The
    # shift gate (visit 5, 2026-12-07) survives as LIVE-side behavior
    # only. The ruling-order twin (historical_ruling_order) is ALSO
    # dropped (pass 5 -- a separate axis, retired by the multi-pass
    # ruling build). Old-shape sidecars keep the dead tables (CREATE IF
    # NOT EXISTS never drops; per the no-installed-base ruling the fix
    # is direct -- re-equip/rewrite).
    # the move-landing family (user ruling 2026-12-26): ONE row per
    # blade_move -- the destination chain + the RESOLVED landing index
    # (omitted index = tail; the verb resolves it pre-branch). The
    # blade rides the anchor row's subject (the family subject
    # principle); the source chain re-derives from the live data at
    # replay. PK+FK on history_ordinal (the 1:1 table is
    # self-describing -- the historical_blade_inserts precedent). Rows
    # mint NO history_refs mirror (the anchor is a pointer, not a
    # claim). The base token `blade / move` never varies its footprint
    # (every move writes exactly one row; the J1 true no-op writes
    # nothing at all).
    """CREATE TABLE IF NOT EXISTS historical_blade_moves (
    history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
    dst_chain_uuid_ordinal INTEGER NOT NULL,
    move_at_index INTEGER NOT NULL
)""",
    # the denormalized CHECK/REVIEW surface (view convention): the
    # registry references render as uuid strings under the EXISTING
    # external keys (the x_id ruling); the blade side JOINs off the
    # anchor history row's subject. subject_uuid (user ruling
    # 2026-12-27, renamed from source_uuid the same day to align
    # with vHistory's rendering): EVERY family view renders the
    # anchor history row's SUBJECT as subject_uuid, right after
    # write_id -- resolved
    # via the history row's subject_uuid_ordinal (the family-subject
    # principle made visible on the review surface).
"""CREATE VIEW IF NOT EXISTS vHistorical_blade_moves AS
SELECT f.history_ordinal, w.uuid AS write_id, s.uuid AS subject_uuid,
       s.uuid AS blade_id, c.uuid AS dst_chain_id, f.move_at_index
FROM historical_blade_moves f
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal
JOIN historical_uuids c ON c.uuid_ordinal = f.dst_chain_uuid_ordinal""",
    # the split-travel family (M4 recording, user-ruled 2026-12-25): ONE row
    # per MOVED blade of a chain_split -- the travel list is the ONLY
    # non-derivable datum of a split. The source's post-state re-derives on
    # replay (re-fire the verb); the moved blades' new-chain order IS the
    # blades[] argument order, captured here as travel_rank. This REPLACES
    # the as-is twin firing for chain_split (a split no longer writes
    # historical_blade_order); the new-chain uuid rides
    # new_chain_uuid_ordinal (the datum the historical_chain_merges note
    # flags as twin-dependent -- now carried here). travel_rank is 1-BASED
    # (the blade's rank within the travel -- the write_rank_ordinal
    # precedent); the live blade_pos is 0-based (travel_rank - 1). Same log
    # philosophy as the twins: no PK / index / constraint ceremony, rows mint
    # NO history_refs (the anchor is a pointer, not a claim), tagged with the
    # driver ANCHOR history_ordinal (write_id derives off the anchor history
    # row -- the write_uuid_ordinal column dropped, user ruling 2026-12-27).
    """CREATE TABLE IF NOT EXISTS historical_split_travel (
    history_ordinal INTEGER NOT NULL,
    new_chain_uuid_ordinal INTEGER,
    blade_uuid_ordinal INTEGER,
    travel_rank_ordinal INTEGER NOT NULL
)""",
    # the denormalized CHECK/REVIEW surface (view convention): the registry
    # references render as uuid strings under the EXISTING external keys (the
    # x_id ruling). travel_rank_ordinal renders as travel_rank -- a dense
    # rank, not a registry reference, so it denormalizes to nothing (just the
    # value under the conceptual name; the user-ruled view moniker).
"""CREATE VIEW IF NOT EXISTS vHistorical_split_travel AS
SELECT f.history_ordinal, w.uuid AS write_id, s.uuid AS subject_uuid,
       c.uuid AS new_chain_id, b.uuid AS blade_id,
       f.travel_rank_ordinal AS travel_rank
FROM historical_split_travel f
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN historical_uuids c ON c.uuid_ordinal = f.new_chain_uuid_ordinal
JOIN historical_uuids b ON b.uuid_ordinal = f.blade_uuid_ordinal""",
    # the mid-chain-insert argument family (user ruling 2026-12-26): ONE row
    # per blade_insert/reordered event -- the insert position argument is the
    # ONLY non-derivable datum of a mid-chain insert (the shift cascade and
    # the post-state re-derive by re-firing the verb against the replayed
    # pre-state). The chain/blade endpoints are NOT repeated here: they JOIN
    # off the historical_blades family row at the SAME history_ordinal (the
    # family subject principle -- the anchor row carries the subject). This
    # REPLACES the twin firing for mid-chain inserts (a reordered insert no
    # longer writes historical_blade_order); the tail append (simple) writes
    # NOTHING here. PK+FK on history_ordinal (user ruling 2026-12-26: the
    # 1:1 table is self-describing -- the historical_blades precedent);
    # insert_at_index is the argument VERBATIM as passed (0-based,
    # pre-state position -- the verb parameter's own name). Rows mint NO
    # history_refs mirror (the anchor is a pointer, not a claim).
    """CREATE TABLE IF NOT EXISTS historical_blade_inserts (
    history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
    insert_at_index INTEGER NOT NULL
)""",
    # the denormalized CHECK/REVIEW surface (view convention): the chain/blade
    # endpoints render as uuid strings via the historical_blades family row's
    # ordinals (the x_id ruling); insert_at_index passes through as a plain
    # integer (an argument value, not a registry reference -- it
    # denormalizes to nothing).
"""CREATE VIEW IF NOT EXISTS vHistorical_blade_inserts AS
SELECT f.history_ordinal, w.uuid AS write_id, s.uuid AS subject_uuid,
       c.uuid AS chain_id, b.uuid AS blade_id, f.insert_at_index
FROM historical_blade_inserts f
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal
JOIN historical_blades hb ON hb.history_ordinal = f.history_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN historical_uuids c ON c.uuid_ordinal = hb.chain_uuid_ordinal
JOIN historical_uuids b ON b.uuid_ordinal = hb.blade_uuid_ordinal""",
    # The ruling-order twin (historical_ruling_order, the fourth ordering
    # axis, ruled 2026-12-03) is RETIRED AND DROPPED (user ruling
    # 2026-12-26, pass 5): the multi-pass ruling build retired its faces
    # per verb -- put's gained-parent face rode historical_ruling_admin
    # (pass 1); the move / detach / delete REORDER faces retired
    # (passes 2-4: the recording is the admin row / claimed row + the
    # verb's mechanics; the gapless renumbering re-derives on replay by
    # re-firing the verb). ZERO writers remained -- the table + its view
    # are dropped. Old-shape sidecars keep the dead tables (CREATE IF
    # NOT EXISTS never drops; per the no-installed-base ruling the fix
    # is direct -- re-equip/rewrite). The LIVE ruling_order table + its
    # slot mechanics are UNAFFECTED (the fourth ordering axis lives on
    # the live side; the tail-append seating is by design -- rulings
    # have no list-insertion mechanics).
    # The ruling-family admin log (ruling recording redesign, settled
    # 2026-12-20 -- scratch/RULING_RECORDING_SPEC.md): the parentage
    # TRANSFERS (move / detach), recorded per departing parent. An
    # append-only ANCHORED log following the order-twin precedent --
    # history_ordinal is the verb row's anchor and is NOT unique (a
    # detach fans out to N admin rows under one history row: one per
    # popped parent; a move is exactly 1). No PK / index / FK ceremony:
    # a log, not a database (single server writer, per-request spanning
    # tx); the endpoint columns are sidecar-space historical_uuids
    # ordinals (the history-car rule). parent = the DEPARTING parent
    # (moved-from / detaching); extra is NULLable -- a move carries the
    # moved-to parent, a detach NULL (deliberately generic -- reserved
    # for a future op that needs a third id). The `reordered` flag is
    # RETIRED (op-qualifier phase 4, ruled 2026-12-24); the move /
    # detach / delete reorder faces retired in passes 2-4 (user ruling
    # 2026-12-26: base tokens) and the ruling-order TWIN is DROPPED in
    # pass 5 -- the ADMIN log IS the complete parentage record (the
    # gapless renumbering re-derives on replay by re-firing the verb).
    # Rows mint NO
    # history_refs row -- the anchor is a pointer,
    # not a claim; the table sits outside the full-bijection subject
    # set. The ruling family mints ZERO historical_reblades rows under
    # this design (the F5-UNIFIED borrowing is retired).
    """CREATE TABLE IF NOT EXISTS historical_ruling_admin (
    history_ordinal INTEGER NOT NULL,
    parent_uuid_ordinal INTEGER,
    extra_uuid_ordinal INTEGER
)""",
    # the denormalized CHECK/REVIEW surface (view convention): the
    # registry references render as uuid strings under the denormalized
    # external keys (parent_id / extra_id / write_id); extra is a LEFT
    # join (a detach's extra is NULL).
    """CREATE VIEW IF NOT EXISTS vHistorical_ruling_admin AS
SELECT f.history_ordinal, w.uuid AS write_id, s.uuid AS subject_uuid,
       p.uuid AS parent_id, e.uuid AS extra_id
FROM historical_ruling_admin f
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN historical_uuids p ON p.uuid_ordinal = f.parent_uuid_ordinal
LEFT JOIN historical_uuids e ON e.uuid_ordinal = f.extra_uuid_ordinal""",
    # the vambrace-ops family table (Phase 2 visit 1, ruled 2026-12-05):
    # one row per claiming history row of the vambrace ops (equip /
    # acquire / the saga rows; regenesis when the deferred rewind
    # lands), PK + FK onto history(history_ordinal) -- 1:1 with the claiming
    # rows. WIDE, new-value-only columns; the op tells replay which
    # column to read: source_uuid = the vambrace's own uuid on equip,
    # the SOURCE vambrace's uuid on acquire, the write_id on regenesis;
    # saga = the value on the saga rows (the equip's birth row carries
    # none -- sagas mint their own history rows). No history_refs
    # mirror -- outside the full-bijection subject set (the order-twin
    # precedent).
    """CREATE TABLE IF NOT EXISTS historical_vambrace_ops (
    history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
    source_uuid TEXT,
    saga       TEXT
)""",
    # the open-item-states register (normalization pass 1, ruled
    # 2026-12-19): the sidecar's OWN seeded copy of the live
    # open_item_states (the self-contained-lookup pattern -- the
    # historical_reblade_kinds precedent); historical_open_items'
    # state slot FKs it.
    """CREATE TABLE IF NOT EXISTS historical_open_item_states (
    open_item_state_ordinal INTEGER PRIMARY KEY,
    open_item_state TEXT NOT NULL UNIQUE
)""",
    _seed_stmt("historical_open_item_states", "open_item_state",
               SEED_OPEN_ITEM_STATES),
    # the open-items family table (Phase 2 visit 2, ruled 2026-12-05):
    # the COMPLETE POST-PUT image of the open_items row an open_item
    # put claims -- the wide SNAPSHOT shape (the historical_blade_order
    # species: the recorded datum is the state after the verb, not the
    # delta). Ten content columns mirror the live table's content
    # columns exactly; id / created / updated excluded (the anchor row
    # carries the uuid and created; updated is a machine-timestamp
    # sidekick, never an independent claim). history_ordinal = the
    # claiming row's PK, 1:1 (the request's UUIDv7 -- write_id -- derives
    # off the anchor history row; the double-anchor write_uuid_ordinal
    # column dropped, user ruling 2026-12-27). open_item / delete mints
    # ZERO rows here (replay walks the main history as the source of
    # truth; the delete's single identity-only row is the record --
    # ruled 2026-12-05). Rows mint NO history_refs mirror (the anchor
    # is a pointer, not a claim); the table sits outside the
    # full-bijection subject set (the visit-1 precedent). The PK
    # carries REFERENCES history(history_ordinal) like every sibling
    # family table (added 2026-12-22: the 2026-12-18 ruling "yeah
    # that's fine" CORRECTED -- its intent was to ADD the FK; the
    # original record took the negative read).
    # The nine content columns EXCEPT state ordinalized (content-
    # normalization walk 1, pass 5, ruled 2026-12-19): every row is the
    # COMPLETE POST-PUT SNAPSHOT of the live row, now normalized -- each
    # content value rides historical_freeform as a verb-aware ordinal
    # (NULL stays NULL -- the snapshot mirrors the live row; no
    # clear-tracking: the user's framing, "Every historical_open_item
    # row is a complete snapshot of the live row, just now normalized").
    # The open_item columns are NOT type-bound (user ruling: "We don't
    # enforce it and SQLite doesn't either") -- under the STRICT+ANY
    # register a quantity like current=5 rides as an INTEGER and "soon"
    # as text, each preserving its storage class. STATE stays
    # on its seeded register (historical_open_item_states -- pass 1, a
    # register value, not freeform). NO FKs on the freeform ordinals
    # (the history-car rule). The view (vHistorical_open_items)
    # denormalizes all nine back to text.
    """CREATE TABLE IF NOT EXISTS historical_open_items (
    history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
    open_item_name_ordinal      INTEGER,
    open_item_state_ordinal INTEGER REFERENCES historical_open_item_states(open_item_state_ordinal),
    open_item_body_ordinal      INTEGER,
    freeform_current_ordinal    INTEGER,
    freeform_pending_ordinal    INTEGER,
    freeform_total_ordinal      INTEGER,
    freeform_next_ordinal       INTEGER,
    freeform_last_ordinal       INTEGER,
    freeform_due_ordinal        INTEGER,
    freeform_priority_ordinal   INTEGER
)""",
    # The view convention (user rulings 2026-12-19): `v<Table>` -- the
    # denormalized CHECK/REVIEW surface for the sidecar family table;
    # NO stripping aliases (the register's disambiguated column name
    # is exposed as-is).
    """CREATE VIEW IF NOT EXISTS vHistorical_open_items AS
SELECT f.history_ordinal, w.uuid AS write_id, s.uuid AS subject_uuid,
       f_n.freeform_value AS open_item_name,
       k.open_item_state, f_b.freeform_value AS open_item_body,
       f_cu.freeform_value AS freeform_current, f_pe.freeform_value AS freeform_pending,
       f_to.freeform_value AS freeform_total, f_nx.freeform_value AS freeform_next,
       f_la.freeform_value AS freeform_last, f_du.freeform_value AS freeform_due,
       f_pr.freeform_value AS freeform_priority
FROM historical_open_items f
JOIN historical_open_item_states k ON k.open_item_state_ordinal = f.open_item_state_ordinal
LEFT JOIN historical_freeform f_n ON f_n.freeform_ordinal = f.open_item_name_ordinal
LEFT JOIN historical_freeform f_b ON f_b.freeform_ordinal = f.open_item_body_ordinal
LEFT JOIN historical_freeform f_cu ON f_cu.freeform_ordinal = f.freeform_current_ordinal
LEFT JOIN historical_freeform f_pe ON f_pe.freeform_ordinal = f.freeform_pending_ordinal
LEFT JOIN historical_freeform f_to ON f_to.freeform_ordinal = f.freeform_total_ordinal
LEFT JOIN historical_freeform f_nx ON f_nx.freeform_ordinal = f.freeform_next_ordinal
LEFT JOIN historical_freeform f_la ON f_la.freeform_ordinal = f.freeform_last_ordinal
LEFT JOIN historical_freeform f_du ON f_du.freeform_ordinal = f.freeform_due_ordinal
LEFT JOIN historical_freeform f_pr ON f_pr.freeform_ordinal = f.freeform_priority_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal""",
    # the intention-entity family table (Phase 2 visit 3, ruled
    # 2026-12-06; put + delete first): the COMPLETE POST-PUT image of
    # the intentions row an `intention / put` claims -- the wide
    # SNAPSHOT shape (visit 2's precedent): intention_name + no_autolink are the
    # row's ENTIRE content surface (id/created/updated excluded -- the
    # anchor row carries the uuid; the subject is "derived on the JOIN
    # walk", so intention_id is excluded too -- the user-penned DDL
    # minus the subject column). Covers the fresh mint AND the
    # refining-only update row (the post-image) AND the chain_put /
    # chain_split ride-along mints (the family op) AND the orphan-rescue
    # pen birth (minted under ruling detach but op `intention / put`
    # per the family-op ruling; uniform treatment -- the token IS the
    # family; seeded no_autolink=1; user ruling 2026-12-18). `intention /
    # delete` mints ZERO family rows (the visit-2 precedent -- replay
    # re-fires delete by uuid off the anchor); rename / detach join at
    # their own visits. REFERENCES per the ruling-#5 anchor mechanic
    # (user discretion 2026-12-06). Rows mint NO history rows and NO
    # history_refs mirror (the anchor is a pointer, not a claim); the
    # table sits outside the full-bijection subject set.
    # intention_name_ordinal (content-normalization walk 1, pass 3,
    # ruled 2026-12-19): the name rides historical_freeform as a
    # VERB-AWARE ordinal (the blade pass's blade_body_ordinal
    # precedent). NOT NULL: every mint site carries the name -- the
    # verb's fresh + refining-only rows, the chain_put / chain_split
    # ride-along fresh + refining-only, the rename post-image, the move
    # fresh-destination ride-along, and the pen birth (the constant
    # ORPHAN_PEN registers like any other value). NO FK (the history-car
    # rule).
    # no_autolink is a 0/1 flag, NOT freeform -- it stays. The view
    # (vHistorical_intentions) denormalizes the ordinal back to text.
    """CREATE TABLE IF NOT EXISTS historical_intentions (
    history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
    intention_name_ordinal INTEGER NOT NULL,
    no_autolink INTEGER NOT NULL DEFAULT 0
)""",
    # The view convention (user ruling 2026-12-19): `v<Table>` -- the
    # denormalized CHECK/REVIEW surface; the rendering column keeps the
    # pre-normalization name (intention_name) -- the vHistorical_blades
    # precedent; no_autolink renders as-is.
    """CREATE VIEW IF NOT EXISTS vHistorical_intentions AS
SELECT f.history_ordinal, w.uuid AS write_id, s.uuid AS subject_uuid,
  fr.freeform_value AS intention_name, f.no_autolink
FROM historical_intentions f
LEFT JOIN historical_freeform fr ON fr.freeform_ordinal = f.intention_name_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal""",
    # the membership-event family table (Phase 2 visit 3, ruled
    # 2026-12-06; the detach visit + the attach hook): the chain
    # endpoint of every `intention / attach` and `intention / detach`
    # history row -- the subject is the INTENTION (the anchor row's
    # uuid, ruling 2026-12-06; "derived on the JOIN walk"), so the
    # table carries the NON-SUBJECT endpoint only: chain_uuid_ordinal (the
    # user-penned DDL minus intention_id). One row per membership
    # event: the attach hook claims each newly inserted map row, the
    # detach claims each popped row. No history rows and no
    # history_refs mirror (the anchor is a pointer, not a claim); the
    # table sits outside the full-bijection subject set.
    """CREATE TABLE IF NOT EXISTS historical_chain_intention_map (
    history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
    chain_uuid_ordinal INTEGER NOT NULL
)""",
    # the denormalized CHECK/REVIEW surface (view convention): the
    # registry references render as uuid strings under the EXISTING
    # external keys (the x_id ruling).
"""CREATE VIEW IF NOT EXISTS vHistorical_chain_intention_map AS
SELECT f.history_ordinal, w.uuid AS write_id, s.uuid AS subject_uuid,
       c.uuid AS chain_id
FROM historical_chain_intention_map f
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN historical_uuids c ON c.uuid_ordinal = f.chain_uuid_ordinal""",
    # the intention-move family table (Phase 2 visit-3 extension, ruled
    # 2026-12-06): the two NON-SUBJECT endpoints of every `intention /
    # move` history row -- the subject is the SOURCE intention (the
    # membership being popped; the anchor row's uuid, "derived on the
    # JOIN walk"), so the table carries chain_uuid_ordinal (the mover) +
    # to_intention_uuid_ordinal (the destination) and never the source. One row
    # per moved chain (a batch move = N rows, one per chain). No history
    # rows and no history_refs mirror (the anchor is a pointer, not a
    # claim); the table sits outside the full-bijection subject set.
    """CREATE TABLE IF NOT EXISTS historical_intention_moves (
    history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
    chain_uuid_ordinal        INTEGER NOT NULL,
    to_intention_uuid_ordinal INTEGER NOT NULL
)""",
    # the denormalized CHECK/REVIEW surface (view convention): the
    # registry references render as uuid strings under the EXISTING
    # external keys (the x_id ruling).
"""CREATE VIEW IF NOT EXISTS vHistorical_intention_moves AS
SELECT f.history_ordinal, w.uuid AS write_id, s.uuid AS subject_uuid,
       c.uuid AS chain_id, t.uuid AS to_intention_id
FROM historical_intention_moves f
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN historical_uuids c ON c.uuid_ordinal = f.chain_uuid_ordinal
JOIN historical_uuids t ON t.uuid_ordinal = f.to_intention_uuid_ordinal""",
    # the chain-header family table (Phase 2 chain-family visit, ruled
    # 2026-12-06): the post-put name image -- the WIDE SNAPSHOT shape
    # (the historical_open_items / historical_intentions species:
    # the recorded datum is the state AFTER the verb, not the delta).
    # Covers ALL THREE `chain / put` row sites -- the fresh birth, the
    # rename's post-image (the old name stays derivable: walk the prior
    # snapshots -- the visit-1 new-value-only ruling). (The orphan-rescue
    # pen birth moved OUT of this table -- user ruling 2026-12-18: the
    # pen is an intention now, riding historical_intentions.)
    # `chain / delete` mints ZERO family rows
    # (the visit-2 precedent #5: the forensic row is
    # identity-only -- op + subject; the name no longer rides the row;
    # replay re-fires the delete by uuid).
    # No history_refs mirror (the order-twin + visit-1/2/3 precedent);
    # the table sits outside the full-bijection subject set.
    # chain_name_ordinal (content-normalization walk 1, pass 4, ruled
    # 2026-12-19): the name rides historical_freeform as a VERB-AWARE
    # ordinal (the intention pass's intention_name_ordinal precedent).
    # NOT NULL -- a chain always has a name (birth requires it, rename
    # always sets it, no clear path). THREE capture sites: the chain_put
    # fresh birth, the chain_put rename post-image, and the chain_split
    # driver (the new chain's name -- the visit-4 family-carrier
    # ruling). The pen is no longer here (migrated to the intention
    # family by the carrier work); chain / delete mints ZERO family
    # rows (the visit-2 precedent). NO FK (the history-car rule). The
    # view (vHistorical_chains) denormalizes the ordinal back to text.
    """CREATE TABLE IF NOT EXISTS historical_chains (
    history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
    chain_name_ordinal INTEGER NOT NULL
)""",
    # The view convention (user ruling 2026-12-19): `v<Table>` -- the
    # denormalized CHECK/REVIEW surface; the rendering column keeps the
    # pre-normalization name (chain_name) -- the vHistorical_intentions
    # precedent; no stripping aliases.
    """CREATE VIEW IF NOT EXISTS vHistorical_chains AS
SELECT f.history_ordinal, w.uuid AS write_id, s.uuid AS subject_uuid,
  fr.freeform_value AS chain_name
FROM historical_chains f
LEFT JOIN historical_freeform fr ON fr.freeform_ordinal = f.chain_name_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal""",
    # the blade value-address family table (Phase 2 blade-family visit,
    # ruled 2026-12-07): mirrors the live `blades` row -- a VALUE
    # ADDRESS table "just like in the live db" (membership and the text
    # value are distinct axes; their coexistence here is MIRRORING the
    # live db with deference to reconstruction needs, not conflation).
    # Every claiming blade op's history_ordinal
    # gets exactly ONE family row (PK 1:1): insert (the new text), edit
    # (the post-text -- the identical-text stale-ref reconciliation
    # included; "nothing
    # changes except text value"). TWO members LEFT the family (user
    # rulings 2026-12-26): blade DELETE mints NO family row at all --
    # its base token `blade / delete` claims the history row alone (the
    # replay contract is fully carried by the identity row + the verb's
    # mechanics: the chain resolves from the blade, the shift
    # re-derives); blade MOVE LEFT too -- its landing rides
    # historical_blade_moves (the post-text mirror was snapshot
    # convenience: move doesn't change text, the text stands in the
    # blade's own insert/edit rows). The `reordered` flag column is
    # RETIRED (op-qualifier phase 4, ruled 2026-12-24); INSERT is now
    # the family's ONLY qualified verb (`blade / insert /
    # simple|reordered` -- the qualifier IS the recording footprint:
    # mid-chain inserts ride historical_blade_inserts). The blade-order
    # twin (historical_blade_order) is RETIRED ENTIRELY (user ruling
    # 2026-12-26 -- dropped; its last writer, move, left for
    # historical_blade_moves), so replay branches on the token + the
    # argument tables (PENDING 7, recording side only here; the full
    # replay-consequence examination is reserved for the replay
    # branch). chain_split / chain_merge bypass
    # this table entirely (replay-side: split = full automatic rewrite,
    # merge = full automatic append -- deterministic from the verb).
    # No history_refs mirror (the family-table precedent); the table
    # sits outside the full-bijection subject set.
    # blade_body_ordinal (content-normalization walk 1, pass 2, ruled
    # 2026-12-19): the body text rides historical_freeform as a
    # VERB-AWARE ordinal (the reblade pass's note_ordinal precedent).
    # NOT NULL: every family member carries the text -- insert / edit
    # (the post-image; move / delete left the family -- user ruling
    # 2026-12-26). PK0 lives in
    # the convention (a cleared value would mint ordinal 0) but blade
    # text has no clear path, so the register always holds a real
    # value. NO FK (the history-car rule). The view (vHistorical_blades)
    # denormalizes the ordinal back to text for the check surfaces.
    """CREATE TABLE IF NOT EXISTS historical_blades (
    history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
    chain_uuid_ordinal INTEGER NOT NULL,
    blade_uuid_ordinal INTEGER NOT NULL,
    blade_body_ordinal INTEGER NOT NULL,
    -- blade_epithet_ordinal (user ruling 2026-12-28): the post-image
    -- of the blade's epithet -- NULL = absent. The verb-aware ordinal
    -- rides hist.historical_epithets (NO FK -- the history-car rule,
    -- the blade_body_ordinal precedent). The RECORDING FOOTPRINT is
    -- unchanged: the ordinal rides the EXISTING family row, no new
    -- op token.
    blade_epithet_ordinal INTEGER
)""",
    # The view convention (user ruling 2026-12-19): `v<Table>` -- the
    # denormalized CHECK/REVIEW surface (the battery's family checks
    # read the view; the pins stay value-shaped). NO stripping aliases;
    # the rendering column keeps the pre-normalization name (blade_body)
    # -- the vHistorical_reblades precedent.
    """CREATE VIEW IF NOT EXISTS vHistorical_blades AS
SELECT f.history_ordinal, w.uuid AS write_id, s.uuid AS subject_uuid,
       c.uuid AS chain_id, g.uuid AS blade_id,
       fr.freeform_value AS blade_body,
       e.epithet AS blade_epithet
FROM historical_blades f
LEFT JOIN historical_freeform fr ON fr.freeform_ordinal = f.blade_body_ordinal
LEFT JOIN historical_epithets e ON e.epithet_ordinal = f.blade_epithet_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN historical_uuids c ON c.uuid_ordinal = f.chain_uuid_ordinal
JOIN historical_uuids g ON g.uuid_ordinal = f.blade_uuid_ordinal
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal""",
    # Phase 2 visit 6 (the reblade family, ruled 2026-12-09): the FLOOR
    # shape for ALL reblades -- the basic family first. The ruling
    # family's F5-UNIFIED borrowing (visit 7, ruled 2026-12-18: the
    # ruled-at parentage rows rode THIS table with kind='ruled-at') is
    # RETIRED (user ruling 2026-12-20, the recording redesign): ruled-at
    # rows record into historical_ruling_admin + the twin reorder sets
    # instead; THIS table stays reserved for the reblade family's own
    # non-ruled-at work.
    # One row per claiming history row (PK 1:1): the kind
    # IS the field (the 2026-11-29 framework convention) moved off the
    # row + the non-subject endpoint (the subject = src rides the
    # anchor, never repeated) + the reclaimed note. dst_uuid_ordinal serves
    # BOTH verbs: put = the born endpoint, delete = the dead endpoint
    # (replay re-fires the delete by the (src, dst, kind) triple --
    # the edge has no single-uuid identity, so the family row is
    # load-bearing); the anchor's op token tells replay birth-vs-death.
    # The delete row's note is NULL (ruled 2026-12-09: replay doesn't
    # care; caching the live note onto an otherwise straightforward
    # delete would make it care). No history_refs mirror (the
    # family-table precedent); an idempotent duplicate put claims
    # nothing.
    # Normalization step 2 (user ruling 2026-12-18): the kind column
    # becomes the indexed-value reference (reblade_kind_ordinal), and
    # the sidecar carries its OWN kinds register -- historical_reblades
    # references it, self-contained within the db (the user's rule:
    # "We want lookup tables to be self-contained within each db per
    # whatever is actually getting looked up"; the pattern extrapolates
    # to any future lookup table: a live register + a seeded
    # historical twin, seeded directly at equip/bootstrap alongside its
    # live counterpart -- same seeds, same ordinals).
    """CREATE TABLE IF NOT EXISTS historical_reblade_kinds (
    reblade_kind_ordinal INTEGER PRIMARY KEY,
    reblade_kind  TEXT NOT NULL UNIQUE
)""",
    _seed_stmt("historical_reblade_kinds", "reblade_kind",
               SEED_REBLADE_KINDS),
    # The freeform register (content-normalization walk 1, pass 1, ruled
    # 2026-12-19): ONE register for everything the user passes (names +
    # bodies + notes + quantities) -- the history db is append-only and
    # lax on constraints, so a single register suffices ("it's a raw
    # table" -- no seeding, no standalone pass; born with the first
    # family that needs it). PK0 semantics (the visit-2 record): a
    # CLEARED value carries ordinal 0 (absent from the register -- the
    # register holds only real values >= 1); an ABSENT value is NULL.
    # NO FKs: the history car uses none ("zero reason to use FKs in the
    # history car so zero reason to constraint a verb-aware ordinal") --
    # the ordinal is assigned VERB-AWARE at write time (the resolver
    # registers on demand + looks up).
    # STRICT + ANY (the approved solution report, user-ratified
    # 2026-12-19; supersedes the original TEXT declaration -- an agent
    # choice made before the type question existed): the column carries
    # NO affinity, so every incoming value stores AS-IS with its SQLite
    # storage class intact (integer / real / text / blob; NULL remains
    # prohibited by NOT NULL). The open_item tracking fields are NOT
    # type-bound ("we don't enforce it and SQLite doesn't either"), so a
    # quantity like 5 must survive as an integer through the denormalizing
    # views -- no CAST / GLOB reconstruction downstream. Uniqueness is
    # STORAGE-CLASS-SENSITIVE via the expression index: INTEGER 5, REAL
    # 5.0, and TEXT '5' are DISTINCT registrations (deliberate -- they
    # are different values the user passed); within a class, SQLite's
    # normal equality applies. The column is named freeform_VALUE (the
    # rename rides the change: freeform_value was never an accurate
    # description). Requires SQLite >= 3.37.0 (STRICT tables; this
    # machine: 3.45.3).
    """CREATE TABLE IF NOT EXISTS historical_freeform (
    freeform_ordinal INTEGER PRIMARY KEY,
    freeform_value   ANY NOT NULL
) STRICT""",
    """CREATE UNIQUE INDEX IF NOT EXISTS ux_historical_freeform_value
ON historical_freeform (typeof(freeform_value), freeform_value)""",
    # The uuid registry (content-normalization walk 1, pass 1; the
    # uuid LEG of walk 2 builds on it). Born NOW for the move-note
    # datum (the moved ruled-at reblade rows carry the OLD parent's
    # uuid -- user ruling 2026-12-18 -- here as a verb-aware ordinal).
    # Walk 2 extends it: the live `uuids` register + lockstep birth
    # registration + every entity reference -> ordinal. Until then,
    # registration is ON-DEMAND (INSERT OR IGNORE + lookup) -- the
    # lookup finds existing registrations, so assignments stay
    # consistent. NO FK (the history-car rule).
    # The epithets twin (user ruling 2026-12-28): the sidecar leg of the
    # blade epithet register -- same shape, same BINARY (case-sensitive)
    # uniqueness; VERB-ASSIGNED growth (no seeds -- the verb registers at
    # write time, the _hist_epithet_ordinal resolver). Self-contained within
    # the history db (the self-contained-lookup pattern); NEVER cross-file
    # (sidecar reads join this register, main reads join `epithets`).
    """CREATE TABLE IF NOT EXISTS historical_epithets (
    epithet_ordinal INTEGER PRIMARY KEY,
    epithet         TEXT NOT NULL UNIQUE  -- BINARY collation: case-SENSITIVE
)""",
    """CREATE TABLE IF NOT EXISTS historical_uuids (
    uuid_ordinal INTEGER PRIMARY KEY,
    uuid         TEXT NOT NULL UNIQUE
)""",
    # note_ordinal: the POLYMORPHIC reference (walk 1, pass 1).
    # Reblade rows (reblade / put, / delete): the note text rides
    # historical_freeform (PK0: cleared = 0, absent = NULL). Moved
    # ruled-at rows (ruling / move + the split's move dispositions):
    # the OLD parent's uuid rides historical_uuids. The view
    # (vHistorical_reblades) resolves both ways op-aware. NO FK
    # (the history-car rule -- verb-aware ordinals).
    """CREATE TABLE IF NOT EXISTS historical_reblades (
    history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
    reblade_kind_ordinal INTEGER NOT NULL REFERENCES historical_reblade_kinds(reblade_kind_ordinal),
    dst_uuid_ordinal INTEGER NOT NULL,
                                             -- walk 2 pass F: the non-subject
                                             -- endpoint's sidecar-space ordinal
                                             -- (historical_uuids; NO FK -- the
                                             -- history-car rule); resolved at
                                             -- the flush-dispatch boundary
    note_ordinal INTEGER
)""",
    # The view convention (user ruling 2026-12-19): `v<Table>` -- the
    # denormalized CHECK/REVIEW surface for the sidecar family table
    # (the battery's family checks read the view; the pins stay
    # value-shaped). Production rendering keeps the JOIN shape. NO
    # stripping aliases -- the register's disambiguated column name
    # (`reblade_kind`) is exposed as-is (the user's correction).
    # Walk 1 pass 1: note resolves OP-AWARE -- moved ruled-at rows
    # (kind 'ruled-at' with a non-NULL note_ordinal; clone/detach rows
    # carry NULL and reblade_put cannot carry ruled-at, protected_kind)
    # render the OLD parent's uuid from historical_uuids; every other
    # row renders the freeform text from historical_freeform. A
    # CLEARED note (note_ordinal = 0) misses both joins -> NULL.
    """CREATE VIEW IF NOT EXISTS vHistorical_reblades AS
SELECT f.history_ordinal, w.uuid AS write_id, s.uuid AS subject_uuid,
       k.reblade_kind, dd.uuid AS dst_uuid,
  CASE WHEN k.reblade_kind = 'ruled-at' AND f.note_ordinal IS NOT NULL
       THEN u.uuid ELSE fr.freeform_value END AS note
FROM historical_reblades f
JOIN historical_reblade_kinds k ON k.reblade_kind_ordinal = f.reblade_kind_ordinal
LEFT JOIN historical_freeform fr ON fr.freeform_ordinal = f.note_ordinal
LEFT JOIN historical_uuids u ON u.uuid_ordinal = f.note_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN historical_uuids dd ON dd.uuid_ordinal = f.dst_uuid_ordinal
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal""",
    # the ruling-states register (normalization pass 2, ruled
    # 2026-12-19): the sidecar's OWN seeded copy of the live
    # ruling_states (the self-contained-lookup pattern -- the
    # historical_reblade_kinds precedent); historical_rulings'
    # state slot FKs it.
    """CREATE TABLE IF NOT EXISTS historical_ruling_states (
    ruling_state_ordinal INTEGER PRIMARY KEY,
    ruling_state TEXT NOT NULL UNIQUE
)""",
    _seed_stmt("historical_ruling_states", "ruling_state",
               SEED_RULING_STATES),
    # Phase 2 visit 7 (the ruling family, ruled 2026-12-18): the WIDE
    # SNAPSHOT (the open_item precedent) of a ruling's content surface
    # -- ruling_name / state / ruling_body, the COMPLETE POST-PUT image
    # as it stands AFTER the put. Fed by `ruling / put` content rows
    # ONLY (the fresh mint + a content change; a parents-only put claims
    # NO family row -- the 2026-12-20 recording redesign); move / detach
    # record into historical_ruling_admin + the twin reorder sets (the
    # redesign retired the family from historical_reblades -- the
    # F5-UNIFIED borrowing is superseded); delete mints ZERO family rows
    # (the visit-2 precedent #5 -- replay re-fires the delete by uuid
    # off the anchor; the forensic name no longer rides the row). The
    # pen birth rides the intention family (op `intention / put`,
    # historical_intentions -- the carrier migration 2026-12-18).
    # id / created / updated excluded (the anchor row carries the uuid
    # + created; updated is the machine-timestamp sidekick, never an
    # independent claim). REFERENCES per the ruling-#5 anchor mechanic.
    # Rows mint NO history rows and NO history_refs mirror; the table
    # sits outside the full-bijection subject set.
    # ruling_name_ordinal / ruling_body_ordinal (content-normalization
    # walk 1, pass 6, ruled 2026-12-19 -- the LAST walk-1 family): the
    # name + body ride historical_freeform as verb-aware ordinals (the
    # open_item pass's precedent). STATE stays on its seeded register
    # (historical_ruling_states -- pass 2, a register value, not
    # freeform). The wide-snapshot substance stands (the COMPLETE
    # POST-PUT image; a clear records NULL); its storage changed. The
    # view (vHistorical_rulings) denormalizes both back. NO FKs on the
    # freeform ordinals (the history-car rule).
    """CREATE TABLE IF NOT EXISTS historical_rulings (
    history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
    ruling_name_ordinal       INTEGER NOT NULL,
    ruling_state_ordinal INTEGER NOT NULL REFERENCES historical_ruling_states(ruling_state_ordinal),
    ruling_body_ordinal       INTEGER
)""",
    # The view convention (user rulings 2026-12-19): `v<Table>` -- the
    # denormalized CHECK/REVIEW surface for the sidecar family table;
    # NO stripping aliases (the register's disambiguated column name is
    # exposed as-is).
    """CREATE VIEW IF NOT EXISTS vHistorical_rulings AS
SELECT f.history_ordinal, w.uuid AS write_id, s.uuid AS subject_uuid,
       f_n.freeform_value AS ruling_name, k.ruling_state,
       f_b.freeform_value AS ruling_body
FROM historical_rulings f
JOIN historical_ruling_states k ON k.ruling_state_ordinal = f.ruling_state_ordinal
LEFT JOIN historical_freeform f_n ON f_n.freeform_ordinal = f.ruling_name_ordinal
LEFT JOIN historical_freeform f_b ON f_b.freeform_ordinal = f.ruling_body_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal""",
    # The field sweep (2026-12-18, scratch/HISTORY_FIELD_SWEEP.md) found
    # the ONE fourth-bucket gap: `chain_merge.into` (the survivor's
    # uuid). The driver row's value slot carried it pre-stamp (the
    # 2026-12-01 ruling: fold->into slots into the old/new form), but
    # the 2026-12-07 COMPLETE flip overwrote the slots, the merge mints
    # no other carrier (twin-exempt; the ruling-order twin fires only
    # when the relink changes the survivor's list), and replay needs
    # `into` to re-fire the verb. The fix (user ruling 2026-12-18,
    # option A): a one-payload family row per merge -- the survivor's
    # uuid. The row SET is unchanged (the driver remains the merge's
    # ONLY history row); the controlled-fanning alternative (extra
    # historical_blade_order rows for the appended positions) was
    # rejected: a bunch of extra rows/columns when there is only one
    # actual target. Split is NO LONGER twin-dependent (M4 recording,
    # user ruling 2026-12-25): its new-chain uuid rides
    # historical_split_travel.new_chain_uuid_ordinal -- the twin-dependency
    # noted here is resolved by the M4 family.
    """CREATE TABLE IF NOT EXISTS historical_chain_merges (
    history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
    into_uuid_ordinal INTEGER NOT NULL
)""",
    # the denormalized CHECK/REVIEW surface (view convention): the
    # registry references render as uuid strings under the EXISTING
    # external keys (the x_id ruling).
"""CREATE VIEW IF NOT EXISTS vHistorical_chain_merges AS
SELECT f.history_ordinal, w.uuid AS write_id, s.uuid AS subject_uuid,
       i.uuid AS into_uuid
FROM historical_chain_merges f
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN historical_uuids i ON i.uuid_ordinal = f.into_uuid_ordinal""",
]


def bootstrap_sidecar(conn):
    """Create the history sidecar schema on a fresh <key>.history.db;
    no-op on an existing one. CREATE IF NOT EXISTS makes re-bootstrapping
    idempotent, so pre-existing sidecars survive (mirroring bootstrap for
    the main db)."""
    for stmt in SIDECAR_STATEMENTS:
        conn.execute(stmt)
