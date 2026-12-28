# Qatena Spec — v1

**Status:** implementable contract for the settled design in `DESIGN.md`.

**Runtime:** Python 3, stdlib `sqlite3`, a single stdio MCP server process (goose extension).
One database file per vambrace, created and owned by the server (§1.9, §3.18). The server is the **sole write
surface**: no other process or tool may open any vambrace file for writes — the one sanctioned exception is
the autoexport child process' single small per-export transaction (§3.18).

## 1. Conventions

### 1.1 Identity

- All IDs are UUIDv7, canonical lowercase hyphenated 36-char strings. The server mints them
  (`uuid.uuid7()`-equivalent); clients never generate IDs.
- Stored as `TEXT(36)` for v1. The `BLOB(16)` conversion (storage-only; the tool surface keeps
  36-char strings either way) is **deferred** until the features get properly fixed up
  (ruled 2026-12-02) — text verifies cleanly in a regular db viewer; binary blobs would not.
- The only non-UUID ID: the sidecar timeline's dense `history_ordinal` (per event, global emission
  order). `write_id` is a UUIDv7 minted per request (§1.5). Timeline rows are never reblade
  endpoints.
- Validation is **UUIDv7-strict** (user ruling 2026-12-28, the pattern conform): every
  uuid-shaped pattern and every compiled checker validates the VERSION NIBBLE (the third group's
  leading `7`), not just the 36-char lowercase shape — "core key identity" is not sloppy, and
  every tracked uuid is a minted UUIDv7. Consequence: a well-formed but wrong-version (or
  upper-case) uuid is `validation_failed`, never `not_found`. One reference, every site: the
  entity-id properties on BOTH surfaces (the standalone schemas + the batch `args_<verb>`
  blocks, §3.9 — TWO-PLACE), the `vambrace` routing key (§1.9), and the runtime checkers
  (`verbs._UUID_RE` at the six verb-site shape checks, `server._ANY_UUID_RE` at the furnish root
  gate — its former any-version / any-case looseness retired, every tracked uuid being v7).
  The schema patterns are CLIENT-SIDE ADVISORY (the MCP client enforces them; the server does
  not re-validate schema patterns at runtime) — the compiled checkers are the runtime
  enforcement points.
  - One behavior shift follows for the id-or-name resolvers: a wrong-version string that
    previously matched the loose shape and took the ID branch (resolving to `not_found` when
    unknown) now falls through to the NAME branch — e.g. an `intention` move's `to_intention`
    would mint an intention NAMED by that string. Pathological input only: every real uuid is
    v7 lowercase, so no live address is affected.

### 1.2 Timestamps

- **Storage:** `INTEGER` — Unix epoch **nanoseconds** (Python `time.time_ns()`).
- **Tool surface:** rendered and accepted as ISO-8601 UTC with milliseconds,
  `2026-11-27T06:31:00.123Z`. (Raw storage is agent-irrelevant by design; precision outranks
  human readability of the raw value.)

### 1.3 Names and aliases

- Every named entity's alias column is `UNIQUE` **within its own table** (space).
- Uniqueness and matching are **case-insensitive** (`COLLATE NOCASE`).
- **Cross-space collisions are allowed**: the same name may exist in multiple spaces (a name can
  carry real meaning at multiple strata). Consequence for auto-linking: an exact name match mints
  a `name-ref` to *every* entity bearing that name (at most one per space), and the response
  enumerates each minted reblade.
- **The exception — a blade's epithet** (user ruling 2026-12-28): the blade's optional key-like
  label is NOT an alias. Its per-chain uniqueness is **CASE-SENSITIVE** (the `epithets` register
  keys on exact text — `Name` and `name` are distinct entries; a deliberate break from the house
  NOCASE — the whole-project case-sensitivity move is a separate future consideration). Epithets
  are never autolink targets and never resolve by name (§1.6).

### 1.4 Transactions

- Every write verb runs in exactly one transaction: `BEGIN IMMEDIATE` → work → `COMMIT`.
  Any failure → `ROLLBACK`. Fail-closed: a partial write is never observable.
- `batch` is one transaction spanning N ops applied **in order**; later ops observe earlier
  ops' effects (including auto-linking against them).
- Reads (`get`, `search`, `list`, `reblades_of`, `follow`, `history`) are side-effect-free:
  they mint no history rows and no `history_refs`.

### 1.5 System-minted history

The timeline is system-minted and lives in TWO files of the vambrace:

- the sidecar `<key>.history.db` — the `history` event rows + the `genesis` birth frames +
  the Phase 2 family tables (§3.17; the blade-order and ruling-order twins are both
  DROPPED — user ruling 2026-12-26; the recordings are the family / argument tables below):
  - `historical_vambrace_ops` — visit 1
  - `historical_open_items` — visit 2
  - `historical_intentions` / `historical_chain_intention_map` / `historical_intention_moves`
    — visit 3 + its extension
  - `historical_chains` — visit 4
  - `historical_blades` — visit 5
  - `historical_reblades` — visit 6
  - `historical_rulings` — visit 7
  - `historical_ruling_admin` — ruling recording redesign, 2026-12-20: the ruling family's
    parentage-event log (move / detach TRANSFERS + put GAINED-PARENT rows -- user ruling
    2026-12-26; the anchor is NOT unique — a detach / multi-parent put fans out)
  - `historical_chain_merges` — field-sweep gap-fix, 2026-12-18
  - `historical_reblade_kinds` — Phase 3 normalization step 2, 2026-12-18: the sidecar's OWN
    seeded kinds register — the self-contained-lookup pattern
  - `historical_open_item_states` / `historical_ruling_states` — Phase 3 normalization
    passes 1 / 2, 2026-12-19: the sidecar's OWN seeded states registers — the same pattern
  - `historical_freeform` / `historical_uuids` — content normalization walk 1, pass 1,
    2026-12-19: the raw freeform register (STRICT + ANY, `freeform_value`, since walk 1
    pass 5, 2026-12-19) + the uuid registry — no FKs, verb-aware ordinals
  - `historical_split_travel` — M4 split recording, user ruling 2026-12-25: the split's
    travel list (ONE row per moved blade, travel_rank 1-based) — replaces chain_split's
    as-is `historical_blade_order` twin firing
  - `historical_blade_inserts` — mid-chain-insert argument family, user ruling
    2026-12-26: ONE row per reordered `blade_insert` (the insert position argument
    verbatim) — replaces the insert's as-is `historical_blade_order` twin firing
  - `historical_blade_moves` — move-landing family, user ruling 2026-12-26: ONE row
    per `blade_move` (dst chain + the resolved landing index) — the twin's last
    writer left; `historical_blade_order` is DROPPED in the same ruling
  - `historical_epithets` — epithet twin, user ruling 2026-12-28: the sidecar's
    OWN leg of the `epithets` register (same shape, verb-assigned growth — NOT
    seeded, BINARY case-sensitive): registers each blade epithet post-image
    ordinal at recording time, same spanning write transaction
  - `historical_ruling_order` — RETIRED AND DROPPED (pass 5, user ruling 2026-12-26):
    the ruling-order twin; its writers were retired by the multi-pass ruling build
    (put placement rides `historical_ruling_admin`; the move / detach / delete reorder
    faces re-derive on replay by re-firing the verb); the LIVE `ruling_order` axis is
    UNAFFECTED
- the main db's `history_refs` — a 1:1 mirror of the sidecar's event keys, landed in the
  SAME spanning transaction.

**Three ids.**

- **`write_id`** — a UUIDv7 minted ONCE per MCP-level request (a `batch` is one
  request; every event of the request shares it). Indexed, not unique; it is the
  request's time coordinate — rewind cuts (deferred) land on `write_id`
  boundaries. STORAGE (walk 2, user rulings 2026-12-19): the uuid is registered
  per db and referenced as `write_uuid_ordinal` (the main db's `uuids` registry /
  the sidecar's `historical_uuids` — the self-contained-lookup pattern); every
  reader renders the string back under the UNCHANGED `write_id` API key.
- **`write_rank_ordinal`** (storage; the API key stays `write_index`) — the event's
  1-based ordinal within its request; it spans the request's batched ops in
  emission order. Renamed from `write_ordinal` in walk 2 op 1 (user ruling
  2026-12-19: "Rank is used over pos because this value does matter for
  addressing.").
- **`history_ordinal`** — a dense, strictly-increasing integer, one per row-modifying
  event. It is the PRIMARY KEY of the sidecar `history` and of the main
  `history_refs` — the SAME set in both files, never out of sync — and its order is
  the global emission order (which keeps `write_id`s in intended order, even within
  a millisecond).

**What is an event.** A request's `history` rows are the PRIMARY (the requested
verb's own row) plus the RIDE-ALONGS — the request's parameters that
independently describe a discrete, unrelated action (`saga` on `equip`,
`intentions` on `chain_put` / `chain_split`, the host-side `rulings` array on
`chain_put` / `blade_insert` / `open_item` `put`), each in its own family `op` under its
own entity as its `subject_uuid_ordinal`. EVERYTHING INHERENT to the verb mints no row: it is
re-derived when the recorded verb is re-fired on replay (§3.17). A
request that modifies no in-scope row mints no row — a true no-op is not an event;
its `write_id` is minted but unrecorded.

**`history_refs`** (main db) — one row per `history` event:
`(history_ordinal, write_uuid_ordinal, write_rank_ordinal, subject_uuid_ordinal)` — `subject_uuid_ordinal` is the SUBJECT entity (a registry ordinal, walk 2 pass G). It is
a 1:1 mirror of join keys, not a fan-out: cross-entity effects live in the entity
tables — the family tables carry the payloads (the `history` row itself is
identity-only since the Phase-3 condensation, §3.17). Append-only and permanent — a request's refs
outlive every entity they name; a rewind rewrites entity tables only, never refs.

The settled verb surface has **no history-write verb**: there is no reason for a user
to drive the timeline at all — the system's own footprint.

### 1.6 Auto-linking

- **Triggers:** blade text writes — `blade_insert`, `blade_edit`, and their `batch` forms.
  (`chain_put` carries no body text, so names written there do not link; the reverse leg —
  a fresh entity's name scanned against EXISTING blades at mint time — is the Sync below.)
- **Exact matches:** each token of the written text equal to a registered alias
  (case-insensitive) mints a `name-ref` reblade from the written blade to that entity.
  Idempotent: an existing `(src, dst, kind)` is not duplicated.
- **Candidates:** registered aliases that do *not* exact-match but fuzzy-match some token —
  the alias begins with a token of ≥ 4 chars, or Levenshtein distance ≤ 2 to a token —
  are returned in the response (max 5, each with the token that triggered it).
  **Never linked silently.**
- **Reconciliation** (`blade_edit`): the blade's outgoing `name-ref` reblades are recomputed
  from scratch; stale ones are deleted, new ones minted. Both lists appear in the response.
- **Sync (the retroactive leg, user ruling 2026-12-25):** every entity minted in a name-ref
  space syncs DIRECTLY after its core mint operation and before the write moves to the next
  history-ID-generating operation — the mint scans the EXISTING blade text for exact
  word-boundary matches of the entity's name and mints `name-ref` reblades (blade → entity)
  for each hit. Mint sites: `chain_put` fresh, `intention` put fresh, `open_item` put fresh,
  the host-side intention ride-along mints, the `chain_split` clone chain, the `intention`
  move's fresh destination. Same consequence shape as the autolink leg: disk-only (NO history
  rows — replay re-fires the mint verb and the sync re-derives), idempotent. A
  `no_autolink=1` mint skips (a flagged entity is not in the name-ref space); a later 1→0
  flip does NOT re-sync. Boundary: the sync rides VERB mint operations — acquire's bulk
  as-is import is not a mint operation, and renames are not mints.
- Registered alias set = the name columns of the chain, intention, and open item
  tables (`chain_name` / `intention_name` / `open_item_name` -- chain names, intention
  names with `no_autolink=0`, open item names).
  Rulings are NEVER autolink targets (ruled 2026-12-03): ruling parentage is the
  explicit `ruled-at` edge family (the `ruling` verb, §3.22), never word-boundary
  matching.
- **Epithets are NEVER autolink targets** (user ruling 2026-12-28): a blade's
  optional epithet mints no alias-registry entry, is never a name-ref target,
  and never resolves by name — addressing stays uuid + position. An epithet
  matching an entity name mints nothing; the blade BODY's autolink is
  undisturbed.

### 1.7 Reblade endpoints

- A valid endpoint is any UUID resolving in `chains`, `blades`, `intentions`,
  `open_items`, or `rulings`. Reblades, history rows, and state registers are **not** endpoints.
- `reblades.src_uuid_ordinal` / `dst_uuid_ordinal` are FKs onto the `uuids` registry (the shared namespace), but the endpoint SPACE is validated **by the server** —
  the endpoint space is polymorphic.
- Reblades carry **no UUID of their own**; identity is `(src_uuid, dst_uuid, kind)` — the edge is a
  relationship between UUIDs, and the triple fully determines it: a self-UUID would carry no
  identifying content of its own, an indirection onto the very triple that finds it.
  Storage-wise (Phase 3 normalization step 2, user ruling 2026-12-18) the kind leg is the
  `reblade_kinds` register's ORDINAL — the PK is `(src_uuid_ordinal, dst_uuid_ordinal, reblade_kind_ordinal)` (walk 2 pass F: the endpoint legs are the uuids registry's ordinals);
  the value vocabulary `(src, dst, kind)` is unchanged at the API / prose level.
- Deleting a chain or blade cascade-deletes its **outgoing** reblades and **reports** incoming
  ones in the response (they may still be meaningful; retarget or remove explicitly).
- `chain_merge` retargets reblades aimed at the dissolved header onto the survivor; the
  dissolved UUID stops resolving (recoverable via its `history_refs` trace → `history`).

### 1.8 Invariants (enforced server-side, inside the write transaction)

- `blade_order.blade_pos` is **gapless 0..n−1 per chain**; re-established in the same transaction as
  any blade insert / delete / move / split / merge.
- Intention membership writes and the owning chain's `updated` are always written together.
- Auto-log (§1.5) and auto-linking (§1.6) are part of the write transaction, not afterthoughts.
- The history layer is append-only: no verb updates or deletes a sidecar `history` / `genesis` row or a main `history_refs` row.

### 1.9 Vambrace routing (multi-vambrace)

- Every entity lives in a **vambrace** — one Qatena database file. The armory dir defaults to
  `%LOCALAPPDATA%\Qatena` (falling back to `./.qatena` when `LOCALAPPDATA` is unset);
  `QATENA_ARMORY` is an optional override; the server creates it at startup.
  A vambrace file is `<armory_dir>/<key>.db` by default (the `move` action relocates the file
  pair; the registry row's `path` is the record of location, §3.18).
- A vambrace is created only by the `vambrace` verb (§3.18), on two paths: `action: "equip"`
  mints a UUIDv7, instantiates `<key>.db` fresh and empty, bootstraps its schema, and returns
  exactly `{"vambrace": "<UUIDv7>"}`; `action: "acquire"` imports a mythos snapshot (a
  whole-vambrace snapshot file) as a NEW vambrace — the key is minted by the armory, and the
  key carried by the snapshot file is provenance, not identity. The minted UUIDv7 is the
  vambrace's **key** (its routing identity).
- Every other verb takes a **required** `vambrace` argument = the routing key. Key format:
  36-char lowercase hyphenated, version nibble 7 —
  `^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$`.
- **Fail closed; no default vambrace, ever.** Missing key → `missing_vambrace`; malformed key →
  `malformed_vambrace`; key with no registry row → `unknown_vambrace`.
  The server never silently creates a vambrace or falls back to another.
- Routing state is the ARMORY REGISTRY (`<armory>/armory.db`, §3.18) — the ground truth for
  vambrace behavior: a key routes only when its row exists and is LIVE (a waylaid vambrace is
  NOT routable), and the row's `path` column resolves the db file, so a relocated vambrace
  routes to its actual location. An unregistered stray file is not a vambrace; a row whose
  file is gone fails closed. No in-memory cache: routing survives server restart. Each call
  opens a fresh connection to its vambrace. The lifecycle state is NOT the file location —
  the `<armory>/waylay/` subdir is RETIRED: the waylaid flag lives in the registry row, set
  by the key-bearing `waylay` / `recover` / `dismantle` actions; the file never moves.
- `QATENA_DB` (the old single-database env var, default `./.qatena/qatena.db`) is **retired** —
  replaced by `QATENA_ARMORY`.

## 2. DDL

Connection pragmas (server sets on every connection):

```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;   -- safe under WAL, fast
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;
```

### Core

```sql
CREATE TABLE chains (
  chain_uuid_ordinal INTEGER PRIMARY KEY REFERENCES uuids(uuid_ordinal),
                                             -- entity PK = the uuid registry's ordinal (walk 2 pass C;
                                             -- lockstep registration at mint); views + render boundaries
                                             -- keep the external key `chain_id` (the x_id ruling)
  chain_name TEXT NOT NULL UNIQUE COLLATE NOCASE,  -- alias
  created INTEGER NOT NULL,                        -- Unix ns
  updated INTEGER NOT NULL
);

CREATE TABLE intentions (
  intention_uuid_ordinal INTEGER PRIMARY KEY REFERENCES uuids(uuid_ordinal),
                                             -- entity PK = the uuid registry's ordinal (walk 2 pass B;
                                             -- lockstep registration at mint); views + render boundaries
                                             -- keep the external key `intention_id` (the x_id ruling)
  intention_name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  no_autolink INTEGER NOT NULL DEFAULT 0,          -- 1 = excluded from the alias registry
  created     INTEGER NOT NULL,
  updated     INTEGER NOT NULL
);

CREATE TABLE chain_intention_map (
  chain_uuid_ordinal INTEGER NOT NULL REFERENCES chains(chain_uuid_ordinal) ON DELETE CASCADE,
  intention_uuid_ordinal INTEGER NOT NULL REFERENCES uuids(uuid_ordinal),
                                             -- the FK onto uuids REPLACES the FK onto intentions
                                             -- (walk 2 pass B; the ON DELETE CASCADE intent is
                                             -- covered by the delete GATE)
  PRIMARY KEY (chain_uuid_ordinal, intention_uuid_ordinal)
);
CREATE INDEX idx_csm_intention ON chain_intention_map (intention_uuid_ordinal);

-- The epithets register (user ruling 2026-12-28): the blade's optional
-- key-like label, ordinalized like every normalized value -- but
-- VERB-ASSIGNED GROWTH, NOT a seeded register: no seeds, the register
-- starts empty, each write registers a new distinct epithet on demand
-- (the resolvers `_epithet_ordinal` / `_hist_epithet_ordinal`).
-- CASE-SENSITIVE -- a DELIBERATE break from the house NOCASE: the UNIQUE
-- keeps SQLite's default BINARY collation, so "Name" and "name" are
-- DISTINCT register entries (the other strata keep NOCASE; the
-- whole-project case-sensitivity move is a separate consideration).
-- The sidecar carries its OWN twin `historical_epithets` (the
-- self-contained-lookup pattern).
CREATE TABLE epithets (
  epithet_ordinal INTEGER PRIMARY KEY,  -- dense, verb-assigned (rowid alias)
  epithet         TEXT NOT NULL UNIQUE  -- BINARY collation: case-SENSITIVE
);

CREATE TABLE blades (
  blade_uuid_ordinal INTEGER PRIMARY KEY REFERENCES uuids(uuid_ordinal),
                                             -- entity PK = the uuid registry's ordinal (walk 2 pass D;
                                             -- lockstep registration at mint); views + render
                                             -- boundaries keep the external key `blade_id`
  chain_uuid_ordinal INTEGER NOT NULL REFERENCES chains(chain_uuid_ordinal) ON DELETE CASCADE,
  blade_body TEXT    NOT NULL,
  blade_epithet_ordinal INTEGER REFERENCES epithets(epithet_ordinal),
                                             -- the optional working-reference label (user ruling
                                             -- 2026-12-28): NULL is the ABSENT sentinel (an
                                             -- empty/whitespace-only epithet records as NULL);
                                             -- the per-chain UNIQUE below gives the label its
                                             -- key-like scope; a collision retries once
                                             -- verb-side with the epithet mangled to
                                             -- `epithet::blade_id` (the dedupe retry; NULLs are
                                             -- distinct in SQLite UNIQUE, so unlabeled blades
                                             -- never collide)
  created  INTEGER NOT NULL,
  updated  INTEGER NOT NULL,
  UNIQUE (chain_uuid_ordinal, blade_epithet_ordinal)
);
CREATE INDEX idx_blades_chain ON blades (chain_uuid_ordinal);

-- One total order per chain. `blade_pos` is the design's INDEX: 0-based, gapless.
CREATE TABLE blade_order (
  chain_uuid_ordinal INTEGER NOT NULL REFERENCES chains(chain_uuid_ordinal) ON DELETE CASCADE,
  blade_uuid_ordinal INTEGER NOT NULL REFERENCES blades(blade_uuid_ordinal) ON DELETE CASCADE,
  blade_pos INTEGER NOT NULL,
  PRIMARY KEY (chain_uuid_ordinal, blade_pos),
  UNIQUE (chain_uuid_ordinal, blade_uuid_ordinal)
);
-- The fourth ordering axis (ruled 2026-12-03): a ruling's per-parent slot list --
-- essentially identical to blade_order (0-based gapless per parent). The parent
-- is polymorphic (chain / blade / open item / intention), so no FK: the three
-- delete verbs sweep the slots of a dying parent explicitly (intention delete
-- GATES on ruling parents -- user ruling 2026-12-18 -- so it never sweeps).
CREATE TABLE ruling_order (
  parent_uuid_ordinal INTEGER NOT NULL,  -- the ruling's parent entity (polymorphic; NO FK --
                                         -- the uuids registry is the shared namespace;
                                         -- walk 2 pass E)
  ruling_uuid_ordinal INTEGER NOT NULL REFERENCES rulings(ruling_uuid_ordinal)
                                         ON DELETE CASCADE,
                                         -- the slot rows BELONG to the ruling: when it dies
                                         -- they die with it (user ruling 2026-12-20, item 16).
                                         -- ZERO runtime change -- under the prior bare
                                         -- NO ACTION every ruling death was ALREADY preceded
                                         -- by its slot-row drop (the force1 rebuild, the
                                         -- cascade-kill sweeps), so the cascade never fires:
                                         -- purely declarative.
  ruling_pos INTEGER NOT NULL,
  PRIMARY KEY (parent_uuid_ordinal, ruling_pos),
  UNIQUE (parent_uuid_ordinal, ruling_uuid_ordinal)
);

CREATE TABLE reblade_kinds (                        -- seeded register, extensible
  reblade_kind_ordinal INTEGER PRIMARY KEY,  -- dense value ordinal (Phase 3
                                             -- normalization step 1, "like
                                             -- history" -- the rowid alias;
                                             -- new values auto-assign max+1)
  reblade_kind TEXT NOT NULL UNIQUE  -- the value (renamed from `kind`, Phase 3
                                     -- normalization step 2, user ruling
                                     -- 2026-12-18: reblades references the
                                     -- ORDINAL, not the value)
);
INSERT INTO reblade_kinds (reblade_kind_ordinal, reblade_kind) VALUES
  (1, 'name-ref'), (2, 'supersedes'), (3, 'part-of'), (4, 'source'), (5, 'see'),
  (6, 'conflict'), (7, 'depends-on'), (8, 'ruled-at');

CREATE TABLE reblades (
  src_uuid_ordinal INTEGER NOT NULL REFERENCES uuids(uuid_ordinal),
                                             -- endpoint, validated server-side (polymorphic);
                                             -- walk 2 pass F: the ordinal into the uuids
                                             -- registry (the shared namespace)
  dst_uuid_ordinal INTEGER NOT NULL REFERENCES uuids(uuid_ordinal),
                                             -- the same walk 2 pass F treatment
  reblade_kind_ordinal INTEGER NOT NULL REFERENCES reblade_kinds(reblade_kind_ordinal),
                                 -- the indexed-value reference (Phase 3
                                 -- normalization step 2, user ruling
                                 -- 2026-12-18: the edge carries the register's
                                 -- ORDINAL, not the value string; the API
                                 -- boundary keeps the value vocabulary)
  note     TEXT,
  created  INTEGER NOT NULL,
  PRIMARY KEY (src_uuid_ordinal, dst_uuid_ordinal, reblade_kind_ordinal)
);
CREATE INDEX idx_reblades_dst ON reblades (dst_uuid_ordinal);

-- The uuid registry (content-normalization walk 2's uuid leg; user word
-- 2026-12-19: "add `uuids` to the live table, just for placeholder
-- parity"). Same shape as the sidecar's historical_uuids (the
-- self-contained-lookup pattern: the registry lives in each db for
-- whatever that db looks up). BORN as a placeholder; walk 2's
-- write_id lineage pass (op 2) ACTIVATED it: the lockstep registration
-- writes every request's write_id here (the resolver `_main_uuid_ordinal`);
-- the entity-family passes (A-F) ordinalize the entity references into it.
CREATE TABLE uuids (
  uuid_ordinal INTEGER PRIMARY KEY,
  uuid         TEXT NOT NULL UNIQUE
);

-- The live PASSTHROUGH placeholder views (user ruling 2026-12-19:
-- "create placeholder views on the live tables as you go ... mainly so I
-- can observe what's getting (ostensibly) touched in the live tables" +
-- "structural tables, too"). Plain SELECT * mirrors, SINCE UPGRADED by walk 2 (the uuid leg,
-- passes C/D/E): the entity + structural views below render their ordinal
-- columns back to uuid strings -- the x_id ruling: the external keys stay
-- `chain_id` / `blade_id` / `intention_id` / `parent_id` / `ruling_id`. The
-- families that already carry denormalized views (vReblades / vOpen_items
-- / vRulings -- the state/kind legs) render their endpoints / PKs the same
-- way (passes A/E/F).
CREATE VIEW vChains AS
SELECT u.uuid AS chain_id, c.chain_name, c.created, c.updated
FROM chains c JOIN uuids u ON u.uuid_ordinal = c.chain_uuid_ordinal;

CREATE VIEW vBlades AS
SELECT g.uuid AS blade_id, u.uuid AS chain_id, b.blade_body,
       e.epithet AS blade_epithet, b.created, b.updated
FROM blades b
JOIN uuids u ON u.uuid_ordinal = b.chain_uuid_ordinal
JOIN uuids g ON g.uuid_ordinal = b.blade_uuid_ordinal
LEFT JOIN epithets e ON e.epithet_ordinal = b.blade_epithet_ordinal;

CREATE VIEW vIntentions AS
SELECT u.uuid AS intention_id, i.intention_name, i.no_autolink, i.created, i.updated
FROM intentions i JOIN uuids u ON u.uuid_ordinal = i.intention_uuid_ordinal;

CREATE VIEW vBlade_order AS
SELECT u.uuid AS chain_id, g.uuid AS blade_id, o.blade_pos
FROM blade_order o
JOIN uuids u ON u.uuid_ordinal = o.chain_uuid_ordinal
JOIN uuids g ON g.uuid_ordinal = o.blade_uuid_ordinal;

CREATE VIEW vRuling_order AS
SELECT p.uuid AS parent_id, g.uuid AS ruling_id, o.ruling_pos
FROM ruling_order o
JOIN uuids p ON p.uuid_ordinal = o.parent_uuid_ordinal
JOIN uuids g ON g.uuid_ordinal = o.ruling_uuid_ordinal;

CREATE VIEW vChain_intention_map AS
SELECT w.uuid AS chain_id, u.uuid AS intention_id
FROM chain_intention_map m
JOIN uuids u ON u.uuid_ordinal = m.intention_uuid_ordinal
JOIN uuids w ON w.uuid_ordinal = m.chain_uuid_ordinal;

-- The view convention (user ruling 2026-12-19): `v<Table>` -- the v prefix
-- disambiguates views from tables in the db viewer. A view denormalizes an
-- ordinal reference back to its register's TEXT value: the CHECK/REVIEW
-- surfaces read the views and expect plain text (checking against ordinals
-- "doesn't tell us if we're storing correctly"); production rendering
-- (responses / mythos / autoexport) keeps the register-JOIN shape.
-- NO stripping aliases: the view exposes the register's DISAMBIGUATED
-- column name as-is (user correction 2026-12-19, verbatim: "Don't strip
-- away the type label in the view. That completely defeats the renames we
-- did" -- `reblade_kind`, never `kind`; the rule generalizes: the future
-- passes' state views expose `open_item_state` / `ruling_state`, never
-- bare `state`).
CREATE VIEW IF NOT EXISTS vReblades AS
SELECT s.uuid AS src_uuid, d.uuid AS dst_uuid, k.reblade_kind, r.note, r.created
FROM reblades r JOIN reblade_kinds k
  ON k.reblade_kind_ordinal = r.reblade_kind_ordinal
JOIN uuids s ON s.uuid_ordinal = r.src_uuid_ordinal
JOIN uuids d ON d.uuid_ordinal = r.dst_uuid_ordinal;
```

**Intentions are the view layer.** Chains and intentions are many-to-many: a chain can belong to **any number of intentions** (including zero), and an intention can contain any number of chains — overlapping membership is the design, not an exception. Membership is written via `chain_put` (add-only merge), `chain_split` (initialize a fresh chain), and `intention` detach (remove one membership), with `batch` as the full-picture escape hatch, and cascade-deletes with the chain. Membership is chain-only: operational entities (open items, rulings) are not filed into intentions.

### Armory (per-vambrace meta)

```sql
CREATE TABLE IF NOT EXISTS meta (
  k TEXT PRIMARY KEY,   -- armory-level key (k='saga' = the human-facing name; the in-db copy is the source of truth, the armory registry mirrors it)
  v TEXT NOT NULL
)
```

In `schema.STATEMENTS`, so `schema.bootstrap` (idempotent, runs on every routed open) applies it to
whatever db files are present — no separate migration code. v1 has exactly one key: `k='saga'`. The in-db copy
is the source of truth; the armory registry mirrors it and is the record of the vambrace's LOCATION + the
saga-conflict ground truth (§3.18).

### Non-core (creative-project tracking)

```sql
-- No `logs` table: the timeline lives in the sidecar `<key>.history.db`
-- (`history` + `genesis` + the two order snapshot logs, §3.17). The main db
-- carries the live projection plus the 1:1 event mirror below: the SAME
-- history_ordinal set as the sidecar's history table, never out of sync (one
-- spanning transaction over both files). No UNIQUE constraint: the server
-- is the sole writer.
CREATE TABLE IF NOT EXISTS history_refs (
  history_ordinal INTEGER PRIMARY KEY,      -- dense per-event ordinal, global emission order
  write_uuid_ordinal INTEGER NOT NULL REFERENCES uuids(uuid_ordinal),
                                             -- the request's UUIDv7 as a registry ordinal
                                             -- (walk 2 op 3, user rulings 2026-12-19); indexed,
                                             -- NOT unique; the uuid string lives in the `uuids`
                                             -- registry -- readers render it back under the
                                             -- unchanged `write_id` API key
  write_rank_ordinal INTEGER NOT NULL,       -- the event's 1-based ordinal within its request
                                             -- (renamed from `write_ordinal`, walk 2 op 1)
  subject_uuid_ordinal INTEGER NOT NULL
    REFERENCES uuids(uuid_ordinal)         -- the SUBJECT entity as a registry ordinal
                                             -- (walk 2 pass G); the uuid string lives in
                                             -- the `uuids` registry
);
CREATE INDEX IF NOT EXISTS idx_history_refs_write_uuid_ordinal ON history_refs (write_uuid_ordinal);
CREATE INDEX IF NOT EXISTS idx_history_refs_subject_uuid ON history_refs (subject_uuid_ordinal, write_uuid_ordinal);

CREATE TABLE open_item_states (
  open_item_state_ordinal INTEGER PRIMARY KEY,  -- dense value ordinal (Phase 3
                                             -- normalization, "like history"; the
                                             -- rowid alias -- new values auto-assign
                                             -- max+1)
  open_item_state TEXT NOT NULL UNIQUE
);
INSERT INTO open_item_states (open_item_state_ordinal, open_item_state) VALUES (1, 'open'), (2, 'shelved'), (3, 'resolved');

CREATE TABLE open_items (
  open_item_uuid_ordinal INTEGER PRIMARY KEY REFERENCES uuids(uuid_ordinal),
                                             -- entity PK = the uuid registry's ordinal (walk 2 pass A;
                                             -- lockstep registration at mint); the views + render
                                             -- boundaries keep the external key `open_item_id`
                                             -- (the x_id ruling)
  open_item_name TEXT NOT NULL UNIQUE COLLATE NOCASE,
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
);

-- The view convention (user rulings 2026-12-19): `v<Table>` -- the denormalized
-- CHECK/REVIEW surface; NO stripping aliases (the view exposes the register's
-- disambiguated column name `open_item_state` as-is -- pass 1).
CREATE VIEW IF NOT EXISTS vOpen_items AS
SELECT u.uuid AS open_item_id, o.open_item_name, k.open_item_state, o.open_item_body,
       o.created, o.updated, o.freeform_current, o.freeform_pending,
       o.freeform_total, o.freeform_next, o.freeform_last, o.freeform_due,
       o.freeform_priority
FROM open_items o JOIN open_item_states k
  ON k.open_item_state_ordinal = o.open_item_state_ordinal
JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal;

CREATE TABLE ruling_states (
  ruling_state_ordinal INTEGER PRIMARY KEY,  -- dense value ordinal (Phase 3
                                             -- normalization, "like history"; the
                                             -- rowid alias -- new values auto-assign
                                             -- max+1)
  ruling_state TEXT NOT NULL UNIQUE
);
INSERT OR IGNORE INTO ruling_states (ruling_state) VALUES ('active'), ('corrected'), ('deferred'), ('final'), ('obsolete'), ('proposed'), ('rejected'), ('retracted'), ('superseded');

CREATE TABLE rulings (
  ruling_uuid_ordinal INTEGER PRIMARY KEY REFERENCES uuids(uuid_ordinal),
                                             -- entity PK = the uuid registry's ordinal (walk 2 pass E;
                                             -- lockstep registration at mint); views + render boundaries
                                             -- keep the external key `ruling_id` (the x_id ruling)
  ruling_name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  ruling_state_ordinal INTEGER NOT NULL REFERENCES ruling_states(ruling_state_ordinal),
                                             -- the indexed-value reference (normalization
                                             -- pass 2, user rulings 2026-12-19: the ruling
                                             -- carries the register's ORDINAL; the API
                                             -- boundary keeps the value vocabulary)
  ruling_body    TEXT,
  created INTEGER NOT NULL,
  updated INTEGER NOT NULL
);

-- The view convention (user rulings 2026-12-19): `v<Table>` -- the denormalized
-- CHECK/REVIEW surface; NO stripping aliases (the view exposes the register's
-- disambiguated column name `ruling_state` as-is -- pass 2).
CREATE VIEW IF NOT EXISTS vRulings AS
SELECT g.uuid AS ruling_id, r.ruling_name, k.ruling_state, r.ruling_body, r.created, r.updated
FROM rulings r JOIN ruling_states k
  ON k.ruling_state_ordinal = r.ruling_state_ordinal
JOIN uuids g ON g.uuid_ordinal = r.ruling_uuid_ordinal;
```

**Normalization note (Phase 3, step 1 — user ruling 2026-12-18: "We're about to move
into the normalizing portion").** All three value registers — `reblade_kinds` (above) and
`open_item_states` / `ruling_states` (here) — gain a dense value-ordinal
`<thing>_ordinal INTEGER PRIMARY KEY`, "like `history`" (the rowid alias; new values
auto-assign max+1 — the acquire upsert path is unchanged); the seeds carry EXPLICIT dense
ordinals in seed order.

**Step 2 (same day, user rulings 2026-12-18 — the indexed-value
reference, the reblade family first):** "change: reblades.kind = reblade_kind_ordinal /
reblade_kinds.kind = reblade_kinds.reblade_kind / Then, go through everywhere relevant to
update the SQL statements to reflect normalized references." The KIND leg is now
indexed: `reblades.reblade_kind_ordinal` FKs `reblade_kinds(reblade_kind_ordinal)`
(the register's value column renamed `kind` → `reblade_kind`; the PK is
`(src_uuid, dst_uuid, reblade_kind_ordinal)`), and the SIDECAR carries its OWN kinds
register — `historical_reblade_kinds` (ordinal PK + value, seeded at equip/bootstrap with
the same 8 seeds / ordinals; §3.17) — `historical_reblades.reblade_kind_ordinal`
references it. The governing principle (user, verbatim): "We want lookup tables to be
self-contained within each db per whatever is actually getting looked up" — the pattern
extrapolates to any future lookup table (a live register + a seeded historical twin,
seeded directly alongside its live counterpart; same seeds, same ordinals).

**The write direction** resolves value → ordinal through a per-VAMBRACE-cached helper
(`_kind_ordinal(conn, value)` in verbs.py; the cache is `{main-db path: {value: ordinal}}`
— the register grows only at acquire, frozen per vambrace thereafter, so a lazily-built
entry is valid for the process lifetime; a future register-write path MUST invalidate it;
a miss raises fail-closed). `mint_name_refs` (autolink) gained the `kind_ordinal`
parameter — callers pass the resolved ordinal (autolink cannot import verbs' helper,
circular).

**The read direction** needs no cache: render sites (get / list / search /
reblades_of / follow / the mythos codec / the autoexport reblade layer) JOIN the register
and alias the value back — the API / response vocabulary stays `kind` on values.
The protected-kind guard stays VALUE-level: the `ruled-at` refusal is 2 Python checks at
the public reblade handlers (caller-boundary enforcement — SQLite has no caller
identity); the ruling machinery's own edge ops are trusted by construction.
`RULED_AT` (the value constant) stays as vocabulary.

The entity STATE legs indexed incrementally: `open_items` landed in PASS 1 and
`rulings` in PASS 2 (both user rulings 2026-12-19 -- `open_item_state_ordinal` /
`ruling_state_ordinal`, the pass paragraphs below); THE SEQUENCE IS COMPLETE (all
three legs: reblades pass 0, open_item pass 1, ruling pass 2). The recorded future
step (the visit-2 PK0 indexed-value form for content) remains unbuilt.
No migration machinery for the step-2 change — re-emit policy (no installed base).

**Pass 0 (user rulings 2026-12-19): the `v<Table>` VIEW layer.** The user settled the
convention through two iterations: "As a general convention, I prefer
vOpen_items/vHistorical_open_items/etc. It helps disambiguate in my db viewer." (a `v`
prefix; NO `_view` suffix). A view denormalizes an ordinal reference back to its register's
TEXT value: "expect the actual plain text values, but do it through a stored view that
denormalizes the text. We almost never want to check against ordinals because that doesn't
tell us if we're storing correctly." So the CHECK/REVIEW surfaces read the VIEWS; production
rendering (responses / mythos / autoexport) KEEPS the register-JOIN shape.

**NO stripping aliases** (user correction
2026-12-19, verbatim: "Don't strip away the type label in the view. That
completely defeats the renames we did" — the original `AS kind`
aliases are GONE: a view exposes the register's DISAMBIGUATED column name
as-is, `reblade_kind` never `kind`. The rule generalizes to the future
passes' state views — they expose `open_item_state` / `ruling_state`,
never bare `state`).

Built: `vReblades`
(main: `reblades` joined to `reblade_kinds`, the kind column exposed
under its disambiguated name `reblade_kind`) + `vHistorical_reblades`
(sidecar: `historical_reblades` joined to `historical_reblade_kinds`) — the reblade
tables were already ordinal-normalized (step 2 above); this pass adds the view layer (the
DDLs sit with their tables, §2 + §3.17) and rewires the check surfaces (the battery's
rbrows check, the stress snapshot, the test helpers' value reads) to read them.

SEQUENCE
(user: "two passes. Don't mix'n'match when normalizing as that will make it harder to
identify bugs as they arise."; the sequence opened with "Add a third pass, executed first,
that extends this same plan to the reblade tables" — pass 0 is that pass): pass 0 (the
reblade views) → pass 1 (`open_item_states`: `vOpen_items` + `vHistorical_open_items` +
the state normalization) → pass 2 (`ruling_states`: `vRulings` + `vHistorical_rulings` +
the state normalization) — each checkpointed. The resolver discipline (user ruling):
the step-2 per-VAMBRACE-cached resolver is REGISTER-SPECIFIC — "must not be used
generically for all ordinals. We'll have more ordinals later as we normalize
content" — no generic ordinal funnel.

**Pass 1 (user rulings 2026-12-19): the open_item state leg -- the second pass of
the sequence.** The STATE leg indexed after the reblade kind leg: `open_items.state`
(the value FK) -> `open_item_state_ordinal INTEGER NOT NULL` (FK ->
`open_item_states(open_item_state_ordinal)`); the register's value column KEEPS
`open_item_state` (the naming pass already disambiguated it -- no rename). The
self-contained-lookup pattern extends: the sidecar gains its OWN register
`historical_open_item_states` (ordinal PK + value, seeded directly at bootstrap with
the same 3 seeds / ordinals -- 1 open / 2 shelved / 3 resolved; §3.17), and the
family snapshot `historical_open_items`' state slot becomes
`open_item_state_ordinal` (FK -> the sidecar register -- the family carries the
ordinal, mirroring the live table).

Resolver: `_open_item_state_ordinal(conn, value)`
-- REGISTER-SPECIFIC, per-vambrace cache (the resolver discipline: no generic
ordinal funnel).

Read direction: production rendering JOINs the register and renders
the VALUE under the API's `state` key (the get override + the list select
JOIN-alias; `_oi_render` resolves the ordinal slot via a direct register read) --
the API boundary is UNCHANGED (the response key `state`, the tool param `state=` on
VALUES, the mint default `open`, the not-clearable guard -- all VALUE-level).

The CHECK surfaces read the new views `vOpen_items` (main) +
`vHistorical_open_items` (sidecar), exposing `open_item_state` AS-IS -- the
NO-stripping rule travels (the pass-0 correction). Pass 2 (`ruling_states`) has LANDED — the paragraph below.

**Pass 2 (user rulings 2026-12-19): the ruling state leg — the LAST pass of the
sequence (COMPLETE).** The ruling STATE leg indexed after the open_item leg:
`rulings.state` (the value FK) -> `ruling_state_ordinal INTEGER NOT NULL` (FK ->
`ruling_states(ruling_state_ordinal)`); the register's value column KEEPS
`ruling_state` (the naming pass already disambiguated it — no rename). The
self-contained-lookup pattern extends: the sidecar gains its OWN register
`historical_ruling_states` (ordinal PK + value, seeded directly at bootstrap with
the same 9 seeds, ordinal-free and sorted (active / corrected / deferred / final / obsolete / proposed / rejected / retracted / superseded);
§3.17), and the family snapshot `historical_rulings`' state slot becomes
`ruling_state_ordinal` (FK -> the sidecar register — the family carries the
ordinal, mirroring the live table).

Resolver: `_ruling_state_ordinal(conn, value)`
-- REGISTER-SPECIFIC, per-vambrace cache (the resolver discipline: no generic
ordinal funnel).

Read direction: production rendering JOINs the register and renders
the VALUE under the API's `state` key (the get override + the list select
JOIN-alias; `_ruling_response` + the put/delete response comprehensions resolve
the ordinal slot via a direct register read) — the API boundary is UNCHANGED (the
response key `state`, the tool param `state=` on VALUES, the mint default
`active`, the plain-value/no-state-machine guards — all VALUE-level).

The CHECK surfaces read the new views `vRulings` (main) + `vHistorical_rulings`
(sidecar), exposing `ruling_state` AS-IS — the NO-stripping rule travels (the
pass-0 correction). `deflected_writes` remains off-limits until its own pass.

Convention home: §3.17 "Response keys vs storage columns."

**Content normalization — the two-walk plan + walk 1 pass 1 (user rulings 2026-12-19): the reblade pass.** CONTENT NORMALIZATION runs as two walks, each type-driven, walking every family per family. Walk 1 = the FREEFORM type (sidecar-only; live content stays raw — user: "Qatena isn't about filling in structured forms; rather, the goal is freeform note taking"); walk 2 = the UUID type (both dbs). Freeform walk FIRST; uuid leg LAST ("Don't mix. We'll want to do the uuid leg last as that touches more integral stuff"). Walk 1 family order: reblade → blade → intention → chain → open_item → ruling. The VAMBRACE family is EXCLUDED — deliberate exception (user: "There's scant few rows that get recorded and it just complicates things"). History rows' value slots (`field` / `old_val` / `new_val`) are IGNORED: "ignore them. They carry nothing useful and will be dropped soon."

The freeform leg: a SINGLE `historical_freeform` register ("the history db is append-only and mostly lax on constraints, it's sufficient to use a single historical_freeform register for everything"), values = "essentially ANYTHING the user passes" (names + bodies + notes + saga); PK0 semantics (the visit-2 record): cleared = 0, absent = NULL; it is a RAW table ("what pattern??? it's a raw table" — no standalone register pass; born with walk 1's first family).

**WALK 1 PASS 1 (the reblade pass) BUILT** (§3.17 DDLs): (1) `historical_freeform (freeform_ordinal INTEGER PRIMARY KEY, freeform_text TEXT NOT NULL UNIQUE)` — no FK;

(2) `historical_uuids (uuid_ordinal INTEGER PRIMARY KEY, uuid TEXT NOT NULL UNIQUE)` — no FK, born NOW for the move-note datum; walk 2 extends it (the live `uuids` register — user: "No need to make it complicated. the uuid table can be `uuids`, with `uuid_ordinal` and `uuid` columns" — per-db like the lookup tables; lockstep birth registration arrives in walk 2; on-demand INSERT OR IGNORE registration keeps assignments consistent meanwhile);

(3) `historical_reblades.note TEXT` → `note_ordinal INTEGER` — NO FK (user: "There's zero reason to use FKs in the history car so zero reason to constraint a verb-aware ordinal"), POLYMORPHIC: reblade rows → the freeform register; moved ruled-at rows (`ruling / move` + the split's move dispositions) → the uuid registry (user: "The note_ordinal will point at historical_uuids for moved ruled-at reblades"); PK0: cleared = 0, absent = NULL; remove / clone / detach / rescue rows stay NULL;

(4) `vHistorical_reblades` extended with op-aware CASE resolution;

(5) verbs.py gained the verb-aware resolvers `_freeform_ordinal` / `_uuid_ordinal` (registration INSERT OR IGNORE + lookup; per-vambrace caches; the `_hist_attached` guard → None on bare conns). VERB-AWARE ORDINAL: the ordinal is assigned by the VERB at write time (vs seeded register values) — replay is verb-aware. Gate protocol: the full suite + stress seeds 999 / 862065475 + battery 88/88 + ref suite 81 (in flight at this entry's write time).

**WALK 1 PASS 2 (the blade pass) BUILT** (§3.17 DDLs): the blade family's freeform content surface is EXACTLY ONE thing — the body text (chain_id / blade_id are entity references — walk 2's uuid leg; `reordered` is a 0/1 flag, not freeform; live content stays raw — walk 1 is sidecar-only; NO new registers — the body rides the EXISTING `historical_freeform`). (1) `historical_blades.blade_body TEXT NOT NULL` → `blade_body_ordinal INTEGER NOT NULL` — NO FK (the history-car rule), the verb-aware ordinal via `_freeform_ordinal` (the reblade pass's `note_ordinal` precedent); the PK0 convention is documented but blade text has no clear path, so the register always holds a real value. Capture sites: insert (the new text), edit (the post-image), move (both branches — the post-move body), delete (the dying text, preserved losslessly per the visit-5 ruling — the ruling's substance stands, its storage changed).

(2) NEW view `vHistorical_blades` (sidecar) denormalizes the ordinal → `fr.freeform_text AS blade_body` — the rendering column keeps the pre-normalization name (the `vHistorical_reblades` precedent; NO stripping aliases).

(3) The family-dispatch INSERT column list re-pointed `blade_body` → `blade_body_ordinal`. The API boundary is UNCHANGED — `blade_insert` / `blade_edit`'s `text` param stays a string VALUE. Gate protocol: the full suite + stress seeds 999 / 862065475 + battery 88/88 + ref suite 81 (in flight at this entry's write time).

**WALK 1 PASS 3 (the intention pass) BUILT** (§3.17 DDLs): the intention family's freeform content surface is EXACTLY ONE thing — the name (`intention_id` is an entity reference — walk 2's uuid leg; `no_autolink` is a 0/1 flag, not freeform; live content stays raw — walk 1 is sidecar-only; NO new registers — the name rides the EXISTING `historical_freeform`). (1) `historical_intentions.intention_name TEXT NOT NULL` -> `intention_name_ordinal INTEGER NOT NULL` — NO FK (the history-car rule), the verb-aware ordinal via `_freeform_ordinal` (the blade pass's `blade_body_ordinal` precedent). Seven capture sites: the verb's fresh + O1 rows, the chain_put / chain_split ride-along fresh + O1, the rename post-image, the move fresh-destination ride-along, and the pen birth (the constant ORPHAN_PEN registers like any other value).

(2) NEW view `vHistorical_intentions` (sidecar) denormalizes the ordinal -> `fr.freeform_text AS intention_name` — the rendering column keeps the pre-normalization name (the `vHistorical_blades` precedent; NO stripping aliases); `no_autolink` renders as-is.

(3) The family-dispatch INSERT column list re-pointed `intention_name` -> `intention_name_ordinal`. The API boundary is UNCHANGED — the intention verb's `name` param stays a string VALUE. Gate protocol: the full suite + stress seeds 999 / 862065475 + battery 88/88 + ref suite 81 (in flight at this entry's write time).

**WALK 1 PASS 4 (the chain pass) BUILT** (§3.17 DDLs): the chain family's freeform content surface is EXACTLY ONE thing — the chain name (`chain_id` is an entity reference — walk 2's uuid leg; live content stays raw — walk 1 is sidecar-only; NO new registers — the name rides the EXISTING `historical_freeform`). (1) `historical_chains.chain_name TEXT NOT NULL` → `chain_name_ordinal INTEGER NOT NULL` — NO FK (the history-car rule), the verb-aware ordinal via `_freeform_ordinal` (the intention pass's `intention_name_ordinal` precedent). THREE capture sites: the chain_put fresh birth, the chain_put rename post-image, the chain_split driver (the new chain's name — the visit-4 family-carrier ruling); `chain / delete` mints ZERO family rows (the visit-2 precedent), and the pen is not here (migrated to the intention family by the carrier work).

(2) NEW view `vHistorical_chains` (sidecar) denormalizes the ordinal → `fr.freeform_text AS chain_name` — the rendering column keeps the pre-normalization name (the `vHistorical_intentions` precedent; NO stripping aliases).

(3) The family-dispatch INSERT column list re-pointed `chain_name` → `chain_name_ordinal`. `historical_chain_merges.into_uuid` stays TEXT (a uuid reference — walk 2's leg, not freeform). The API boundary is UNCHANGED — the chain verb's `name` param stays a string VALUE. Gate protocol: the full suite + stress seeds 999 / 862065475 + battery 88/88 + ref suite 81 (in flight at this entry's write time).

**WALK 1 PASS 5 (the open_item pass) BUILT** (§3.17 DDLs): the open_item family's freeform content surface is the NINE content columns EXCEPT state — `open_item_name`, `open_item_body`, and the seven `freeform_*` tracking fields (`open_item_state_ordinal` rides the SEEDED register — pass 1, a register value, not freeform; live table UNCHANGED — walk 1 is sidecar-only; NO new registers — the nine ride the EXISTING `historical_freeform`). (1) `historical_open_items`: the nine columns → `*_ordinal INTEGER` — NO FKs (the history-car rule; verb-aware freeform references). The snapshot semantics the user settled: **"Every historical_open_item row is a complete snapshot of the live row, just now normalized"** — read-back of the post-put row, NULL stays NULL, NO clear-tracking (the reblade pass's clear→0 PK0 does NOT apply to this family — the read-back machinery can't distinguish clears, and the user's framing settled it); `open_item / delete` mints ZERO family rows (the visit-2 precedent — unchanged).

(2) `vHistorical_open_items` REBUILT: nine LEFT JOINs to `historical_freeform` rendering each column under its pre-normalization name + the state register JOIN — zero reconstruction logic (plain pass-through retains the stored class).

(3) The open_item columns are NOT type-bound (user: "We don't enforce it and SQLite doesn't either") — a quantity like 5 rides as an integer, "soon" as text. The API boundary is UNCHANGED — the `open_item` tool params (`name` / `text` / `state` / the seven freeform fields) stay values. Gate protocol: the full suite + stress seeds 999 / 862065475 + battery 88/88 + ref suite 81 (in flight at this entry's write time).

**THE STRICT+ANY REGISTER (the approved solution report, user-ratified 2026-12-19, after an external consult; supersedes the original TEXT declaration — an AGENT choice made in the reblade pass before the type question existed; recorded for provenance).** `historical_freeform (freeform_ordinal INTEGER PRIMARY KEY, freeform_value ANY NOT NULL) STRICT` + `CREATE UNIQUE INDEX ux_historical_freeform_value ON historical_freeform (typeof(freeform_value), freeform_value)`. ANY = no affinity: values store AS-IS with their SQLite storage class (integer / real / text / blob; NULL prohibited by NOT NULL).

The expression index makes uniqueness STORAGE-CLASS-SENSITIVE: INTEGER 5 / REAL 5.0 / TEXT '5' are distinct registrations (deliberate); within a class, normal equality.

The column RENAMED `freeform_text` → `freeform_value` (user: "good name change, do that" — freeform_text was never accurate for any-class content).

Resolver `_freeform_ordinal`: `ON CONFLICT(typeof(freeform_value), freeform_value) DO NOTHING` registration + typeof()-gated lookup; TYPE-AWARE cache key (storage-class, value) — a plain dict collides 5 with 5.0; the value bound in its ORIGINAL Python type.

Views: zero reconstruction logic (no CAST/GLOB) — plain pass-through retains the stored class. Requires SQLite >= 3.37.0 (STRICT; machine: 3.45.3). Migration: moot under the no-installed-base re-emit policy. Design verified in isolation first — `scratch/_test_strict_any_register.py` (all tests passed before the build).

**WALK 1 PASS 6 (the ruling pass) BUILT — WALK 1 COMPLETE** (§3.17 DDLs): the ruling family's freeform content surface is EXACTLY TWO things — the name and the body (`ruling_id` is an entity reference — walk 2's uuid leg; `ruling_state_ordinal` rides the seeded register — pass 2, a register value, not freeform; live content stays raw — walk 1 is sidecar-only; NO new registers — the two ride the EXISTING `historical_freeform`). (1) `historical_rulings`: `ruling_name TEXT NOT NULL` → `ruling_name_ordinal INTEGER NOT NULL`, `ruling_body TEXT` → `ruling_body_ordinal INTEGER` — NO FKs (the history-car rule; verb-aware freeform references via `_freeform_ordinal`). Capture sites: the put's fresh mint + the O1 update (the two content-row sites; the host-side ride-along helpers share them); the edge ops (move / detach) ride `historical_reblades` (F5 UNIFIED — no content payload), `ruling / delete` mints ZERO family rows (visit-2 precedent), and the pen birth rides the intention family (carrier migration).

(2) `vHistorical_rulings` REBUILT: two LEFT JOINs to `historical_freeform` rendering ruling_name / ruling_body back (the open_item-pass precedent; pass-through, no reconstruction) + the state register JOIN.

(3) The family-dispatch INSERT column list re-pointed.

SURFACED during the smoke (pre-existing live semantics, NOT changed by this pass): the ruling put's presence-mask reads body via `args.get` — `body=None` is ABSENT (no clear path for ruling body, unlike open_item's explicit-null path).

The API boundary is UNCHANGED — the ruling tool's params (`name` / `state` / `body` / `parents`) stay values. Gate protocol: the full suite + stress seeds 999 / 862065475 + battery 88/88 + ref suite 81 (in flight at this entry's write time).

**WALK 1 IS COMPLETE** — reblade → blade → intention → chain → open_item → ruling, all six families walked; walk 2 = the UUID leg, both dbs, pending.

**WALK 2 — the write_id lineage pass BUILT (user rulings 2026-12-19; the write_id line lands FIRST across the entire code base — the scope revision, provenance recorded: the design-exchange line "write_id stays TEXT" was an AGENT scope proposal, never a user-confirmed ruling; the user corrected the record).** Safe-revert points recorded BEFORE the pass opened: main repo `history-rearch` @ ad508cb / scratch repo `master` @ 8f44288.

Five ops, each checkpointed + gated (suite 618 OK; stress 999 / 862065475 PASS; battery 88/88 ZERO drift; ref 81 passed):

**OP 1 (`99b4e19`)** — `write_ordinal` → `write_rank_ordinal` (history + history_refs, both dbs; pure rename; the response key stays `write_index` via alias; the user's naming rationale: "Rank is used over pos because this value does matter for addressing."; `deflected_write_ordinal` untouched — the substring collision guarded).

**OP 2 (`2b6b46d`)** — registry activation + lockstep registration: the resolvers `_main_uuid_ordinal` (main db `uuids`) + `_history_uuid_ordinal` (sidecar `historical_uuids`; RENAMED from `_uuid_ordinal` — user ruling: the pair mirrors the db aliases main/hist) + `_register_write_id` fires at ALL FOUR write_id mint sites (`_run_write`, equip birth, saga action, acquire birth), same spanning tx, bare-conn guarded; columns untouched.

**OP 3 (`9d7a36d`)** — the timeline ordinalized: `history.write_id` + `history_refs.write_id` → `write_uuid_ordinal INTEGER NOT NULL` WITH FKs onto their registries (the self-contained-lookup pattern); indexes renamed (`idx_history_write_uuid_ordinal` / `idx_history_refs_write_uuid_ordinal`; `idx_history_refs_subject_uuid` retargeted); `_mint_events` + the equip/saga/acquire birth INSERTs store the ordinals; the timeline readers render the uuid string back under the UNCHANGED API keys (the history verb's rows via registry JOIN; `_write_meta`/`_write_rows` keyed by the internal ordinal; `_trace` groups by the ordinal carrying the uuid for the response; the `list` log-space cands JOIN; the search timeline probe JOINs rendering `u.uuid AS id`).

**OP 4 (`2566e16`)** — the family double anchors ordinalized: ALL 11 sidecar tables with a write_id column (`write_id TEXT(36)` → `write_uuid_ordinal INTEGER`, NO FK — the history-car rule): the nine family tables + both order twins (`historical_vambrace_ops` has NO write_id column); the flush dispatch's 13 INSERTs store the ordinal; the six `vHistorical_*` views render `w.uuid AS write_id` via `JOIN historical_uuids w` (reblades' view carries TWO uuid joins — `u` for the move-note, `w` for the write anchor); the anchor JOINs compare INTEGER-to-INTEGER (value equality).

**OP 5** — the obvious-fixes sweep: NO stale column references found; `deflected_writes.group_id` STAYS TEXT (the noted outlier — "re-align once there is something to align to", minutiae ignored during this normalization per the user); J7 responses keep the in-hand string. NO code changes in OP 5.

**WALK-2 POSITION: the write_id lineage is DONE; the entity families + the history-layer `subject_uuid` pass followed — see the BATCH PARAGRAPH below.**

**WALK 2 BATCH COMPLETE — the entity passes + the subject_uuid + the op-token passes BUILT (user rulings 2026-12-19; commits `10b6329` / `466e5d2` / `9e55dce` / `78ebe31` / `8cf6480` / `dc2c4b1` / `409dd24` / `974892b`). THE NORMALIZATION BATCH IS COMPLETE. In brief (per-pass detail lives in AGENTS.md):**
- **Entity passes A-F** (open_item → intention → chain → blade → ruling → reblade): every entity PK + entity-reference uuid column became `<thing>_uuid_ordinal` (FK onto `uuids` live / `historical_uuids` sidecar; lockstep registration at mints) — entity PKs in BOTH dbs; the sidecar family-car columns carry NO FK (the history-car rule); `chain_intention_map`'s intention side FKs `uuids` (the CASCADE intent covered by the delete GATE); `ruling_order`'s parent side is polymorphic (NO FK — the uuids registry is the shared namespace) and its ruling side bare-FKs `rulings` (NO ACTION: the verbs sweep slots before a ruling dies) [ANNOTATED: superseded 2026-12-20 — the FK is now ON DELETE CASCADE, item 16; §2]; `reblades` endpoints both ordinalize (the LAST entity pass).
- **Pass G** (the history-layer subject): `history.subject_uuid` + `history_refs.subject_uuid` → `subject_uuid_ordinal` WITH FKs (the timeline tables carry FKs — the op-3 shape); the vambrace's own key registers on-demand through the resolvers; `genesis` + `historical_vambrace_ops.source_uuid` UNTOUCHED (the vambrace-family exception).
- **Pass H** (the op tokens): the sidecar register `historical_ops (op_id, op_class, op_action, UNIQUE (op_class, op_action))` seeded at every bootstrap with 25 explicit dense pairs (the closed vocabulary); `history.op` → `op_id INTEGER NOT NULL REFERENCES historical_ops(op_id)` (SEEDED, not verb-aware); the fail-closed resolver `_op_id`; the rendered vocabulary stays the `class / action` token string (all five read renders JOIN back). [ANNOTATED: superseded by op-qualifier phase 1 (2026-12-24) — the register is now (op_id, op_class, op_action, op_qualifier, UNIQUE (op_class, op_action, op_qualifier)) with 28 seeds (25 base pairs + 3 qualified `ruling / put` variants); the resolver accepts two-or-three-component tokens; the rendered vocabulary appends ` / qualifier` when non-empty — live form: §3.17's sidecar DDL.]
- **THE PATTERN** (the x_id ruling — "retain rendering as x_id where it already exists. That's the actual key that's being interacted with from the outside"): storage columns disambiguated (`<thing>_uuid_ordinal`); VIEWS + render boundaries keep the EXISTING external keys rendering uuid STRINGS via registry JOINs; uuid-addressed WHEREs are side-effect-free uuid-gated subselects; renderers skip the ordinal key; handler variables hold uuid strings (ordinals resolve at storage boundaries). The resolvers: `_main_uuid_ordinal` / `_history_uuid_ordinal` (the db-alias naming), register-on-demand. The API surface is UNCHANGED throughout [ANNOTATED: the API-returns-actual-type pass RAN 2026-12-20 — §3.17's closing API-pass clause; the record as of the pass].
- Gates at every pass: suite + stress seeds 999 / 862065475 + battery 88/88 zero drift + ref suite 81.

*The `terms` space is dropped (5 item 4, RESOLVED): entryless chains + stratum intentions replace it — see §5 item 4.*

**Freeform tracking.** `open_items` carries seven NULL-defaulted
freeform tracking columns, exposed by the verb surface as seven OPTIONAL fields with the
`freeform_` prefix dropped. The item body (`text`) is likewise OPTIONAL — an open item may be
a pure tracking row (name + state + freeform fields, no body).

| field | type | kind |
|---|---|---|
| `current` / `pending` / `total` | INTEGER | quantity |
| `next` / `last` | TEXT | key position |
| `due` / `priority` | TEXT | label |

The write surface’s full contract — addressing, the `created` marker, the hard guard, batch exclusion — is settled in §3.19.

### Autoexport

```sql
CREATE TABLE autoexport_registers (
  root_uuid_ordinal INTEGER NOT NULL REFERENCES uuids(uuid_ordinal),
                                              -- the register root is a LIVE entity
                                              -- (intention / chain / blade, all ordinalized):
                                              -- walk-2 scope miss fixed, user-approved
                                              -- 2026-12-19
  emit_path        TEXT     NOT NULL,
  emit_format      TEXT     NOT NULL,
  reblade_fidelity TEXT     NOT NULL DEFAULT 'out',  -- none | in | out | both
  last_sig         TEXT,                -- NULL until first successful export
  last_emitted     INTEGER,             -- Unix ns of last successful export
  created          INTEGER NOT NULL,
  PRIMARY KEY (root_uuid_ordinal, emit_path)
);
```

**Indexing notes.** The UNIQUE alias columns give implicit indexes. Beyond PKs, six
explicit indexes exist in the main db (`idx_csm_intention`, `idx_blades_chain`,
`idx_reblades_dst`, `idx_history_refs_subject_uuid`, `idx_history_refs_write_uuid_ordinal`,
`idx_deflected_writes_state`; the sidecar's `idx_history_subject_uuid` /
`idx_history_write_uuid_ordinal` live in §3.17); all tables are personal-project scale — no
speculative indexes. `search` is LIKE-probe based in v1 (FTS5 is a later optimization, §5).

**The view layer.** Every table whose columns were normalized or disambiguated also
carries its `v<Table>` denormalized CHECK/REVIEW surface (the convention: §3.17's
"Response keys vs storage columns" — registry ordinals render back as uuid strings and
value ordinals as their register values, under the existing keys, NO stripping
aliases). The full live inventory — main db: `vChains` / `vBlades` / `vIntentions` /
`vBlade_order` / `vRuling_order` / `vChain_intention_map` / `vReblades` / `vOpen_items` /
`vRulings` / `vHistory_refs` / `vAutoexport_registers`; sidecar: `vHistory` /
`vHistorical_chains` / `vHistorical_blades` / `vHistorical_intentions` /
`vHistorical_open_items` / `vHistorical_rulings` / `vHistorical_reblades` /
`vHistorical_ruling_admin` /
`vHistorical_chain_intention_map` / `vHistorical_intention_moves` /
`vHistorical_chain_merges` / `vHistorical_split_travel` / `vHistorical_blade_inserts` /
`vHistorical_blade_moves`. The plain entity / structural passthroughs are `SELECT *`
mirrors upgraded to render the uuid registries; the denormalizing DDL blocks appear
where each family is discussed.

### Deflected writes (failed content-write cache)

```sql
CREATE TABLE IF NOT EXISTS deflected_writes (
  deflected_write_ordinal  INTEGER PRIMARY KEY AUTOINCREMENT,  -- dense ordinal (digit-based, per the 2026-12-18 naming convention: <thing>_ordinal); NOT a UUID; never a reblade endpoint
  created     INTEGER NOT NULL,                   -- Unix ns
  group_id    TEXT(36),                           -- UUIDv7; shared by the ops of one failed batch; NULL for a single call
  op          TEXT    NOT NULL,                   -- verb name; for batch rows: the op's name
  args        TEXT    NOT NULL,                   -- canonical JSON (sort_keys, compact; lists keep order)
  error       TEXT,                               -- 'code: message'; NULL on batch siblings
  state       TEXT    NOT NULL CHECK (state IN ('pending', 'cleared')),
  cleared_at  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_deflected_writes_state ON deflected_writes (state);
```

Added to `schema.STATEMENTS`, so `schema.bootstrap` (idempotent, runs on every routed
open) applies it to whatever db files are present — no separate migration code. Behavior: §3.20.

## 3. Verb surface (22 MCP tools)

**Shared field definitions** (used throughout the schemas below):

- **uuid** — `string`, canonical hyphenated UUIDv7, version nibble validated (§1.1);
  pattern `^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$` — the SAME
  reference as the `vambrace` routing key below, on both surfaces (the standalone schemas and
  the batch `args_<verb>` blocks, §3.9)
- **iso** — `string`, ISO-8601 UTC with milliseconds (`2026-11-27T06:31:00.123Z`)
- **kind enum** — `["name-ref", "supersedes", "part-of", "source", "see", "conflict",
  "depends-on", "ruled-at"]`. The `ruled-at` kind (ruling parentage, direction
  parent → ruling) is read-surface only: `reblade_put` / `reblade_delete` with it
  are rejected `protected_kind` and deflected (§3.22); it is dropped from
  `reblade_put`'s schema enum and kept in the read enums (§3.15 / §3.16).
- **entity spaces** — `chain | intention | blade | open_item | ruling | log`
- **vambrace** — `string`, the routing key: the UUIDv7 returned by `vambrace`
  (`action: "equip"`, §3.18); pattern
  `^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$`. Required on every verb
  except `vambrace` itself (§1.9).

**Addressing.** Where a tool takes an entity address, the type-specific uuid key —
`chain_id` / `blade_id` / `intention_id` / `open_item_id` / `ruling_id` (the API pass,
built 2026-12-20: a bare `id` is type-ambiguous) — takes precedence over `name`;
at least one must be supplied. If both are supplied, the name must equal the resolved
entity's current name — except `chain_put` and `open_item` (`action` `put`), where the
uuid + a different name **is the rename** (per §3.1, §3.19).
A name-only call whose case-variant already exists resolves to that chain (NOCASE alias):
an idempotent upsert, not an error.

**Response shapes.**

```jsonc
// write verbs:
{
  "write_id": "0193…",                    // the request's write_id — a UUIDv7 minted per request (§1.5); a zero-event write still carries its minted (unrecorded) id
  "...": "changed entity echo — composite for chains (header + ordered blades + intention names), bare record otherwise",
  "minted":     [ {"src": "…", "dst": "…", "kind": "name-ref"} ],   // auto-linking ops only
  "candidates": [ {"name": "…", "space": "chain", "token": "…"} ]   // auto-linking ops only
}

// reads: the record(s), plainly — or a {count, total} / emit receipt (read-surface keys, the section after §3.17)

// failure (MCP isError = true):
{ "error": { "code": "duplicate_name", "message": "chain name 'The Forge' is taken (id 0192…)" } }
```

**Error codes:** `not_found` · `duplicate_name` · `not_empty` · `protected_kind` · `unresolvable_endpoint` · `invalid_index` ·
`validation_failed` · `missing_vambrace` · `malformed_vambrace` · `unknown_vambrace` ·
`unsupported_action` · `not_implemented` · `db_error` (always fail-closed: rolled back, nothing written).

---

### 3.1 `chain_put`

Upsert a chain by UUID or name; fresh UUIDv7 if absent. Presence-mask: only supplied fields
change. Renames and refiling are just this. An optional `rulings` array rides the put:
entries upserted by name, each fresh entry minting its `ruling / put` ride-along row
following the primary row (§3.17, §3.22) — the host→ruling edge + the host's
`ruling_order` slot are disk-only.

```json
{
  "name": "chain_put",
  "description": "Create or update a chain (note). Address by chain_id or name; if neither matches, a fresh UUIDv7 is minted and the name is required. Presence-mask: only supplied fields change. Intentions, if present, merge membership add-only: each supplied entry is upserted by name (absent intentions are created - no_autolink defaults to 0, or the value given; an existing intention's no_autolink updates only if supplied); memberships not in the list are preserved. Omit to leave membership unchanged. Rulings, if present, ride the write: each entry is upserted by name and gains the chain as a live parent (a fresh ruling mints its `ruling / put` ride-along row). Returns the chain composite, the upserted rulings (when supplied), and the minted write id.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "chain_id": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Chain uuid. Takes precedence over name." },
      "name": { "type": "string", "minLength": 1, "description": "Chain name (alias). Unique within the chain space, case-insensitive." },
      "intentions": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "name": { "type": "string", "minLength": 1 },
            "no_autolink": {"type": "integer", "enum": [0, 1], "description": "Presence-masked; default 0 on mint. 1 = excluded from the autolink alias registry entirely."}
          },
          "required": ["name"]
        },
        "description": "If present, merges membership add-only: each supplied entry is upserted by name (absent intentions are created - no_autolink defaults to 0, or the value given; an existing intention's no_autolink updates only if supplied); memberships not in the list are preserved. Omit to leave membership unchanged."
      },
      "rulings": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "name": { "type": "string", "minLength": 1, "description": "Ruling name (creation key; upsert key for existing rulings)." },
            "state": { "type": "string", "enum": ["active", "corrected", "deferred", "final", "obsolete", "proposed", "rejected", "retracted", "superseded"], "description": "Ruling state; default active on a fresh mint; validated against the ruling_states register." },
            "body": { "type": "string", "description": "Ruling body." }
          },
          "required": ["name"]
        },
        "description": "Rulings created/updated by NAME, riding this write: each named entry makes the host a live parent of that ruling (a disk-only `ruled-at` edge + ruling_order slot when absent); a fresh entry additionally mints one `ruling / put` ride-along row following the host's primary row (array order); an existing entry's state/body change -- or a FRESH host edge (a parent-gain; the uniform-shape fix, user ruling 2026-12-27) -- claims one history row; absent = no ruling change. The response carries the upserted rulings (uuid + name)."
      }
    },
    "minProperties": 1,
    "required": ["vambrace"]
  }
}
```

### 3.2 `chain_delete`

The response's `killed_rulings` (uuid + name) reports the child rulings left with zero
live parents by the death — one of exactly the three cascade sites (the three delete
verbs; the death is inherent and unclaimed, §3.17 / §3.22).

```json
{
  "name": "chain_delete",
  "description": "Delete a chain by chain_id or name. Blades and intention memberships are cascade-deleted; outgoing reblades are cascade-deleted and incoming reblades are preserved and reported in the response (they may still be meaningful). Returns the list of incoming reblades and the minted write id.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "chain_id": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$" },
      "name": { "type": "string", "minLength": 1 }
    },
    "minProperties": 1,
    "required": ["vambrace"]
  }
}
```

### 3.3 `chain_split`

The `move_rulings` / `stay_rulings` params dispose of the rulings carrying the source
chain as a live parent: the default is to CLONE (the ruling keeps the source and gains
the new chain — one `ruling / put` row each), `move_rulings` transfers (one
`ruling / move` row each), and `stay_rulings` leaves them under the source (zero rows).
A split never cascade-kills a ruling. Response: the two chain composites + the
`cloned` / `moved` lists (§3.17).

```json
{
  "name": "chain_split",
  "description": "Carve a set of blades out of a source chain into a new chain. Blade UUIDs and their reblades travel intact. Blades are removed from the source and appended to the new chain in the order listed. The new chain starts tied to every intention the source chain is tied to, plus the optional intentions param's additions (entity upsert semantics, as in chain_put). Rulings carrying the source chain as a live parent are by default CLONED (the ruling keeps the source and gains the new chain; one row each); move_rulings transfers them (source -> new; one row each); stay_rulings leaves them under the source (zero rows); a split never cascade-kills a ruling. Returns both chain composites, the cloned/moved lists, and the minted write id.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": {"type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."},
      "source": {"type": "string", "description": "Source chain id or name."},
      "blades": {
        "type": "array",
        "items": {"type": "string"},
        "minItems": 1,
        "description": "Blade UUIDs to move, in the order they should appear in the new chain."
      },
      "name": {"type": "string", "minLength": 1, "description": "Name for the new chain."},
      "intentions": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "name": {"type": "string"},
            "no_autolink": {"type": "integer", "enum": [0, 1], "description": "Presence-masked; default 0 on mint. 1 = excluded from the autolink alias registry entirely."}
          },
          "required": ["name"]
        },
        "description": "Optional initial intention membership for the new chain."
      },
      "move_rulings": {
        "type": "array",
        "items": {"type": "string"},
        "description": "Ruling UUIDs to transfer from the source to the new chain (one row each). Must be disjoint from stay_rulings; each must carry the source chain as a live parent."
      },
      "stay_rulings": {
        "type": "array",
        "items": {"type": "string"},
        "description": "Ruling UUIDs that stay under the source chain only (zero rows). Must be disjoint from move_rulings; each must carry the source chain as a live parent."
      }
    },
    "required": ["vambrace", "source", "blades", "name"]
  }
}
```

### 3.4 `chain_merge`

```json
{
  "name": "chain_merge",
  "description": "Fold one chain into a survivor. The dissolved chain's blades are appended to the survivor in their order; intention memberships are unioned into the survivor; reblades aimed at the dissolved header are retargeted onto the survivor AND the dissolved chain's outgoing reblades are re-sourced onto the survivor (user ruling 2026-12-07); the dissolved header's UUID stops resolving (recoverable via history on that UUID). Blade UUIDs and their reblades are unchanged. Folded blades whose epithets collide in the survivor auto-dedupe to `epithet::blade_id`; the response then carries epithet_deduped (the mangled blade ids). Returns the survivor composite, the retargeted reblades, and the minted write id.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "into": { "type": "string", "description": "Surviving chain id or name." },
      "fold": { "type": "string", "description": "Chain to dissolve (id or name)." }
    },
    "required": ["vambrace", "into", "fold"]
  }
}
```

### 3.5 `blade_insert`

An optional `rulings` array rides the insert as on `chain_put` (§3.1, §3.22). An optional
`epithet` gives the blade its key-like working-reference label (user ruling 2026-12-28;
the §1.3 exception): unique per chain, CASE-SENSITIVE; empty/whitespace == absent (NULL
is the absent sentinel). A per-chain collision auto-dedupes the stored epithet to
`epithet::blade_id` and the response carries `epithet_deduped: true`. RETURN SHAPE: a
blade WITHOUT an epithet returns its body string (the common case); WITH one, the
two-key object `{blade_epithet, blade_body}` — applied at the blade-body slot across
the verb responses, `get` (blade record), `get(chain)` composites, and `list`
include_blades.

```json
{
  "name": "blade_insert",
  "description": "Insert a blade into a chain at a 0-based index (default: end). Runs auto-linking: exact name matches mint name-ref reblades; near-matches are returned as candidates (never linked). Rulings, if present, ride the write: each entry is upserted by name and gains the new blade as a live parent (a fresh ruling mints its `ruling / put` ride-along row). Optional `epithet`: a key-like working-reference label, unique per chain (case-sensitive; empty/whitespace == absent); a per-chain collision auto-dedupes to `epithet::blade_id` and sets the response flag epithet_deduped. A blade with an epithet renders its text slot as {blade_epithet, blade_body}. Returns the new blade UUID, its index, minted reblades, candidates, the upserted rulings (when supplied), and the minted write id.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "chain": { "type": "string", "description": "Target chain id or name." },
      "text": { "type": "string", "minLength": 1 },
      "index": { "type": "integer", "minimum": 0, "description": "0-based position; omitted = append. Must be <= current blade count." },
      "epithet": { "type": "string", "description": "Optional working-reference label for the blade (NOT summonable content -- no alias entry, no name-ref target, no name-based resolution; addressing stays uuid + position). Unique per chain, CASE-SENSITIVE; empty/whitespace-only == absent. On a per-chain collision the stored epithet auto-dedupes to `epithet::blade_id` and the response carries the epithet_deduped flag. A blade WITH an epithet renders its text slot as {blade_epithet, blade_body}; without one, the body string." },
      "rulings": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "name": { "type": "string", "minLength": 1, "description": "Ruling name (creation key; upsert key for existing rulings)." },
            "state": { "type": "string", "enum": ["active", "corrected", "deferred", "final", "obsolete", "proposed", "rejected", "retracted", "superseded"], "description": "Ruling state; default active on a fresh mint; validated against the ruling_states register." },
            "body": { "type": "string", "description": "Ruling body." }
          },
          "required": ["name"]
        },
        "description": "Rulings created/updated by NAME, riding this write: each named entry makes the host a live parent of that ruling (a disk-only `ruled-at` edge + ruling_order slot when absent); a fresh entry additionally mints one `ruling / put` ride-along row following the host's primary row (array order); an existing entry's state/body change -- or a FRESH host edge (a parent-gain; the uniform-shape fix, user ruling 2026-12-27) -- claims one history row; absent = no ruling change. The response carries the upserted rulings (uuid + name)."
      }
    },
    "required": ["vambrace", "chain", "text"]
  }
}
```

### 3.6 `blade_edit`

An optional `epithet` renames the blade's working-reference label: a CONTENT change
(claims the row; blank/whitespace clears it; omitted = unchanged — the presence-mask
convention). The same per-chain case-sensitive dedupe applies — a collision retries
as `epithet::blade_id` and the response carries `epithet_deduped: true`.

```json
{
  "name": "blade_edit",
  "description": "Replace a blade's text by UUID. Reconciles the blade's outgoing name-ref reblades: stale ones are deleted, new exact matches minted; near-matches returned as candidates. Optional `epithet`: renames the blade's working-reference label (a content change; empty/whitespace clears it); the same per-chain case-sensitive dedupe applies -- a collision retries as `epithet::blade_id` and sets the response flag epithet_deduped. Returns the updated blade, minted/deleted reblades, candidates, and the minted write id.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "blade_id": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Blade UUID." },
      "text": { "type": "string", "minLength": 1 },
      "epithet": { "type": "string", "description": "Optional working-reference label for the blade (NOT summonable content -- no alias entry, no name-ref target, no name-based resolution; addressing stays uuid + position). Unique per chain, CASE-SENSITIVE; empty/whitespace-only == absent. On a per-chain collision the stored epithet auto-dedupes to `epithet::blade_id` and the response carries the epithet_deduped flag. A blade WITH an epithet renders its text slot as {blade_epithet, blade_body}; without one, the body string." }
    },
    "required": ["vambrace", "blade_id", "text"]
  }
}
```

### 3.7 `blade_move`

A cross-chain travel whose epithet collides in the destination auto-dedupes to
`epithet::blade_id`; the response then carries `epithet_deduped: true` (§3.5's dedupe
contract, user ruling 2026-12-28).

```json
{
  "name": "blade_move",
  "description": "Move a blade to a new position within its chain, or to another chain. blade_order is re-established gapless in the same transaction. The blade's UUID and reblades are unchanged. A cross-chain travel whose epithet collides in the destination auto-dedupes to `epithet::blade_id`; the response then carries the epithet_deduped flag. Returns the blade's new chain and index and the minted write id.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "blade_id": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Blade UUID." },
      "to_chain": { "type": "string", "description": "Destination chain id or name; omitted = same chain." },
      "index": { "type": "integer", "minimum": 0, "description": "0-based destination position, measured after removal; omitted = end." }
    },
    "required": ["vambrace", "blade_id"]
  }
}
```

### 3.8 `blade_delete`

The response's `killed_rulings` (uuid + name) reports the child rulings left parentless
by the death — one of the three cascade sites (§3.17 / §3.22).

```json
{
  "name": "blade_delete",
  "description": "Delete a blade by UUID. Its outgoing reblades are cascade-deleted; incoming reblades are preserved and reported. blade_order is re-established gapless in the same transaction. Returns the incoming reblades and the minted write id.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "blade_id": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Blade UUID." }
    },
    "required": ["vambrace", "blade_id"]
  }
}
```

### 3.9 `batch`

**Per-op argument keys (`args_<verb>` scheme -- user ruling 2026-12-10, permanent):** each op item carries its arguments under a dedicated key named after the verb -- `args_chain_put`, ..., `args_reblade_put`, `args_reblade_delete` -- with that verb's fields explicitly declared in the schema (mirroring the standalone verb's inputSchema, minus the routing key). `required` is `["op"]` -- static JSON Schema cannot enforce "the key matches the op value", so the handler validates. The scheme exists because the MCP client's tool-call serialization drops object-valued fields inside array items unless the schema declares them: under the bare nested `args` shape, every batch call arrived with each op's arguments EMPTIED through the agent interface (the raw-wire path was unaffected); the per-op declared keys transfer intact (validated at 150 ops across all 10 verbs through the interface).

**TWO-PLACE DISCIPLINE: the batch schema and the standalone tool schemas are TWO PLACES -- any tool-surface change updates BOTH** (the args_<verb> blocks mirror the standalone inputSchemas, so a field change in one place is a change in the other). The handler reads `args_<verb>` and still accepts the nested `args` shape as a fallback for wire callers.

```json
{
  "name": "batch",
  "description": "Execute a list of write ops (chain_put, chain_delete, chain_split, chain_merge, blade_insert, blade_edit, blade_move, blade_delete, reblade_put, reblade_delete) atomically: one transaction, all-or-nothing, applied in order. Later ops observe earlier ops' effects, including auto-linking. Returns per-op results (with minted/candidates where applicable) and the single minted write id. Any op failure rolls back the whole batch.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "ops": {
        "type": "array",
        "minItems": 1,
        "items": {
          "type": "object",
          "description": "PERMANENT (user ruling 2026-12-10): per-op args keys -- each op's arguments live under args_<verb> with that verb's fields explicitly declared, so the client always has an exact declaration to reconstruct from. The handler still accepts the nested `args` shape (wire callers / the battery).",
          "properties": {
            "op": { "type": "string", "enum": ["chain_put", "chain_delete", "chain_split", "chain_merge", "blade_insert", "blade_edit", "blade_move", "blade_delete", "reblade_put", "reblade_delete"] },
            "args_chain_put": { "type": "object", "properties": { "chain_id": {"type": "string", "pattern": "uuid"}, "name": {"type": "string", "minLength": 1}, "intentions": {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"}, "no_autolink": {"type": "integer"}}}}, "rulings": {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"}, "state": {"type": "string"}, "body": {"type": "string"}}}} } },
            "...ONE args_<verb> BLOCK PER BATCH VERB, each mirroring that verb's standalone inputSchema properties (minus vambrace); the full declarations live in the server's tool definition": "...",
            "args_reblade_put": { "type": "object", "properties": { "src": {"type": "string", "pattern": "uuid"}, "dst": {"type": "string", "pattern": "uuid"}, "kind": {"type": "string", "enum": ["name-ref", "supersedes", "part-of", "source", "see", "conflict", "depends-on"]}, "note": {"type": ["string", "null"]} } }
          },
          "required": ["op"]
        }
      }
    },
    "required": ["vambrace", "ops"]
  }
}
```

### 3.10 `reblade_put`

The reblade closure: kind `ruled-at` is PROTECTED on this surface — `reblade_put` /
`reblade_delete` with it are rejected `protected_kind` and deflected (a `batch` op of
the kind fails the batch — rollback + deflection). Ruling parentage lives in the
`ruling` verb family and the structural verbs, never the public reblade surface; the
kind stays in the read enums (§3.15 / §3.16, §3.22).

The verb is CREATE-OR-UPDATE (ruled 2026-12-09): on an existing (src, dst, kind) the note is presence-masked (open_item's shape) -- omit to leave it unchanged, explicit null clears, a string sets it. A changed note claims ONE history row (the full bijection: the row was modified) + the family row's POST-IMAGE (the new note is in-hand on the write; unlike remove, nothing is cached from the live). An identical re-add is a true no-op (zero rows, the S27b shape). The endpoints and kind are never changed (remove the edge and re-add to change them).

```json
{
  "name": "reblade_put",
  "description": "Create-or-update an explicit typed link between two UUIDs. kind is the semantic relationship, never the endpoint type (that is implicit in the UUID). Endpoints must resolve in the tracked entity space (the timeline and registers are not endpoints). Create-or-update: on an existing (src, dst, kind) the note is presence-masked -- omit to leave it unchanged, explicit null clears, a string sets it (an identical re-add is a zero-row no-op); the endpoints and kind are never changed (remove the edge and re-add to change them). kind 'ruled-at' is PROTECTED: ruling parentage lives in the ruling verb family and the structural verbs, so reblade_put / reblade_delete with that kind are rejected (protected_kind) and deflected. Returns the reblade and the minted write id.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "src": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$" },
      "dst": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$" },
      "kind": { "type": "string", "enum": ["name-ref", "supersedes", "part-of", "source", "see", "conflict", "depends-on"] },
      "note": { "type": ["string", "null"], "description": "Link note. On a fresh add: recorded as given (omitted = NULL). On an existing (src, dst, kind): presence-masked -- omit to leave unchanged, explicit null clears, a string sets it; a changed note claims one history row + the family row's post-image (ruled 2026-12-09)." }
    },
    "required": ["vambrace", "src", "dst", "kind"]
  }
}
```

### 3.11 `reblade_delete`

```json
{
  "name": "reblade_delete",
  "description": "Remove the reblade identified by (src, dst, kind). Errors with not_found if absent. Returns the removed reblade and the minted write id.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "src": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$" },
      "dst": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$" },
      "kind": { "type": "string", "enum": ["name-ref", "supersedes", "part-of", "source", "see", "conflict", "depends-on"] }
    },
    "required": ["vambrace", "src", "dst", "kind"]
  }
}
```

### 3.12 `get`

```json
{
  "name": "get",
  "description": "Fetch any tracked entity by UUID. get is the investigatory probe across the uuid space: the record keeps the bare id key and ALWAYS carries a top-level space naming the resolved entity space. Chains return the composite: header, ordered blades (blade_id, pos, text), and intention names. Blades return the blade plus its chain's name. Intentions, open items, and rulings return their bare records. A dissolved (merged) UUID returns not_found; the dissolving merge is recoverable via history on that UUID.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "id": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$" },
      "count": {"type": "boolean", "description": "Optional. When present, the response is {count, total} instead of the record: count = the response's size (a chain composite → its blade count, a bare record → 1, an unresolved UUID → 0; for get, total = count). Read-surface keys — the section after this one."},
      "emit_path": {"type": "string", "minLength": 1, "description": "Optional. Emit the result set to this file instead of returning it (parent directory must exist; atomic temp + os.replace); read-only against the armory — no timeline row, no signature, no register, no vambrace mutation. Not with count. Read-surface keys — the section after this one."},
      "emit_format": {"type": "string", "enum": ["json", "ndjson"], "description": "With emit_path: json | ndjson only (md/csv stay with furnish stack renders); the emitted file is the bare payload — no envelope, no exported_at. Read-surface keys — the section after this one."}
    },
    "required": ["vambrace", "id"]
  }
}
```

### 3.13 `search`

```json
{
  "name": "search",
  "description": "Multi-probe union search across entity spaces: chain names, blade text, intention names, open item names/text, ruling names/bodies, the write timeline (op token only — the value slots dropped in the Phase-3 condensation). Probes are OR'd (substring, case-insensitive). Results are unioned, each with its entity space, UUID, name, and a context window around the match. Returns up to limit hits.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "probes": {
        "type": "array",
        "items": { "type": "string", "minLength": 1 },
        "minItems": 1,
        "description": "Search terms; unioned across spaces."
      },
      "spaces": {
        "type": "array",
        "items": { "type": "string", "enum": ["chain", "blade", "intention", "open_item", "ruling", "log"] },
        "description": "Restrict to these entity spaces; omitted = all."
      },
      "context": { "type": "integer", "minimum": 0, "description": "Characters of context on each side of a match. Default 120." },
      "limit": { "type": "integer", "minimum": 1, "description": "Maximum hits. Default 50." },
      "count": {"type": "boolean", "description": "Optional. When present, the response is {count, total} instead of the hits: count = hits in the window (after limit), total = all hits. Read-surface keys — the section after this one."},
      "emit_path": {"type": "string", "minLength": 1, "description": "Optional. Emit the result set to this file instead of returning it (parent directory must exist; atomic temp + os.replace); read-only against the armory — no timeline row, no signature, no register, no vambrace mutation. Not with count. Read-surface keys — the section after this one."},
      "emit_format": {"type": "string", "enum": ["json", "ndjson"], "description": "With emit_path: json | ndjson only (md/csv stay with furnish stack renders); the emitted file is the bare payload — no envelope, no exported_at. Read-surface keys — the section after this one."}
    },
    "required": ["vambrace", "probes"]
  }
}
```

### 3.14 `list`

```json
{
  "name": "list",
  "description": "List an entity space with filters. Returns bare records (chains as headers plus intention names; blade bodies only if include_blades). Filters are space-specific keys, ignored (with a warning in the response) where inapplicable: chains: intention (name), name_prefix; open items / rulings: state; the write timeline (`log`): one entry per request, keyed by the request's write_id (UUIDv7; entries carry write_id, ops, created, events); filters uuid (the request touched that entity), since, until (iso); deflected writes: state, since, until (iso); any space: name_prefix where the space has a name/alias field.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "space": { "type": "string", "enum": ["chain", "intention", "open_item", "ruling", "log", "deflected_write"] },
      "filter": {
        "type": "object",
        "properties": {
          "intention": { "type": "string" },
          "state": { "type": "string" },
          "uuid": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$" },
          "since": { "type": "string", "description": "iso, inclusive" },
          "until": { "type": "string", "description": "iso, inclusive" },
          "name_prefix": { "type": "string" }
        }
      },
      "include_blades": { "type": "boolean", "description": "For space=chain: include ordered blades in each record. Default false." },
      "limit": { "type": "integer", "minimum": 1, "description": "Default 50." },
      "offset": { "type": "integer", "minimum": 0, "description": "Default 0." },
      "count": {"type": "boolean", "description": "Optional. When present, the response is {count, total} instead of the items: count = rows in the window (after limit / offset), total = all rows matching the filters. Read-surface keys — the section after this one."},
      "emit_path": {"type": "string", "minLength": 1, "description": "Optional. Emit the result set to this file instead of returning it (parent directory must exist; atomic temp + os.replace); read-only against the armory — no timeline row, no signature, no register, no vambrace mutation. Not with count. Read-surface keys — the section after this one."},
      "emit_format": {"type": "string", "enum": ["json", "ndjson"], "description": "With emit_path: json | ndjson only (md/csv stay with furnish stack renders); the emitted file is the bare payload — no envelope, no exported_at. Read-surface keys — the section after this one."}
    },
    "required": ["vambrace", "space"]
  }
}
```

### 3.15 `reblades_of`

```json
{
  "name": "reblades_of",
  "description": "Incoming and/or outgoing reblades for a UUID, filterable by kind. Each edge is returned as {src, dst, kind, note, created} with both endpoints resolved: their entity space and name.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "id": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$" },
      "direction": { "type": "string", "enum": ["in", "out", "both"], "description": "Default both." },
      "kind": {"type": "string", "enum": ["name-ref", "supersedes", "part-of", "source", "see", "conflict", "depends-on", "ruled-at"]},
      "count": {"type": "boolean", "description": "Optional. When present, the response is {count, total} instead of the edges: count = edges (no limit today, so count = total). Read-surface keys — the section after this one."},
      "emit_path": {"type": "string", "minLength": 1, "description": "Optional. Emit the result set to this file instead of returning it (parent directory must exist; atomic temp + os.replace); read-only against the armory — no timeline row, no signature, no register, no vambrace mutation. Not with count. Read-surface keys — the section after this one."},
      "emit_format": {"type": "string", "enum": ["json", "ndjson"], "description": "With emit_path: json | ndjson only (md/csv stay with furnish stack renders); the emitted file is the bare payload — no envelope, no exported_at. Read-surface keys — the section after this one."}
    },
    "required": ["vambrace", "id"]
  }
}
```

### 3.16 `follow`

```json
{
  "name": "follow",
  "description": "Multi-hop traversal from a UUID through the reblade graph. Returns visited nodes {uuid, name, space} with the edge kinds traversed, up to max_hops. Cycles are detected and pruned. Chain nodes include blades only if expand_chains.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "from": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$" },
      "direction": { "type": "string", "enum": ["out", "in", "both"], "description": "Default out." },
      "kinds": {
        "type": "array",
        "items": {"type": "string", "enum": ["name-ref", "supersedes", "part-of", "source", "see", "conflict", "depends-on", "ruled-at"]},
        "description": "Restrict traversal to these kinds; omitted = any kind."
      },
      "max_hops": { "type": "integer", "minimum": 1, "description": "Default 2, maximum 5." },
      "expand_chains": { "type": "boolean", "description": "Include blades for chain nodes. Default false." },
      "count": {"type": "boolean", "description": "Optional. When present, the response is {count, total} instead of the nodes: count = visited nodes (no window today, so count = total). Read-surface keys — the section after this one."},
      "emit_path": {"type": "string", "minLength": 1, "description": "Optional. Emit the result set to this file instead of returning it (parent directory must exist; atomic temp + os.replace); read-only against the armory — no timeline row, no signature, no register, no vambrace mutation. Not with count. Read-surface keys — the section after this one."},
      "emit_format": {"type": "string", "enum": ["json", "ndjson"], "description": "With emit_path: json | ndjson only (md/csv stay with furnish stack renders); the emitted file is the bare payload — no envelope, no exported_at. Read-surface keys — the section after this one."}
    },
    "required": ["vambrace", "from"]
  }
}
```

### 3.17 `history`

Event history for any UUID — the identity rows of the write timeline — and, with it, the vambrace's timeline.
The contract formerly reserved is now settled and built: the history layer owns
the timeline. Content writes mint **event rows** into a per-vambrace
**sidecar** `<key>.history.db` beside `<key>.db`, mirrored 1:1 into the main
db's `history_refs`; `history` returns them with the entity's full write trace,
so one response carries both layers.

**Identity-only since the Phase-3 condensation (built 2026-12-20).** The
`history` table carries no value slots: the `field` / `old_val` / `new_val`
columns dropped and the Phase-2 stamp machinery was removed with them. The
timeline records which verb (`op`) touched which subject in which request,
when; the payload lives in the family tables. Response rows are
`{op, write_id, write_index, history_id, created}`; the `search` timeline
probe matches the op token only. Dated mentions of value-slot contents or
`[PHASE 2]` stamps later in this section are historical records of the
lifecycle as it then stood.

**Storage — the sidecar owns the timeline.** The sidecar is `ATTACH`ed to the same
connection at every routed open: the attached main db and the sidecar participate in
ONE spanning `BEGIN IMMEDIATE`..`COMMIT` (§1.4), so a request's `history` rows,
their `history_refs` mirror, and the entities they describe land or roll back
together. WAL, as the main db. The only true limit is power loss / OS crash exactly mid-commit — there
is deliberately no recovery machinery; Qatena is personal creative-project tooling,
not business-grade ops.

The sidecar is created **eagerly at birth**: `equip` and `acquire` seed it with a
**genesis row** (the vambrace's birth frame — NOT a `history` row): `kind`
(`equip` | `acquire` | `regenesis`) · `detail` (acquire = the mythos source path;
equip = null) · `history_ordinal` (the birth event — 1 on a fresh lineage; the rows
are the truth, this is the index) · `created`. It references the birth event by
`history_ordinal` only (renamed from `history_id` in the 2026-12-18 Stage 1b
naming pass — every column that directly corresponds to
`history.history_ordinal` shares the new name) — the
birth frame and the `history` table share one file, so no `write_id` is needed
here.

`genesis` is an **append-only birth-frame index** —
one row per lineage birth: today `equip` and `acquire`; `regenesis` (the
deferred rewind) appends its own row without touching the earlier ones. If the sidecar is missing at a routed open, it is created and its
schema bootstrapped **at open** with NO genesis row — the response's `genesis` is
empty; no false birth claim.

```sql
-- the sidecar <key>.history.db (attached beside the main db at every routed open)
CREATE TABLE IF NOT EXISTS genesis (
  kind       TEXT NOT NULL CHECK (kind IN ('equip', 'acquire', 'regenesis')),
  detail     TEXT,               -- acquire: the mythos source path; equip: NULL
  history_ordinal INTEGER,       -- the birth event (1 on a fresh lineage); the rows are the truth, this is the index
  created    INTEGER NOT NULL    -- Unix ns
);

-- the op-token register (walk 2 pass H, user rulings 2026-12-19): stage 2 of the
-- two-stage op-token ruling (2026-12-03) -- the lookup register with DISTINCT class /
-- action fields; history.op_id records the normalized lookup index. The
-- (class, action, qualifier) triples mirror verbs.py's CLOSED vocabulary. The
-- op-qualifier rulings (2026-12-24): phase 1 added the THIRD axis --
-- op_qualifier TEXT NOT NULL DEFAULT ''; phase 2 made every minted token
-- three-component (the base form's qualifier is an explicit ''); phase 3
-- (seed surgery) made the seeds ORDINAL-FREE -- the INSERT carries
-- (op_class, op_action, op_qualifier) only and the rowid auto-assigns DENSE
-- ordinals in statement order (sorted; the PK-collision hazard with
-- renumbered lists is eliminated; INSERT OR IGNORE dedupes on the VALUE
-- triple -- existing sidecars append safely). The base `ruling / put` row
-- is DROPPED -- dead under the op-token SHAPE rule (the qualified set is
-- exhaustive). Phase 4 (the reorder fold, ruled 2026-12-24) drops the
-- SIX base rows of the ordering verbs (blade delete/insert/move, ruling
-- delete/detach/move -- dead under the shape rule: their footprints
-- vary) and seeds each verb's qualified pair -- `simple` (no twin: the
-- shift gate did not gap) and `reordered` (the rebuild recording: a
-- mid-chain insert's position rides historical_blade_inserts, user
-- ruling 2026-12-26) -- 33 rows total. FIVE bases are RESTORED (user
-- rulings 2026-12-26): `blade / delete` (delete records NOTHING beyond
-- its claimed row -- no family row, no twin), `blade / move` (every
-- move writes the SAME footprint -- ONE historical_blade_moves row),
-- `ruling / move` (pass 2), `ruling / detach` (pass 3), and
-- `ruling / delete` (pass 4: the reorder set is retired) -- the
-- qualified pairs never vary their footprints -- 28 rows total.
-- The register is seeded at every sidecar bootstrap and FROZEN
-- per vambrace; the op value is SEEDED, not verb-aware. Old-shape sidecars
-- are NOT altered by CREATE IF NOT EXISTS -- per the no-installed-base
-- ruling the fix is direct (re-equip/rewrite); no migration machinery.
CREATE TABLE IF NOT EXISTS historical_ops (
  op_id        INTEGER PRIMARY KEY,  -- rowid alias, dense (auto-assigned)
  op_class     TEXT NOT NULL,
  op_action    TEXT NOT NULL,
  op_qualifier TEXT NOT NULL DEFAULT '',
  UNIQUE (op_class, op_action, op_qualifier)
);
INSERT OR IGNORE INTO historical_ops (op_class, op_action, op_qualifier) VALUES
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
  ('vambrace', 'saga', '');

-- IDENTITY-ONLY since the Phase-3 condensation (built 2026-12-20): the
-- field / old_val / new_val value-slot columns dropped and the Phase-2 stamp
-- machinery removed -- the row records WHICH verb (op_id) touched WHICH
-- subject (subject_uuid_ordinal) in WHICH request (write_uuid_ordinal /
-- write_rank_ordinal) WHEN (timestamp).
CREATE TABLE IF NOT EXISTS history (
  history_ordinal INTEGER PRIMARY KEY, -- dense per-event ordinal, append-only, global emission order
  write_uuid_ordinal INTEGER NOT NULL REFERENCES historical_uuids(uuid_ordinal),
                                             -- the request's UUIDv7 as a registry ordinal
                                             -- (walk 2 op 3, user rulings 2026-12-19); every
                                             -- event of the request shares it; the uuid string
                                             -- lives in the sidecar's `historical_uuids`
                                             -- register -- readers render it back under the
                                             -- unchanged `write_id` API key
  write_rank_ordinal INTEGER NOT NULL,   -- the event's 1-based ordinal within its request
                                          -- (renamed from `write_ordinal`, walk 2 op 1)
  op_id       INTEGER NOT NULL REFERENCES historical_ops(op_id),
                                     -- the event's op token as its register ordinal
                                     -- (walk 2 pass H; the timeline table carries FKs --
                                     -- the op-3 shape; the register is SEEDED, not
                                     -- verb-aware). The rendered vocabulary is
                                     -- `class / action` with ` / qualifier`
                                     -- appended when non-empty (op-qualifier
                                     -- phase 1, ruled 2026-12-24).
  subject_uuid_ordinal INTEGER NOT NULL
    REFERENCES historical_uuids(uuid_ordinal),
                                      -- the SUBJECT entity as a registry ordinal
                                      -- (walk 2 pass G); the uuid string lives in
                                      -- the sidecar's `historical_uuids` register
  timestamp   INTEGER NOT NULL      -- Unix ns (renamed from `created`,
                                     -- user ruling 2026-12-06: `created`
                                     -- is not unique to this table)
);
CREATE INDEX IF NOT EXISTS idx_history_write_uuid_ordinal ON history (write_uuid_ordinal);
CREATE INDEX IF NOT EXISTS idx_history_subject_uuid ON history (subject_uuid_ordinal, timestamp);

-- the denormalized CHECK/REVIEW surface of the identity-only timeline
-- (the v<Table> view convention; renders the registry ordinals back to
-- their strings + the op token)
CREATE VIEW IF NOT EXISTS vHistory AS
SELECT h.history_ordinal, w.uuid AS write_id, h.write_rank_ordinal,
       o.op_class || ' / ' || o.op_action || CASE WHEN o.op_qualifier <> '' THEN ' / ' || o.op_qualifier ELSE '' END AS op,
       s.uuid AS subject_uuid,
       h.timestamp
FROM history h
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN historical_ops o ON o.op_id = h.op_id
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal;

-- The blade-order twin (historical_blade_order, user-penned DDL
-- 2026-12-01) is RETIRED AND DROPPED (user ruling 2026-12-26): the
-- recording arc that emptied it -- chain_split's travel rode
-- historical_split_travel (M4, 2026-12-25); mid-chain inserts'
-- positions rode historical_blade_inserts (2026-12-26); deletes
-- record NOTHING beyond their claimed row (2026-12-26); moves'
-- landings ride historical_blade_moves (2026-12-26, below). The shift
-- gate (visit 5, 2026-12-07) survives as LIVE-side behavior only. The
-- ruling-order twin (historical_ruling_order) is ALSO dropped (pass 5 --
-- a separate axis, retired by the multi-pass ruling build). Old-shape
-- sidecars keep the dead tables (CREATE IF NOT EXISTS never drops; per
-- the no-installed-base ruling the fix is direct -- re-equip/rewrite).
-- the move-landing family (user ruling 2026-12-26): ONE row per
-- blade_move -- the destination chain + the RESOLVED landing index
-- (omitted index = tail; the verb resolves it pre-branch). The blade
-- rides the anchor row's subject (the family subject principle); the
-- source chain re-derives from the live data at replay. PK+FK on
-- history_ordinal (the 1:1 table is self-describing -- the
-- historical_blade_inserts precedent). Rows mint NO history_refs
-- mirror (the anchor is a pointer, not a claim). The base token
-- `blade / move` never varies its footprint (every move writes exactly
-- one row; the J1 true no-op writes nothing at all).
CREATE TABLE IF NOT EXISTS historical_blade_moves (
  history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
  dst_chain_uuid_ordinal INTEGER NOT NULL,
  move_at_index INTEGER NOT NULL
);
CREATE VIEW IF NOT EXISTS vHistorical_blade_moves AS
SELECT f.history_ordinal, w.uuid AS write_id, s.uuid AS blade_id,
       c.uuid AS dst_chain_id, f.move_at_index
FROM historical_blade_moves f
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN historical_uuids s ON s.uuid_ordinal = h.subject_uuid_ordinal
JOIN historical_uuids c ON c.uuid_ordinal = f.dst_chain_uuid_ordinal;
-- The ruling-order twin (historical_ruling_order, the fourth ordering axis,
-- ruled 2026-12-03) is RETIRED AND DROPPED (user ruling 2026-12-26, pass 5):
-- the multi-pass ruling build retired its faces per verb -- put's
-- gained-parent face rode historical_ruling_admin (pass 1); the
-- move / detach / delete REORDER faces retired (passes 2-4: the recording
-- is the admin row / claimed row + the verb's mechanics; the gapless
-- renumbering re-derives on replay by re-firing the verb). ZERO writers
-- remained -- the table + its view are dropped. Old-shape sidecars keep
-- the dead tables (CREATE IF NOT EXISTS never drops; per the
-- no-installed-base ruling the fix is direct -- re-equip/rewrite). The
-- LIVE ruling_order table + its slot mechanics are UNAFFECTED (the
-- fourth ordering axis lives on the live side; the tail-append seating
-- is by design -- rulings have no list-insertion mechanics).
-- the vambrace-ops family table (Phase 2 visit 1, ruled 2026-12-05): one
-- row per claiming history row of the vambrace ops (equip / acquire /
-- the saga rows; regenesis when the deferred rewind lands), PK + FK onto
-- history(history_ordinal) -- 1:1 with the claiming rows. WIDE, new-value-only
-- columns; the op tells replay which column to read: source_uuid = the
-- vambrace's own uuid on equip, the SOURCE vambrace's uuid on acquire,
-- the write_id on regenesis; saga = the value on the saga rows (the
-- equip's birth row carries none -- sagas mint their own history rows).
-- No history_refs mirror -- outside the full-bijection subject set (the
-- order-twin precedent).
CREATE TABLE IF NOT EXISTS historical_vambrace_ops (
  history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
  source_uuid TEXT,
  saga       TEXT
);
-- the open-items family table (Phase 2 visit 2, ruled 2026-12-05): the
-- COMPLETE POST-PUT image of the open_items row an open_item put claims -
-- the wide SNAPSHOT shape (the historical_blade_order species: the
-- recorded datum is the state after the verb, not the delta). Every row
-- is a COMPLETE snapshot of the live row, just now normalized (the
-- user's framing, ruled 2026-12-19): the nine content columns EXCEPT
-- state ride historical_freeform as verb-aware ordinals since content
-- normalization walk 1, pass 5 (NO FKs -- the history-car rule; NULL
-- stays NULL, NO clear-tracking -- the reblade pass's clear->0 PK0 does
-- NOT apply to this family: the read-back machinery can't distinguish
-- clears, and the user's framing settled it); STATE stays on its seeded
-- register (historical_open_item_states -- pass 1, a register value, not
-- freeform). The open_item columns are NOT type-bound (user ruling: "We
-- don't enforce it and SQLite doesn't either") -- a quantity like 5
-- rides as an integer, "soon" as text. id / created / updated excluded
-- (the anchor row carries the uuid and created; updated is a
-- machine-timestamp sidekick, never an independent claim).
-- history_ordinal = the claiming row's history_ordinal, 1:1. The request's write
-- uuid is NOT a column here: every family row is recorded in the same request as
-- its anchor history row, so the write uuid is derivable off it (the
-- write_uuid_ordinal column DROPPED -- user ruling 2026-12-27). open_item / delete mints ZERO rows
-- here (replay walks the main history as the source of truth; the
-- delete's single STAMPED row is the record - the delete token joins
-- the family's stamping lifecycle, ruled 2026-12-05). No history rows
-- and no history_refs mirror -- the anchor is a pointer, not a claim;
-- the table sits outside the full-bijection subject set (the visit-1
-- precedent).

-- the self-contained states register (Phase 3 normalization pass 1, user
-- rulings 2026-12-19): the sidecar's OWN seeded twin of open_item_states --
-- the self-contained-lookup pattern extended; same 3 seeds / ordinals.
CREATE TABLE IF NOT EXISTS historical_open_item_states (
  open_item_state_ordinal INTEGER PRIMARY KEY,
  open_item_state TEXT NOT NULL UNIQUE
);
INSERT INTO historical_open_item_states (open_item_state_ordinal, open_item_state) VALUES (1, 'open'), (2, 'shelved'), (3, 'resolved');

CREATE TABLE IF NOT EXISTS historical_open_items (
  history_ordinal INTEGER PRIMARY KEY,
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
);
-- the view convention (user rulings 2026-12-19): `v<Table>` -- the denormalized
-- CHECK/REVIEW surface for the sidecar family table; NO stripping aliases. REBUILT
-- by walk 1 pass 5 (user rulings 2026-12-19): the nine freeform ordinals denormalize
-- through nine LEFT JOINs to historical_freeform, each rendering under its
-- pre-normalization name -- zero reconstruction logic (plain pass-through retains
-- the stored class); the state register JOIN passes through (pass 1). Walk 2 op 4:
-- the write anchor renders `w.uuid AS write_id` via the registry JOIN.
CREATE VIEW IF NOT EXISTS vHistorical_open_items AS
SELECT f.history_ordinal, w.uuid AS write_id, f_n.freeform_value AS open_item_name,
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
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal;

-- the intention-entity family table (Phase 2 visit 3, ruled 2026-12-06;
-- put + delete first): the COMPLETE POST-PUT image of the
-- intentions row an `intention / put` claims - the wide SNAPSHOT
-- shape (visit 2's precedent): the name + no_autolink are the row's ENTIRE
-- content surface; id / created / updated excluded (the anchor row
-- carries the uuid and created), and the subject uuid is excluded too
-- ("derived on the JOIN walk" - the family tables never repeat the
-- subject; the user-penned DDL minus intention_id). Covers the fresh
-- mint, the refining-only update row (the post-image), the chain_put /
-- chain_split ride-along mints alike (the family op), AND the orphan-rescue
-- pen birth (minted
-- under ruling detach but op `intention / put` per the family-op ruling;
-- uniform treatment -- the token IS the family; seeded no_autolink=1;
-- user ruling 2026-12-18). `intention / delete` mints ZERO rows
-- here (the visit-2 precedent - replay re-fires delete by uuid off the
-- anchor; the forensic name no longer rides the row); rename / detach
-- join at their own visits. history_ordinal = the claiming row's history_ordinal, 1:1
-- (REFERENCES per the ruling-#5 anchor mechanic). The request's write uuid is NOT a
-- column here -- derivable off the anchor history row (the write_uuid_ordinal
-- column DROPPED -- user ruling 2026-12-27). No history
-- rows and no history_refs mirror -- the anchor is a pointer, not a
-- claim; the table sits outside the full-bijection subject set.
-- Content normalization (walk 1, pass 3; user rulings 2026-12-19):
-- the name rides historical_freeform as a VERB-AWARE ordinal --
-- `intention_name_ordinal INTEGER NOT NULL`, NO FK (the history-car
-- rule; the blade pass's `blade_body_ordinal` precedent). The family's
-- freeform content surface is EXACTLY the name: intention_uuid_ordinal is an
-- entity reference (walk 2 pass B), no_autolink is a 0/1 flag,
-- NOT freeform. NOT NULL: every mint site carries the name -- the verb's
-- fresh + refining-only rows, the chain_put / chain_split ride-along fresh +
-- refining-only, the rename post-image, the move fresh-destination
-- ride-along, and the pen birth (the constant ORPHAN_PEN registers like any
-- other value).
CREATE TABLE IF NOT EXISTS historical_intentions (
  history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
  intention_name_ordinal INTEGER NOT NULL,
  no_autolink INTEGER NOT NULL DEFAULT 0
);

-- The view convention (user ruling 2026-12-19) extends to the intention
-- family (walk 1, pass 3): vHistorical_intentions denormalizes the name
-- ordinal back to its register TEXT -- the rendering column keeps the
-- pre-normalization name `intention_name` (the vHistorical_blades
-- precedent; NO stripping aliases); no_autolink renders as-is. The
-- CHECK/REVIEW surfaces read the view; production rendering keeps the
-- register JOIN shape.
CREATE VIEW IF NOT EXISTS vHistorical_intentions AS
SELECT f.history_ordinal, w.uuid AS write_id,
  fr.freeform_value AS intention_name, f.no_autolink
FROM historical_intentions f
LEFT JOIN historical_freeform fr ON fr.freeform_ordinal = f.intention_name_ordinal
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal;
-- the membership-event family table (Phase 2 visit 3, ruled 2026-12-06;
-- the detach visit + the attach op): the chain endpoint of every
-- `intention / detach` AND `intention / attach` history row - the
-- subject is the INTENTION (the anchor row's uuid, ruling 2026-12-06;
-- "derived on the JOIN walk"), so the table carries the NON-subject
-- endpoint only: chain_uuid_ordinal (the user-penned DDL minus intention_id). One
-- row per membership event -- each NEWLY inserted chain_put/split
-- map-ADD row mints its `intention / attach` ride-along UNDER THE
-- INTENTION (the hook, ruled + BUILT 2026-12-06; an already-mapped
-- membership mints nothing -- the no-op check). history_ordinal = the claiming row's history_ordinal,
-- 1:1 (REFERENCES per the ruling-#5 anchor mechanic). The request's write uuid is
-- NOT a column here -- derivable off the anchor history row (the
-- write_uuid_ordinal column DROPPED -- user ruling 2026-12-27). No history
-- rows and no history_refs mirror -- the anchor is a pointer, not a
-- claim; the table sits outside the full-bijection subject set.
CREATE TABLE IF NOT EXISTS historical_chain_intention_map (
  history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
  chain_uuid_ordinal INTEGER NOT NULL
);
-- the intention-move family table (Phase 2 visit-3 extension, ruled
-- 2026-12-06): the two NON-SUBJECT endpoints of every `intention /
-- move` history row -- the subject is the SOURCE intention (the
-- membership being popped; the anchor row's uuid, "derived on the
-- JOIN walk"), so the table carries chain_uuid_ordinal (the mover) +
-- to_intention_uuid_ordinal (the destination) and never the source. One row
-- per moved chain (a batch move = N rows, one per chain, under ONE
-- write_id with write_rank_ordinal spanning them). No history rows and no
-- history_refs mirror (the anchor is a pointer, not a claim); the
-- table sits outside the full-bijection subject set.
CREATE TABLE IF NOT EXISTS historical_intention_moves (
  history_ordinal      INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
  chain_uuid_ordinal        INTEGER NOT NULL,
  to_intention_uuid_ordinal INTEGER NOT NULL
);
-- the chain-header family table (Phase 2 visit 4, ruled 2026-12-06; the
-- chain family's put + delete increment): the COMPLETE POST-PUT name
-- image of the chains row a `chain / put` claims - the wide
-- SNAPSHOT shape (the historical_open_items / historical_intentions
-- species: the recorded datum is the state AFTER the verb, not the
-- delta). Covers BOTH `chain / put` row sites -- the fresh birth,
-- the rename's post-image (the old name stays derivable: walk the prior
-- snapshots -- the visit-1 new-value-only ruling). (The orphan-rescue
-- PEN BIRTH moved OUT of this table -- user ruling 2026-12-18: the pen
-- is an intention now, riding historical_intentions.) The
-- `chain / split` driver row IS the new chain's birth and ALSO carries
-- that name here, anchored on the driver's history_ordinal (user ruling 2026-12-07 -- a standard header, no
-- specialized table).
-- `chain_name_ordinal` is NOT NULL -- a chain always has a name (birth
-- requires it, rename always sets it, no clear path); id / created /
-- updated excluded
-- (the anchor row carries the uuid and created). `chain / delete` mints
-- ZERO rows here (the visit-2 precedent #5: the forensic row carries the
-- stamp -- op + uuid only; the name no longer rides the row; replay
-- re-fires the delete by uuid). history_ordinal = the claiming row's history_ordinal, 1:1
-- (REFERENCES per the ruling-#5 anchor mechanic). The request's write uuid is NOT a
-- column here -- derivable off the anchor history row (the write_uuid_ordinal
-- column DROPPED -- user ruling 2026-12-27). No history
-- rows and no history_refs mirror -- the anchor is a pointer, not a
-- claim; the table sits outside the full-bijection subject set.
-- Content normalization (walk 1, pass 4; user rulings 2026-12-19):
-- the name rides historical_freeform as a VERB-AWARE ordinal --
-- `chain_name_ordinal INTEGER NOT NULL`, NO FK (the history-car
-- rule; the intention pass's `intention_name_ordinal` precedent).
-- The chain family's freeform content surface is EXACTLY the name:
-- chain_uuid_ordinal is an entity reference (walk 2 pass C). Captures: the
-- chain_put fresh birth, the chain_put rename post-image, and the
-- chain_split driver (the new chain's name -- the visit-4
-- family-carrier ruling); chain / delete mints ZERO family rows
-- (the visit-2 precedent). The pen is not here (migrated to the
-- intention family by the carrier work).
CREATE TABLE IF NOT EXISTS historical_chains (
  history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
  chain_name_ordinal INTEGER NOT NULL
);

-- The view convention (user ruling 2026-12-19) extends to the chain
-- family (walk 1, pass 4): vHistorical_chains denormalizes the name
-- ordinal back to its register TEXT -- the rendering column keeps the
-- pre-normalization name `chain_name` (the vHistorical_intentions
-- precedent; NO stripping aliases). The CHECK/REVIEW surfaces read
-- the view; production rendering keeps the register JOIN shape.
CREATE VIEW IF NOT EXISTS vHistorical_chains AS
SELECT f.history_ordinal, w.uuid AS write_id,
  fr.freeform_value AS chain_name
FROM historical_chains f
LEFT JOIN historical_freeform fr ON fr.freeform_ordinal = f.chain_name_ordinal
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal;
-- the blade value-address family table (Phase 2 blade-family visit, ruled
-- 2026-12-07): mirrors the live `blades` row -- a VALUE ADDRESS
-- table "just like in the live db" (membership and the text value are
-- distinct axes; their coexistence here is MIRRORING the live db with
-- deference to reconstruction needs, not conflation). Every claiming
-- blade op's history_ordinal gets exactly ONE
-- family row (PK 1:1): insert (the new text), edit (the post-text -- the
-- identical-text stale-ref reconciliation included). TWO members LEFT
-- the family (user rulings 2026-12-26):
-- blade DELETE mints NO family row at all (its base token claims the
-- history row alone; the replay contract is fully carried by the
-- identity row + the verb's mechanics); blade MOVE LEFT too -- its
-- landing rides historical_blade_moves (the post-text mirror was
-- snapshot convenience: move doesn't change text). The `reordered`
-- flag column is RETIRED (op-qualifier phase 4, ruled 2026-12-24);
-- INSERT is now the family's ONLY qualified verb (the qualifier IS the
-- recording footprint: mid-chain inserts ride historical_blade_inserts).
-- The blade-order twin (historical_blade_order) is RETIRED ENTIRELY
-- (user ruling 2026-12-26 -- dropped; its last writer, move, left for
-- historical_blade_moves), so replay branches on the token + the
-- argument tables (PENDING 7, recording side only here; the full
-- replay-consequence examination is reserved for the replay branch). chain_split /
-- chain_merge bypass this table entirely (replay-side: split = full
-- automatic rewrite, merge = full automatic append). No history_refs
-- mirror; outside the full-bijection subject set.
-- Content normalization (walk 1, pass 2; user rulings 2026-12-19):
-- the body text rides historical_freeform as a VERB-AWARE ordinal --
-- `blade_body_ordinal INTEGER NOT NULL`, NO FK (the history-car
-- rule; the reblade pass's `note_ordinal` precedent). The blade
-- family's freeform content surface is EXACTLY the body: chain_uuid_ordinal /
-- blade_uuid_ordinal are entity references (walk 2 passes C/D). PK0 lives in
-- the convention (a cleared value would
-- mint ordinal 0) but blade text has no clear path, so the register
-- always holds a real value. Captures: insert / edit (the
-- post-image) / move (both branches, the post-move body) / delete
-- (the DYING text -- preserved losslessly per the visit-5 ruling;
-- the ruling's substance stands, its storage changed).
-- The epithet post-image (user ruling 2026-12-28): `blade_epithet_ordinal`
-- rides the SAME family row -- NULL = absent; the verb-aware ordinal
-- rides historical_epithets (NO FK -- the history-car rule, the
-- blade_body_ordinal precedent). The RECORDING FOOTPRINT is UNCHANGED:
-- no new op token, the ordinal is just one more post-image column on
-- the existing row (proven by test: the op-token lists are identical
-- with/without epithet for simple AND reordered inserts).
CREATE TABLE IF NOT EXISTS historical_blades (
  history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
  chain_uuid_ordinal INTEGER NOT NULL,
  blade_uuid_ordinal INTEGER NOT NULL,
  blade_body_ordinal INTEGER NOT NULL,
  blade_epithet_ordinal INTEGER
);

-- The epithets twin (user ruling 2026-12-28): the sidecar leg of the
-- blade epithet register -- same shape, same BINARY (case-sensitive)
-- uniqueness; VERB-ASSIGNED growth (no seeds -- the verb registers at
-- write time, the _hist_epithet_ordinal resolver). Self-contained within
-- the history db (the self-contained-lookup pattern); NEVER cross-file
-- (sidecar reads join this register, main reads join `epithets`).
CREATE TABLE IF NOT EXISTS historical_epithets (
  epithet_ordinal INTEGER PRIMARY KEY,
  epithet         TEXT NOT NULL UNIQUE  -- BINARY collation: case-SENSITIVE
);

-- The view convention (user ruling 2026-12-19) extends to the blade
-- family (walk 1, pass 2): vHistorical_blades denormalizes the body
-- ordinal back to its register TEXT -- the rendering column keeps the
-- pre-normalization name `blade_body` (the vHistorical_reblades
-- precedent; NO stripping aliases -- `blade_body` IS the
-- disambiguated name). The CHECK/REVIEW surfaces read the view;
-- production rendering keeps the register JOIN shape. The epithet
-- post-image denormalizes through the twin the same way (user ruling
-- 2026-12-28).
CREATE VIEW IF NOT EXISTS vHistorical_blades AS
SELECT f.history_ordinal, w.uuid AS write_id, c.uuid AS chain_id, g.uuid AS blade_id,
  fr.freeform_value AS blade_body,
  e.epithet AS blade_epithet
FROM historical_blades f
LEFT JOIN historical_freeform fr ON fr.freeform_ordinal = f.blade_body_ordinal
LEFT JOIN historical_epithets e ON e.epithet_ordinal = f.blade_epithet_ordinal
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN historical_uuids c ON c.uuid_ordinal = f.chain_uuid_ordinal
JOIN historical_uuids g ON g.uuid_ordinal = f.blade_uuid_ordinal;

-- Phase 2 visit 6 (the reblade family, ruled 2026-12-09): the FLOOR shape
-- for ALL reblades -- the basic family first (rulings have extra rules
-- attached but are fundamentally reblades; their own shape was the ruling
-- visit's business -- visit 7, ruled 2026-12-18, F5 UNIFIED: the ruled-at
-- parentage payloads ride THIS table with kind='ruled-at', dst_uuid_ordinal = the
-- PARENT endpoint, note NULL -- except a `ruling / move` row, whose note
-- carries the OLD parent's uuid (the transfer's only datum unrecoverable
-- from the live table after the fact; the old edge's death is
-- verb-inherent, re-derived on re-fire). [SUPERSEDED for the ruling family
-- 2026-12-20 -- the ruling recording redesign (scratch/RULING_RECORDING_SPEC.md):
-- ruled-at rows NO LONGER mint here -- the family retired to its own tables
-- (historical_ruling_admin + the twin's two styles); the table stays reserved
-- for the reblade family's own non-ruled-at work, and the ruled-at / move-note
-- machinery below stands dormant.] Subject model (user ruling
-- 2026-12-18): the HID subject of a ruling-verb row is ALWAYS THE RULING
-- -- so for ruled-at rows dst_uuid_ordinal holds the edge's src-side endpoint;
-- the column reads as "the endpoint that is not the HID subject"
-- (deliberate, not an inversion). One row per
-- claiming history row (PK 1:1): the kind (the field, moved off the row;
-- since Phase 3 normalization step 2 the payload IS the ordinal --
-- `reblade_kind_ordinal`, the capture feeds what it wrote live) + the
-- non-subject endpoint (the subject = src rides the anchor; dst_uuid_ordinal
-- serves BOTH verbs -- born / dead endpoint, replay re-fires by the
-- (src, dst, kind) triple -- the VALUE triple, the kind leg resolved
-- through the register) + the reclaimed note (the remove row's
-- note is NULL, ruled 2026-12-09 -- replay doesn't care). No
-- history_refs mirror; outside the full-bijection subject set.
-- Normalization step 2 (user ruling 2026-12-18): the kind column becomes
-- the indexed-value reference, and the sidecar carries its OWN kinds
-- register -- historical_reblades references it, self-contained within
-- the db (the user's rule: "We want lookup tables to be self-contained
-- within each db per whatever is actually getting looked up"; the
-- pattern extrapolates to any future lookup table: a live register + a
-- seeded historical twin, seeded directly at equip/bootstrap alongside
-- its live counterpart -- same seeds, same ordinals).
CREATE TABLE IF NOT EXISTS historical_reblade_kinds (
  reblade_kind_ordinal INTEGER PRIMARY KEY,
  reblade_kind  TEXT NOT NULL UNIQUE
);
INSERT OR IGNORE INTO historical_reblade_kinds (reblade_kind_ordinal, reblade_kind) VALUES
  (1, 'name-ref'), (2, 'supersedes'), (3, 'part-of'), (4, 'source'), (5, 'see'),
  (6, 'conflict'), (7, 'depends-on'), (8, 'ruled-at');

-- Content normalization (walk 1, pass 1; user rulings 2026-12-19): the RAW
-- freeform register -- ONE register for everything ("the history db is
-- append-only and mostly lax on constraints, it's sufficient to use a
-- single historical_freeform register for everything"), values =
-- "essentially ANYTHING the user passes" (names + bodies + notes +
-- saga). A raw table ("what pattern??? it's a raw table" -- no seeding,
-- no standalone pass; born with the first family that needs it). PK0
-- semantics (the visit-2 record): a CLEARED value carries ordinal 0
-- (absent from the register -- the register holds only real values
-- >= 1); an ABSENT value is NULL. NO FK: the history car uses none
-- ("zero reason to use FKs in the history car so zero reason to
-- constraint a verb-aware ordinal") -- the ordinal is assigned
-- VERB-AWARE at write time (the resolver registers on demand,
-- INSERT OR IGNORE + lookup).
-- STRICT + ANY (the approved solution report, user-ratified 2026-12-19,
-- after an external consult; supersedes the original TEXT declaration --
-- an AGENT choice made in the reblade pass before the type question
-- existed): the column carries NO affinity, so every incoming value
-- stores AS-IS with its SQLite storage class intact (integer / real /
-- text / blob; NULL remains prohibited by NOT NULL). The open_item
-- tracking fields are NOT type-bound ("we don't enforce it and SQLite
-- doesn't either"), so a quantity like 5 must survive as an integer
-- through the denormalizing views -- no CAST / GLOB reconstruction
-- downstream. Uniqueness is STORAGE-CLASS-SENSITIVE via the expression
-- index: INTEGER 5, REAL 5.0, and TEXT '5' are DISTINCT registrations
-- (deliberate -- different values the user passed); within a class,
-- SQLite's normal equality applies. The column is named freeform_VALUE
-- (the rename rides the change: freeform_text was never an accurate
-- description). Requires SQLite >= 3.37.0 (STRICT tables; this machine:
-- 3.45.3); migration is moot under the no-installed-base re-emit
-- policy.
CREATE TABLE IF NOT EXISTS historical_freeform (
  freeform_ordinal INTEGER PRIMARY KEY,
  freeform_value   ANY NOT NULL
) STRICT;
CREATE UNIQUE INDEX IF NOT EXISTS ux_historical_freeform_value
ON historical_freeform (typeof(freeform_value), freeform_value);

-- The uuid registry (content-normalization walk 1, pass 1; the uuid LEG
-- of walk 2 builds on it). Born NOW for the move-note datum (the moved
-- ruled-at reblade rows carry the OLD parent's uuid -- user ruling
-- 2026-12-18 -- here as a verb-aware ordinal). Walk 2 extends it: the
-- live `uuids` register + lockstep birth registration + every entity
-- reference -> ordinal. Until then, registration is ON-DEMAND (INSERT
-- OR IGNORE + lookup) -- the lookup finds existing registrations, so
-- assignments stay consistent. NO FK (the history-car rule).
CREATE TABLE IF NOT EXISTS historical_uuids (
  uuid_ordinal INTEGER PRIMARY KEY,
  uuid         TEXT NOT NULL UNIQUE
);

-- note_ordinal: the POLYMORPHIC reference (walk 1, pass 1). Reblade rows
-- (reblade / put, / delete): the note text rides historical_freeform
-- (PK0: cleared = 0, absent = NULL). Moved ruled-at rows (ruling / move
-- + the split's move dispositions): the OLD parent's uuid rides
-- historical_uuids. The view (vHistorical_reblades) resolves both ways
-- op-aware (the moved-ruled-at leg is DORMANT since the 2026-12-20 ruling
-- recording redesign -- the family no longer mints rows here; the old parent's
-- uuid now rides historical_ruling_admin.extra_uuid_ordinal). NO FK (the
-- history-car rule -- verb-aware ordinals).
CREATE TABLE IF NOT EXISTS historical_reblades (
  history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
  reblade_kind_ordinal INTEGER NOT NULL REFERENCES historical_reblade_kinds(reblade_kind_ordinal),
  dst_uuid_ordinal INTEGER NOT NULL,
                                             -- walk 2 pass F: the non-subject endpoint's
                                             -- sidecar-space ordinal (historical_uuids;
                                             -- NO FK -- the history-car rule)
  note_ordinal INTEGER
);

-- The view convention (user ruling 2026-12-19, SPEC §2): the denormalized
-- CHECK/REVIEW surface for the sidecar family table -- the battery's family
-- checks read the VIEW; the pins stay value-shaped. Production rendering
-- keeps the register-JOIN shape. NO stripping aliases -- the register's
-- disambiguated column name (`reblade_kind`) is exposed as-is (user
-- correction 2026-12-19, verbatim: "Don't strip away the type label in
-- the view. That completely defeats the renames we did"; the rule
-- generalizes: the future passes' state views expose `open_item_state` /
-- `ruling_state`, never bare `state`). Walk 1 pass 1 (user rulings
-- 2026-12-19): the note resolves OP-AWARE -- moved ruled-at rows
-- (kind 'ruled-at' with a non-NULL note_ordinal; clone/detach rows
-- carry NULL and reblade_put cannot carry ruled-at, protected_kind)
-- render the OLD parent's uuid from historical_uuids; every other row
-- renders the freeform text from historical_freeform. A CLEARED note
-- (note_ordinal = 0) misses both joins -> NULL. Walk 2 op 4: the view
-- carries TWO uuid joins -- `u` for the move-note datum, `w` for the
-- write anchor (`w.uuid AS write_id`). The op-aware ruled-at / move-note
-- CASE stands but is DORMANT -- the ruling family retired from this table
-- 2026-12-20 (the recording redesign).
CREATE VIEW IF NOT EXISTS vHistorical_reblades AS
SELECT f.history_ordinal, w.uuid AS write_id, k.reblade_kind, dd.uuid AS dst_uuid,
  CASE WHEN k.reblade_kind = 'ruled-at' AND f.note_ordinal IS NOT NULL
       THEN u.uuid ELSE fr.freeform_value END AS note
FROM historical_reblades f
JOIN historical_reblade_kinds k ON k.reblade_kind_ordinal = f.reblade_kind_ordinal
LEFT JOIN historical_freeform fr ON fr.freeform_ordinal = f.note_ordinal
LEFT JOIN historical_uuids u ON u.uuid_ordinal = f.note_ordinal
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN historical_uuids dd ON dd.uuid_ordinal = f.dst_uuid_ordinal;

-- Phase 2 visit 7 (the ruling family, ruled 2026-12-18): the WIDE
-- SNAPSHOT (the open_item precedent) of a ruling's content surface --
-- ruling_name / state / ruling_body (the state slot is
-- `ruling_state_ordinal` since normalization pass 2, user rulings 2026-12-19;
-- the name + body slots are `ruling_name_ordinal` / `ruling_body_ordinal`
-- since content normalization walk 1 pass 6, user rulings 2026-12-19 -- they
-- ride `historical_freeform` as verb-aware ordinals, NO FKs -- the
-- history-car rule), the COMPLETE POST-PUT image as it stands AFTER the put.
-- Fed by `ruling / put` rows ONLY when the BODY (name/state/body) is
-- involved -- the fresh mint (always), a body-changing update, the host-side
-- (chain_put / blade_insert / open_item put) ride-along fresh/refining-only
-- rows; a PARENTS-ONLY put claims its history row but ZERO family rows (the
-- recording redesign, 2026-12-20 -- supersedes the earlier "a parent-gain
-- keeps its O1 content row" refinement: the put's parentage face rides the
-- admin log's gained-parent rows, not this table). move / detach change no
-- content column (ZERO family rows -- the redesign retired the family from
-- historical_reblades; the transfers record in historical_ruling_admin; the
-- twin reorder sets RETIRED, passes 2-4, user ruling 2026-12-26 -- the
-- gapless renumbering re-derives on replay); delete mints ZERO family rows (the visit-2 precedent
-- -- replay re-fires the delete by uuid off the anchor; the forensic name
-- no longer rides the row). The pen birth rides the intention family
-- (op `intention / put`, historical_intentions -- the carrier migration
-- 2026-12-18).
-- id / created / updated excluded (the anchor row carries the uuid +
-- created; updated is the machine-timestamp sidekick, never an
-- independent claim). Rows mint NO history rows and NO history_refs
-- mirror; outside the full-bijection subject set.
-- the self-contained states register (Phase 3 normalization pass 2, user
-- rulings 2026-12-19): the sidecar's OWN seeded twin of ruling_states --
-- the self-contained-lookup pattern; same 4 seeds / ordinals.
CREATE TABLE IF NOT EXISTS historical_ruling_states (
  ruling_state_ordinal INTEGER PRIMARY KEY,
  ruling_state TEXT NOT NULL UNIQUE
);
INSERT OR IGNORE INTO historical_ruling_states (ruling_state) VALUES ('active'), ('corrected'), ('deferred'), ('final'), ('obsolete'), ('proposed'), ('rejected'), ('retracted'), ('superseded');

CREATE TABLE IF NOT EXISTS historical_rulings (
  history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
  ruling_name_ordinal INTEGER NOT NULL,
  ruling_state_ordinal INTEGER NOT NULL REFERENCES historical_ruling_states(ruling_state_ordinal),
  ruling_body_ordinal INTEGER
);
-- the view convention (user rulings 2026-12-19): `v<Table>` -- the denormalized
-- CHECK/REVIEW surface for the sidecar family table; NO stripping aliases (the
-- register's disambiguated column name is exposed as-is -- pass 2). REBUILT at
-- content normalization walk 1 pass 6 (user rulings 2026-12-19): the name + body
-- slots denormalize back through `historical_freeform` (two LEFT JOINs -- the
-- open_item-pass precedent; pass-through, no reconstruction).
CREATE VIEW IF NOT EXISTS vHistorical_rulings AS
SELECT f.history_ordinal, w.uuid AS write_id, f_n.freeform_value AS ruling_name,
       k.ruling_state, f_b.freeform_value AS ruling_body
FROM historical_rulings f
JOIN historical_ruling_states k ON k.ruling_state_ordinal = f.ruling_state_ordinal
LEFT JOIN historical_freeform f_n ON f_n.freeform_ordinal = f.ruling_name_ordinal
LEFT JOIN historical_freeform f_b ON f_b.freeform_ordinal = f.ruling_body_ordinal
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal;

-- The ruling-family ADMIN log (ruling recording redesign, settled + BUILT
-- 2026-12-20 -- scratch/RULING_RECORDING_SPEC.md, the authoritative spec):
-- the parentage EVENTS -- TRANSFERS (move / detach) per DEPARTING parent +
-- put GAINED-PARENT rows (user ruling 2026-12-26: extra NULL, one per gained
-- parent, anchored on the put's own row). An
-- append-only ANCHORED log following the order-twin precedent --
-- history_ordinal is the verb row's anchor and is NOT unique (a detach fans
-- out to N admin rows under one history row: one per popped parent; a move is
-- exactly 1). No PK / index / FK ceremony: a log, not a database (single
-- server writer, per-request spanning tx); the endpoint columns are
-- sidecar-space historical_uuids ordinals (the history-car rule). parent = the
-- DEPARTING parent (moved-from / detaching); extra is NULLable -- a move
-- carries the moved-to parent, a detach NULL (deliberately generic -- reserved
-- for a future op that needs a third id). The `reordered` flag is RETIRED
-- (op-qualifier phase 4, ruled 2026-12-24); the move / detach / delete
-- reorder faces retired in passes 2-4 (user ruling 2026-12-26: base
-- tokens) and the ruling-order TWIN is DROPPED in pass 5 -- the ADMIN log
-- IS the complete parentage record (the gapless renumbering re-derives on
-- replay by re-firing the verb). Rows mint NO history_refs row
-- -- the anchor is a pointer, not a claim; the table sits outside the
-- full-bijection subject set. The ruling family mints ZERO historical_reblades
-- rows under this design (the F5-UNIFIED borrowing is retired).
CREATE TABLE IF NOT EXISTS historical_ruling_admin (
  history_ordinal INTEGER NOT NULL,       -- the anchor; NOT unique (detach fans out)
  parent_uuid_ordinal INTEGER,            -- the DEPARTING parent (moved-from /
                                          -- detaching; NO FK)
  extra_uuid_ordinal INTEGER,             -- move: the moved-to parent; detach:
                                          -- NULL (NO FK; deliberately generic)
);
-- the view convention (user rulings 2026-12-19): `v<Table>` -- the denormalized
-- CHECK/REVIEW surface; the registry references render as uuid strings under
-- the denormalized external keys (parent_id / extra_id / write_id); extra is a
-- LEFT join (a detach's extra is NULL).
CREATE VIEW IF NOT EXISTS vHistorical_ruling_admin AS
SELECT f.history_ordinal, w.uuid AS write_id, p.uuid AS parent_id,
       e.uuid AS extra_id
FROM historical_ruling_admin f
JOIN history h ON h.history_ordinal = f.history_ordinal
JOIN historical_uuids w ON w.uuid_ordinal = h.write_uuid_ordinal
JOIN historical_uuids p ON p.uuid_ordinal = f.parent_uuid_ordinal
LEFT JOIN historical_uuids e ON e.uuid_ordinal = f.extra_uuid_ordinal;

-- The field sweep (2026-12-18, scratch/HISTORY_FIELD_SWEEP.md -- gitignored)
-- found the ONE fourth-bucket gap: `chain_merge.into` (the survivor's
-- uuid). The driver row's value slot carried it pre-stamp (the
-- 2026-12-01 ruling: fold->into slots into the old/new form), but the
-- 2026-12-07 COMPLETE flip overwrote the slots, the merge mints no
-- other carrier (TWIN-EXEMPT; the ruling-order twin never fires --
-- a merge relink only ever tail-appends, 2026-12-20 redesign), and replay needs `into` to
-- re-fire the verb. The fix (user ruling 2026-12-18, option A): a
-- one-payload family row per merge -- the survivor's uuid. The row
-- SET is unchanged (the driver remains the merge's ONLY history row);
-- the controlled-fanning alternative (extra historical_blade_order
-- rows for the appended positions) was rejected: a bunch of extra
-- rows/columns when there is only one actual target. Split is NO
-- LONGER twin-dependent (M4 recording, user ruling 2026-12-25: its
-- new-chain uuid rides historical_split_travel.new_chain_uuid_ordinal).
-- No history_refs mirror; outside the full-bijection
-- subject set.
CREATE TABLE IF NOT EXISTS historical_chain_merges (
  history_ordinal INTEGER PRIMARY KEY REFERENCES history(history_ordinal),
  into_uuid_ordinal INTEGER NOT NULL
);
```

All-scalar, no JSON. No `reason` column: the write IS the why — `op` on the row,
the subject in `history_refs` (main db), joined by `write_id`. One truth, and no
body to drown in.

**The Phase 2 spin-out stamps — REMOVED (historical record).** The Phase-3
condensation (built 2026-12-20) dropped the `field` / `old_val` / `new_val`
value-slot columns and removed the stamp machinery (`_PHASE2_STAMPS` /
`_phase2_stamp` / the stamping block) entirely: every family reached
`[PHASE 2][COMPLETE]` and the slots that carried the stamps are gone, so no
`history` row carries a stamp anymore. The lifecycle below is preserved as a
dated historical record. As each op family was spun out into its own
sidecar family table (Phase 2, ruled 2026-12-05), that op's `history` rows stop
carrying the payload in the value slots: while the op's family table is spun
out but not yet user-confirmed, the rows carry the literal `--->[PHASE 2]` IN
ALL THREE value columns (`field`, `old_val`, `new_val`); when the user
confirms the family table, the stamp flips to `[PHASE 2][COMPLETE]` (a later
pass, one event per family). The `history` columns are NEVER dropped as the
spin-outs land — the stamps exist for the user's eye-level db-viewer review;
the `op` is the visual identity of the row's family; the family tables are
WIDE and new-value-only (the old value is derivable under function replay).
Ops not yet visited keep their real field/old/new (no stamp — the slots are
current there.

**Visit 1** (BUILT + CONFIRMED by the user 2026-12-05): the vambrace ops
(`vambrace / equip`, `vambrace / acquire`, `vambrace / saga`) →
`historical_vambrace_ops`.

**Visit 2** (ruled 2026-12-05; BUILT 2026-12-05, `aadda0b`; CONFIRMED by
the user 2026-12-05): `open_item / put` →
`historical_open_items` (the wide SNAPSHOT shape: the complete post-put
image of the item's content columns - the NINE EXCEPT state ride `historical_freeform`
as verb-aware ordinals since content normalization walk 1, pass 5 (user rulings
2026-12-19 -- NULL stays NULL, NO clear-tracking; the view `vHistorical_open_items`
denormalizes all nine back); the state slot rides `open_item_state_ordinal`
(FK onto the sidecar's own seeded register `historical_open_item_states`)
since normalization pass 1, user rulings 2026-12-19; the double anchor: the
claiming row's `history_ordinal` (the family table's own `history_ordinal`
PK) + the request's `write_uuid_ordinal` as a regular column — walk 2 op 4 -- the write-side column DROPPED, user ruling 2026-12-27, derivable off the anchor's history row); `open_item / delete` mints NO family
row (replay walks the main `history` as the source of truth), and its
single row carries the family stamp (ruled 2026-12-05: a family's
delete token joins the stamping lifecycle - `--->[PHASE 2]` during the
shape work, `[PHASE 2][COMPLETE]` after confirmation - so the open_item
put's and delete's rows both carry `[PHASE 2][COMPLETE]`); the host-side `rulings` ride-alongs carry no family payload - rulings get
their own shape-establishing visit).

**Visit 3** (ruled 2026-12-06; BUILT
2026-12-06, put + delete + rename + detach + attach; move joined as the
visit-3 extension; CONFIRMED by the user 2026-12-06 — the stamp flip
landed in the confirmation pass): `intention / put` AND
`intention / rename` → `historical_intentions` (the wide SNAPSHOT
of the entity's ENTIRE content surface - the name + no_autolink; the
subject uuid is derived from the anchor -- "derived on the JOIN walk"
-- so the table carries no intention_id; the chain_put / chain_split
ride-along mints land there too, the family op; the rename's
post-image -- the new name + the traveling flag -- rides the SAME
table); the name slot is `intention_name_ordinal` since
content normalization walk 1, pass 3 (user rulings 2026-12-19 -- the name
rides `historical_freeform`, NO FK; the view `vHistorical_intentions`
denormalizes back to `intention_name`); `intention / detach` AND `intention / attach` →
`historical_chain_intention_map` (the chain endpoint -- the
NON-subject endpoint; the subject is the intention, ruling 2026-12-06);
`intention / move` → `historical_intention_moves` (the move's TWO
NON-subject endpoints -- the mover + the destination; the subject is
the SOURCE intention; a fresh `to_intention` NAME spawns an
`intention / put` ride-along emitted BEFORE the move rows);
`intention / delete` mints NO family row (the visit-2 precedent) and
its row carries the stamp); the family is confirmed, so all six
tokens' rows carry `[PHASE 2][COMPLETE]`.

**Visit 4** (ruled 2026-12-06;
BUILT 2026-12-06, the chain family's put + delete increment; DELETE
CONFIRMED by the user 2026-12-06, PUT held): `chain / put` AND
`chain / delete` → `historical_chains` (the wide SNAPSHOT of the
post-put name — the `chain / put` sites ride the SAME table: the
fresh birth, the rename's post-image — the old name stays derivable:
walk the prior snapshots, the visit-1 new-value-only ruling (the
orphan-rescue pen birth moved OUT of this table -- user ruling 2026-12-18:
the pen is an intention now, riding `historical_intentions` under op
`intention / put`, seeded no_autolink=1);
`chain / delete` mints NO family row (the visit-2 precedent) and its
row carries the stamp — op + uuid only, the forensic name no longer
riding the row (the name derivable from the last snapshot)). The name slot is `chain_name_ordinal` since content normalization walk 1, pass 4 (user rulings 2026-12-19 -- the name rides `historical_freeform`, NO FK; the view `vHistorical_chains` denormalizes back to `chain_name`).

**Visit 5**
(ruled 2026-12-07; BUILT 2026-12-07): `blade / insert`, `blade / edit`,
`blade / move` → `historical_blades` (the live
blades value-address mirror + the `reordered` flag; EVERY claiming
row gets exactly one family row — "the blade family uses the blade
tables"). (`blade / delete` + `blade / move` LEFT the family — user
rulings 2026-12-26: delete mints NO family row; move's landing rides
`historical_blade_moves`; see below.) The body slot is `blade_body_ordinal` since content
normalization walk 1, pass 2 (user rulings 2026-12-19 -- the body rides
`historical_freeform`, NO FK; the view `vHistorical_blades`
denormalizes back to `blade_body`). The epithet post-image
(`blade_epithet_ordinal` → `historical_epithets`) rides the SAME row
since user ruling 2026-12-28 -- the footprint is unchanged, no new op
token. The twin (historical_blade_order) is SHIFT-GATED as of this
visit: it fires only on genuine rebuilds (an existing blade's slot
position changed) — tail appends / tail deletes / tail landings write
zero order rows (Option B's "a write that changes no order writes
nothing" honored as written; the complete-post-list-per-verb reading had
fanned quadratically). The twin is now RETIRED ENTIRELY (user ruling
2026-12-26 -- the table is DROPPED): chain_split's travel rides
`historical_split_travel` (M4, 2026-12-25); mid-chain inserts' positions ride
`historical_blade_inserts` (2026-12-26); deletes record NOTHING beyond their
claimed row (2026-12-26); moves' landings ride `historical_blade_moves`
(2026-12-26); chain_merge was TWIN-EXEMPT (user ruling 2026-12-07: the
append is intrinsic -- the replay unit is the verb itself, a full automatic
append deterministic from into/fold); split/merge bypass the blade table entirely.

**Stamp state** (all user-worded 2026-12-06): `chain / put`
AND `chain / delete` carry `[PHASE 2][COMPLETE]` (the cascade
functionally verified 15/15; put's earlier hold — the
per-token stamp vs the same-token DEFERRED pen-birth site — resolved:
the pen birth's ruling behavior is recorded; the DEFERRED state ended
when the pen MIGRATED to an intention carrier, ruled + built
2026-12-18).

`chain / split`
carries `[PHASE 2][COMPLETE]` — CONFIRMED by the user 2026-12-06 after
the on-disk verification of the attach-is-intrinsic build (the driver's placeholder field + the new chain's uuid still do not
ride the row's value slots);
`chain / merge` carries `[PHASE 2][COMPLETE]` — CONFIRMED by the user
2026-12-07 after the visit's intent pass settled the row set + the
outgoing re-source ruling (the placeholder field + the fold→survivor
value still do not ride the row's value slots).

The four blade tokens
(`blade / insert`, `blade / edit`, `blade / move`, `blade / delete`)
carry `[PHASE 2][COMPLETE]` — CONFIRMED by the user 2026-12-09 (the flip
landed in the confirmation pass, one event per family).

The two reblade tokens (`reblade / put`, `reblade / delete`) carry
`[PHASE 2][COMPLETE]` — CONFIRMED by the user 2026-12-10 (the flip
landed in the confirmation pass, one event per family).

**Visit 7**
(ruled 2026-12-18; BUILT 2026-12-18, the ruling family — the LAST):
`ruling / put` CONTENT rows → `historical_rulings` (the wide SNAPSHOT:
ruling_name / state / ruling_body — the open_item precedent; the state
slot rides `ruling_state_ordinal` since normalization pass 2, user rulings 2026-12-19;
the name + body slots ride `ruling_name_ordinal` / `ruling_body_ordinal`
(verb-aware `historical_freeform` ordinals, NO FK) since content normalization
walk 1, pass 6, user rulings 2026-12-19); `ruling / delete` mints ZERO family
rows (the visit-2 precedent — replay re-fires by uuid; its twin face is
SHIFT-GATED like move/detach, user ruling 2026-12-20 — a mid-list death fires
a reorder set for the sole parent, a tail death fires nothing [ANNOTATED:
superseded 2026-12-26 — the twin face is RETIRED, pass 4: a death mints the
forensic row and NOTHING else]); the pen birth
rides the intention family (the carrier build, op `intention / put`).

**The ruling
RECORDING REDESIGN (settled + BUILT 2026-12-20 — scratch/RULING_RECORDING_SPEC.md,
the authoritative spec) SUPERSEDED the visit's F5-UNIFIED borrowing of
`historical_reblades`:** the ruling family is RETIRED from that table (zero
ruled-at rows mint there; the visit-7 edge-payload shape — put edge rows /
move's note carrying the old parent / detach's per-parent rows — is gone).
`ruling / put` is CONTENT-ONLY plus the twin's placement face —
`historical_rulings` = 1 when the body (name/state/body) is involved (a fresh
mint always), 0 when the change is parents-only; the twin `historical_ruling_order`
gains a SECOND recording style — one placement row per GAINED parent (the
ruling's slot under it, anchored on the put's own row; supplying an
already-held parent records nothing — user ruling 2026-12-20). `ruling / move` /
`ruling / detach` record in the NEW `historical_ruling_admin` log (parent = the
departing parent; extra = the moved-to parent for a move, NULL for a detach;
reordered per the departing parent) — a move = ONE admin row, a detach = N
(one per popped parent) under its ONE history row (the per-parent fan-out moved
OUT of the history rows); the twin's reorder sets fire ONLY for reordered
departures (the reorder gate — tail-append landings never gap; the
single flag's blade contrast: blades gap on both sides, rulings only leave one;
a `ruling / delete`'s sole parent is the same departure shape — mid-list
gapped, tail silent, user ruling 2026-12-20).
[ANNOTATED: superseded 2026-12-26 — the multi-pass ruling build (passes 1-5,
user ruling 2026-12-26) retired the twin's faces: put's gained-parent
placement rides `historical_ruling_admin` (pass 1); the move / detach /
delete reorder faces are RETIRED — base tokens restored (passes 2-4); the
twin `historical_ruling_order` itself is DROPPED (pass 5). The admin log is
the COMPLETE parentage record; delete mints no admin row.]

Clone = a put (a placement row for the new chain); the split's `move_rulings`
disposition = a `ruling / move` (an admin row, the old parent riding `parent`);
the rescue = a PREEMPTIVE `ruling / put` onto the pen BEFORE any detach is
processed (the put's own history row + placement row; the pen birth still only
on the first-ever orphanage) — the ruling is never parentless at any point.

The four ruling tokens (`ruling / put`, `ruling / move`, `ruling / detach`,
`ruling / delete`) carry `[PHASE 2][COMPLETE]` — CONFIRMED by the user
2026-12-18 after the on-disk review of the emitted stable pair; the recording
redesign re-cut the payloads (the stamps stand). THE FAMILY WALK IS COMPLETE —
every family visited; every op token COMPLETE.

**The three ids and the one-verb law.** A request mints a UUIDv7 `write_id`
(§1.5) and — for every row-modifying event it causes — one `history` row plus
its `history_refs` mirror. The row's `write_rank_ordinal` is its 1-based ordinal within
the request; its `history_ordinal` is the dense global emission sequence.

**One
user-requestable verb = one `history_ordinal`:** a request's rows are the PRIMARY
(the requested verb's own row) plus the RIDE-ALONGS — the request's parameters
that independently describe a discrete, unrelated action (`saga` on `equip`,
`intentions` on `chain_put` / `chain_split`, the host-side `rulings` array on
`chain_put` / `blade_insert` / `open_item` `put`), each ride-along in its own
family `op` under its own entity as its `subject_uuid_ordinal`. EVERYTHING
INHERENT to the verb mints NO row
— replay re-fires the recorded verb and re-derives the consequence (the full
bijection closes: the unclaimed set IS the re-derived set). A request that
modifies no in-scope row mints nothing — a true no-op is not an event.

**The per-verb row sets** (all test-pinned; the row identity / subject /
count claims below are the live shape — mentions of value-slot contents or
`[PHASE 2]` stamps are dated lifecycle records, removed by the 2026-12-20
condensation):

- **`chain_put`** — the primary header row: birth `name` NULL→name on a fresh
  chain, `name` old→new on a rename — plus the RIDE-ALONG intention-entity mints
  (fresh `intentions` entries: `name` NULL→name, `op` `intention / put`, under the
  intention's own uuid). The ride-alongs LEAD the primary (the entity phase
  needs no chain id). Each newly inserted `chain_intention_map` membership ALSO
  mints an `intention / attach` ride-along UNDER THE INTENTION's uuid (the hook,
  ruled + BUILT 2026-12-06; an already-mapped membership mints nothing — the
  no-op check). Emission order: the ride-along puts → the header → the attach
  rows. A plain `chain_put` (no intentions) = 1 row. A no-op put mints
  nothing. Phase 2 visit 4 (ruled + built 2026-12-06, the put + delete
  increment): the header row is SPUN OUT — the value slots carry the
  spin-out stamp (`[PHASE 2][COMPLETE]` — CONFIRMED by the user
  2026-12-06) and the complete POST-PUT name rides 1:1 in
  `historical_chains` as its `chain_name_ordinal` since walk 1 pass 4,
  user rulings 2026-12-19 (the wide SNAPSHOT: the `chain / put` sites —
  the fresh birth, the
  rename's post-image (the old name stays derivable — walk the prior
  snapshots, the visit-1 new-value-only ruling) (the orphan-rescue pen
  birth moved OUT of this table -- user ruling 2026-12-18: the pen is an
  intention now, riding `historical_intentions` under op
  `intention / put`, seeded no_autolink=1). The
  ride-alongs keep their own tokens / families; the `chain_split`
  drivers carry `[PHASE 2][COMPLETE]` (CONFIRMED by the user
  2026-12-06 after the on-disk verification); the `chain_merge`
  drivers carry `[PHASE 2][COMPLETE]` (CONFIRMED by the user 2026-12-07).
- **`chain_split`** — the DRIVER row `(source uuid, 'chain_split', NULL→the new
  chain's uuid, op chain / split)`, minted after the ride-alongs and ANCHORED (it
  anchors the `historical_split_travel` travel rows (M4, user ruling
  2026-12-25 — the split no longer fires `historical_blade_order`; the new
  chain's uuid rides `new_chain_uuid_ordinal`) AND the ruling admin rows below);
  the driver row IS the new chain's BIRTH (the new uuid rides its
  value slot) and carries the new chain's NAME as its family payload — it
  rides `historical_chains` anchored on the driver's history_ordinal (user
  ruling 2026-12-07 — a standard header, no specialized table; the name
  rides as `chain_name_ordinal` since walk 1 pass 4, user rulings
  2026-12-19) — plus the
  RIDE-ALONG mints for the fresh SUPPLIED intentions only
  (inherited strata already exist from write time) and the ruling disposition rows:
  the CLONED rulings (default; one `ruling / put` row each, deterministic order) and
  the `move_rulings` (one `ruling / move` row each, param order; `stay_rulings` mint
  nothing). Recording (revised by user ruling 2026-12-26): a clone's parentage
  face is ONE `historical_ruling_admin` row (gained parent = the new chain, extra
  NULL) anchored on the clone's own `ruling / put / parent` row; a moved ruling
  records ONE `historical_ruling_admin` row (`parent` = the source, `extra` = the
  new chain) on the BASE `ruling / move` token, anchored on the MOVE'S OWN row
  (user ruling 2026-12-26 -- the uniform-shape fix) — the source
  reorder set is RETIRED (the gapless renumbering re-derives on replay). A split
  never cascade-kills a ruling. The map phase
  splits in two (user ruling 2026-12-25, correcting the 2026-12-06 ruling's scope): the INHERITED
  memberships are verb-inherent — the membership duplication is disk-only, like
  `chain_merge`'s map union; NO attach rows, unclaimed, re-derived on
  replay by re-firing the verb; an already-mapped membership is
  INSERT OR IGNORE-deduped on disk as before. The SUPPLIED memberships are
  PARAMETER-DRIVEN — each newly inserted supplied membership mints its
  `intention / attach` ride-along (exactly like chain_put's map phase; a
  supplied intention the source already holds maps at the inherited slot
  and mints nothing).
  Emission: [put ride-alongs] → [driver] → [supplied attach rows] → [ruling rows] (the chain must
  exist before anything can attach -- user ruling 2026-12-25: the driver, the chain's birth record,
  precedes the attaches that reference it).
  UNCLAIMED (verb-inherent, re-derived on replay): the inherited map rows, the
  travels (the moved blades' `chain_id`), and the travelers' new name-refs.
  The header birth is NOT unclaimed — the driver row IS the birth (its NAME
  rides `historical_chains` anchored on the driver's history_ordinal). A
  plain split (no fresh intentions, no rulings) = 1 row; a split of a
  chain WITH members mints NO attach rows for the INHERITED memberships
  (settled at the chain visit, 2026-12-06; scope corrected 2026-12-25: the
  SUPPLIED memberships mint).
- **`chain_merge`** — EXACTLY ONE row: the DRIVER `(the fold/dissolving chain,
  'chain_merge', NULL→the survivor's uuid, op chain / merge)`, minted first;
  it claims the dissolved header. TWIN-EXEMPT (user ruling 2026-12-07): the
  append is intrinsic behavior — the replay unit is the verb itself, a full
  automatic append deterministic from the recorded into/fold parameters, so
  the merge writes NO `historical_blade_order` rows (supersedes the as-is
  did_ids-conditional survivor snapshot). The driver's `into` parameter rides
  a ONE-PAYLOAD FAMILY row in `historical_chain_merges` (`into_uuid` = the
  survivor's uuid, user ruling 2026-12-18): the field sweep
  (scratch/HISTORY_FIELD_SWEEP.md) found the pre-stamp value-slot carrier for
  `into` had died with the 2026-12-07 COMPLETE flip and no unconditional
  carrier remained (twin-exempt + the conditional ruling-order twin), while
  replay still needs `into` to re-fire the verb — the row SET is unchanged,
  the driver remains the merge's ONLY history row. UNCLAIMED: the travels, the map
  union (inserts under the survivor, deaths under the fold), the reblade
  moves — incoming links (aimed at the fold) retarget onto the survivor AND
  the fold's OUTGOING reblades are re-sourced onto the survivor (user ruling
  2026-12-07: "Otherwise it's not actually a merge" — the incoming treatment
  mirrored outward; clash-dedupe both ways: a pair already present under the
  survivor keeps it, the remove half only; old link dies, new link born —
  both disk-only), and the epithet dedupe manglings (a consequence of the
  collision state — user ruling 2026-12-28; replay re-fires the merge and
  re-derives). An empty-fold merge is still exactly 1 row —
  timeline-visible.
- **`chain_delete`** — one forensic row; Phase 2 visit 4 (ruled + built
  2026-12-06): the row is STAMPED (ruled 2026-12-05, the visit-2 #5
  precedent: a family's delete token joins the stamping lifecycle) —
  the value slots carry `[PHASE 2][COMPLETE]` (CONFIRMED by the user
  2026-12-06; the cascade functionally verified 15/15), op +
  uuid only; the forensic name no longer rides the row; ZERO family
  rows (replay walks the main `history` as the source of truth — the
  delete re-fired by uuid, the name derivable from the last
  `historical_chains` snapshot); the cascade (blades, membership
  rows, outgoing reblades) mints nothing — incoming reblades are
  preserved + reported.
- **`blade_insert`** — the blade row (STAMPED, visit 5) + its
  `historical_blades` family row (chain_uuid_ordinal, blade_uuid_ordinal, the new text —
  as its `blade_body_ordinal` since walk 1 pass 2, user rulings
  2026-12-19 — `reordered`; the epithet post-image `blade_epithet_ordinal`
  rides the same row since user ruling 2026-12-28, NULL = absent —
  footprint unchanged, no new token); the autolink `name-ref` mints mint nothing — replay re-fires
  the blade write and re-derives them. The twin does NOT fire for the insert
  (user ruling 2026-12-26 — retired): a mid-chain insert's position argument
  rides `historical_blade_inserts` (ONE row, `insert_at_index` verbatim); a
  tail append writes ZERO recording rows (the shift gate, ruled 2026-12-07).
- **`blade_edit`** — the blade row (STAMPED) + the family row (the
  post-text — as its `blade_body_ordinal` —, `reordered` always 0 — "nothing changes except text value";
  an epithet change rides the same row as the `blade_epithet_ordinal`
  post-image — user ruling 2026-12-28);
  a STATE-CHANGING identical-text edit (stale-ref reconciliation only)
  claims its row in the O1 shape AND its family row. The autolink mints +
  stale removals mint nothing. No order axis: the twin never fires.
- **`blade_move`** — one row (the BASE token `blade / move` -- user
  ruling 2026-12-26: every move writes the SAME footprint, so the
  qualified pair is dead under the shape rule) + ONE
  `historical_blade_moves` row (the DESTINATION chain + the RESOLVED
  landing index -- omitted index = tail). NO family row (move LEFT
  `historical_blades` -- the text stands in the blade's own insert/edit
  rows); the twin is dropped. A cross-chain travel whose epithet
  collides in the destination auto-dedupes live (user ruling
  2026-12-28) — a consequence of the collision state, unclaimed: replay
  re-fires the move and re-derives. A same-chain move to the blade's current
  position is a TRUE NO-OP: zero rows, no `updated` bump. The live side
  still reorders gapless per side on genuine shifts (the shift gate
  survives as LIVE-side behavior).
- **`blade_delete`** — the CLAIMED ROW ALONE (user ruling 2026-12-26:
  delete records NOTHING beyond it — the BASE token `blade / delete`, no
  family row, no twin; the dying text stands in the blade's own
  insert/edit rows). The replay contract is fully carried by the
  identity row (subject = the blade) + the verb's mechanics: the chain
  resolves from the blade, the gapless shift re-derives (the live side
  still reorders on a mid-chain death; the recording is silent on both
  legs). The cascade (outgoing reblades) mints nothing.
- **`reblade_put` / `reblade_delete`** — first-class rows, stamped (visit 6,
  ruled + built 2026-12-09): the row carries op + uuid (the src) only; the
  family row in `historical_reblades` carries the payload -- the kind (the
  field, moved off the row; since Phase 3 normalization step 2 the payload IS
  `reblade_kind_ordinal` -- the capture feeds the ordinal it wrote live) , dst_uuid_ordinal (the non-subject endpoint: add = the
  born endpoint, remove = the dead endpoint -- replay re-fires by the
  (src, dst, kind) triple; the edge has no single-uuid identity, so the
  family row is load-bearing), and the reclaimed note -- stored as
  `note_ordinal` since content normalization walk 1, pass 1 (user rulings
  2026-12-19): the note TEXT rides `historical_freeform` (PK0: cleared =
  0, absent = NULL; NO FK -- the history-car rule); add carries the note
  as given; remove's note stays NULL (`note_ordinal` NULL), ruled
  2026-12-09 -- replay doesn't care, and caching the live note onto an
  otherwise straightforward delete would make it care). `reblade_put` is idempotent on `(src, dst, kind)` — an
  existing edge is RETURNED with its note untouched -- unless the note
  itself changed: CREATE-OR-UPDATE (ruled 2026-12-09), a re-add with a
  DIFFERENT note updates the live row (the note is presence-masked --
  omit = unchanged, explicit null clears) -> ONE O1-style claim
  (field=kind, old==new) + the family row's POST-IMAGE (the kind ordinal, dst, the
  new note as its freeform ordinal); an identical re-add is a true no-op (ZERO rows). The
  cascades (delete/dissolve outgoing sweeps, merge retarget pairs) ride
  the verb.
- **`open_item` `put`** — one row per MODIFIED `open_items` row. A no-op put mints nothing. Phase 2 visit 2 (ruled + built 2026-12-05, `aadda0b`; confirmed 2026-12-05):
  the put's row is SPUN OUT - the value slots carry the spin-out stamp (now
  `[PHASE 2][COMPLETE]`) and the complete post-put image of the item's
  content columns rides 1:1 in `historical_open_items` -- the nine EXCEPT
  state as verb-aware `historical_freeform` ordinals since content
  normalization walk 1, pass 5 (user rulings 2026-12-19; NULL stays NULL,
  NO clear-tracking), the state slot on its seeded register since pass 1 --
  the view `vHistorical_open_items` denormalizes back (the double anchor:
  the claiming row's `history_ordinal` (the family table's own `history_ordinal` PK) + the request's `write_uuid_ordinal`
  as a regular column — walk 2 op 4 -- the write-side column DROPPED, user ruling 2026-12-27, derivable off the anchor's history row).
  **`open_item` `delete`** — one
  row, STAMPED like the put's (ruled 2026-12-05: a family's delete
  token joins the stamping lifecycle - the value slots carry the stamp,
  not the forensic value); ZERO family rows (replay walks the main
  `history` as the source of truth - the stamped row is the record);
  the cascade mints nothing.
- **`intention` `put`** — the entity row: a fresh mint `name` NULL→name; an
  existing entity whose refining variables change claims one row (`name`
  old == new). A no-op upsert mints nothing. **`rename`** — the `name` row
  (old→new); a rename onto the own name is a zero-event write. **`detach`** —
  ONE row UNDER THE INTENTION (the subject — ruling 2026-12-06; field
  `intention`, the chain's name→NULL, `op` `intention / detach`); the
  intention entity itself mints nothing; a no-op detach is zero-event.
  **`move`** — per moved chain, ONE row UNDER THE SOURCE intention (the
  subject — the membership being popped; the value slots carry the
  visit-3 stamp; the two NON-subject endpoints — the mover + the
  destination — ride `historical_intention_moves`); `chain` = a single
  chain id-or-name OR an array (a batch of N chains = N rows under ONE
  `write_id`, `write_rank_ordinal` spanning them — the one-verb ruling's
  exception: the parameters describe discrete per-chain actions); a
  fresh `to_intention` NAME spawns an `intention / put` ride-along
  emitted BEFORE the move rows; `to` == `from` is a true no-op
  (`moved: 0`); a chain NOT under the source deflects `not_found`
  ATOMICALLY (one bad chain fails the whole batched call); a chain
  ALREADY under the destination is a non-blocking dedupe (the move row
  still mints). **`delete`** — one forensic row (`name` v→NULL,
  `op` `intention / delete`); rejected `not_empty` while member chains exist OR ruling parents exist
  (user ruling 2026-12-18 — intentions are valid ruling carriers; the
  cascade trigger set stays EXACTLY the three delete verbs).
- **`equip`** — the birth frame: the birth event `(key, op vambrace / equip)`
  + the saga event `(key, op vambrace / saga)` ONLY when a saga is supplied —
  one `write_id`, per-event `write_rank_ordinal`; one genesis row. Phase 2 visit 1
  (ruled 2026-12-05): both rows are SPUN OUT — the value slots carry the
  spin-out stamp and the payload rides 1:1 in `historical_vambrace_ops`
  (the equip row: `source_uuid` = the own key; the saga row: `saga` = the
  value). PLUS the seed set (user ruling 2026-12-24; the pen is NOT a
  seed -- user ruling 2026-12-25): the 9 seeded intentions -- the
  backbone terms (plain names, alphabetical, each `no_autolink=1`) --
  each ride this write as its OWN `intention / put` event (§5 item 2 —
  BUILT): the ranks continue after the birth/saga events; the family
  rows ride `historical_intentions`.
- **`acquire`** — the birth event ONLY (`op` `vambrace / acquire`) + the genesis row
  (`detail` = the source path) + the `historical_vambrace_ops` family row
  (Phase 2 visit 1: the value slots carry the spin-out stamp; `source_uuid`
  = the SOURCE vambrace's uuid — the mythos payload carries the exported
  key). PLUS the seed-guarantee pass (user ruling 2026-12-24, same
  spanning tx): the seeded registers are completed with INSERT OR IGNORE
  (the op vocabulary EXCLUDED — history is not transported) and the
  backbone intentions go through the normal put path (create-if-absent /
  no-op-if-flagged / flip-on-collision — the uuid preserved verbatim).
  No per-entity import rows, no saga row: the
  export already exists and the import itself is a new timeline — nothing
  changed in the acquired vambrace, so nothing is recorded beyond the birth.
  The source's own timeline is NOT imported (the mythos carries no history
  layer — provenance of the source file); subsequent rows read their `old_val`
  from the imported state.
- **`saga`** — set/change = one row under the vambrace's own key (`op`
  `vambrace / saga`; Phase 2 visit 1: the value slots carry the spin-out
  stamp and the value rides 1:1 in `historical_vambrace_ops` — new-value-
  only, so the old value is derivable under function replay); a label
  equal to the current value is a ZERO-EVENT write (the `write_id` is minted
  but unrecorded); a label omitted is a READ, not a write. A saga can never be
  cleared (`null` / `""` rejects `validation_failed` before the connection).
- **`register_autoexport` / `deregister_autoexport`** — NO timeline event
  (ruled 2026-12-04: out of history tracking — not relevant to rebuilding
  a vambrace, and a replay would harm the user-facing tracking of desired
  exports): an EMPTY write — the `write_id` is minted but unrecorded (no
  sidecar `history` row, no `history_refs` row, no timeline entry); the
  `autoexport_registers` row is the record. A same-path format/fidelity
  replace, a sig-gated re-export, and `furnish` (one-shot) likewise mint
  nothing.
- **`ruling`** (the 22nd tool, §3.22) — **`put`**: a fresh mint = ONE primary
  row (`op` `ruling / put`); a row-changing update (a content column OR a
  gained parent) = ONE row; a no-op = ZERO rows.
  Recording (redesign 2026-12-20 — scratch/RULING_RECORDING_SPEC.md; revised
  by user ruling 2026-12-26): a put is CONTENT-ONLY plus the parentage face —
  `historical_rulings` = 1 when the body (name/state/body) is involved (fresh
  mint always; body-changing update; host-side ride-along), 0 for a
  parents-only change; `historical_ruling_admin` carries ONE row per GAINED
  parent (extra NULL -- the detach shape, anchored on the put's own row;
  re-supplying an already-held parent records nothing — user ruling 2026-12-20;
  the twin's placement face is RETIRED -- the slot pos is dead, tail-only
  seating is derivable). **`move`**:
  ONE row (`op` `ruling / move` — BASE token, passes 2-4, user ruling 2026-12-26:
  every move writes the SAME footprint); recording = ONE
  `historical_ruling_admin` row (`parent` = moved-from, `extra` = moved-to) and
  NOTHING else — the reorder face is RETIRED (the departed parent's gapless
  renumbering re-derives on replay by re-firing the verb; the moved-to parent
  is always a tail append).
  **`detach`**: ONE history row (the per-parent fan-out moved OUT — 2026-12-20;
  BASE token, passes 2-4) + N `historical_ruling_admin` rows (one per popped
  parent: `parent` = popped, `extra` NULL) and NOTHING else — the reorder face
  is RETIRED (each popped parent's gapless renumbering re-derives on replay by
  re-firing the verb); when the orphan rescue fires it leads the detach —
  a PREEMPTIVE `ruling / put` onto the pen (its OWN history row + an admin
  row for the pen's gain; the pen's birth row `intention / put` only on the
  first-ever orphanage; seeded no_autolink=1 — the pen is an intention
  carrier, user ruling 2026-12-18) — the ruling is never parentless at any point.
  **`delete`**:
  ONE forensic row (`name` v→NULL, `op` `ruling / delete` — BASE token, pass 4,
  user ruling 2026-12-26: every death writes the SAME footprint) under `force1`
  with exactly one live parent — the sole death gate; the default refusal mints
  nothing. Identity-only and NOTHING else: no family row, no twin row, no admin
  row. The sole slot drops on the LIVE side (the gapless renumbering re-derives
  on replay by re-firing the delete — the reorder set is RETIRED).
  The host-side `rulings` array on `chain_put` / `blade_insert` / `open_item` put
  rides as `ruling / put` ride-alongs FOLLOWING the host's primary row (array
  order); a FRESH edge's parentage face is ONE admin row (the gained
  parent = the host, extra NULL) -- the uniform-shape fix (user ruling
  2026-12-27) gives the unchanged entry + fresh-edge case its OWN row
  (`ruling / put / parent`); the block-anchor fallback is gone. UNCLAIMED: the `ruled-at` parent edges (disk-only — replay
  re-fires the ruling verb), the cascade-killed ruling deaths (the three delete
  verbs), and the `chain_merge`'s ruling relink (tail-append — twin-exempt).
  The split's dispositions ride their own verbs: clone = `ruling / put` (an
  admin row for the new chain's gain, anchored on the clone's own row),
  `move_rulings` = `ruling / move` (BASE token; an admin row: `parent` = the
  source chain, `extra` = the new chain; driver-anchored — the source reorder
  set is RETIRED, user ruling 2026-12-26).
  **Subject model** (user ruling 2026-12-18): the history row's subject (the
  `subject_uuid_ordinal` column + the `history_refs` mirror) is ALWAYS THE RULING for
  every ruling-verb row — content AND edge alike; the edge's own live subject is the
  PARENT (src; direction parent→ruling). Phase 2 visit 7 (ruled + BUILT
  2026-12-18): all four tokens' rows carry the `[PHASE 2][COMPLETE]` stamp
  (CONFIRMED by the user 2026-12-18); the stamps STAND under the 2026-12-20
  recording redesign, which re-cut the payloads: `historical_rulings` = the
  complete post-put body image (state slot on `ruling_state_ordinal`; name +
  body slots on `ruling_name_ordinal` / `ruling_body_ordinal` — verb-aware
  `historical_freeform` ordinals, NO FK); the edge ops record in
  `historical_ruling_admin` (the twin's reorder sets RETIRED — passes 2-4,
  user ruling 2026-12-26; the F5-UNIFIED `historical_reblades` borrowing is
  RETIRED — the family mints ZERO rows there); `ruling / delete` mints ZERO
  family rows (the visit-2 precedent — the stamped forensic row carries op +
  uuid only, replay re-fires by uuid; its twin face is RETIRED — user ruling
  2026-12-26).
- **Nothing mints** — the machine columns (`created` / `updated`, ids), the
  live `blade_order` / `ruling_order` tables (their post-verb truth is the
  recording tables, not event rows: the blade-order twin is DROPPED -- user
  ruling 2026-12-26 -- moves' landings ride `historical_blade_moves`,
  mid-chain inserts' positions ride `historical_blade_inserts`; the
  ruling-order twin is DROPPED -- user ruling 2026-12-26 (pass 5) --
  parentage events ride `historical_ruling_admin`), the
  intention-map rows (`chain_merge`'s map union only — chain_put/split
  map inserts mint their `intention / attach` ride-alongs), the `ruled-at`
  parent edges (replay re-fires the ruling verb),
  every verb-inherent cascade
  (delete / dissolve consequences — re-derived on replay from verb + subject +
  state), failed / deflected writes (the deflected cache mints no timeline row
  and occupies no `write_id` — its own space is the record, §3.20), and no-op
  writes (a true no-op mints nothing — "if the disk hasn't changed then
  there's literally nothing to record").

**`historical_blade_order` — RETIRED AND DROPPED (user ruling 2026-12-26).**
The blade-order twin (user-penned DDL 2026-12-01) recorded the complete
post-verb slot lists of every chain whose order a verb changed. The recording
arc that emptied it, in order: `chain_split`'s travel rode
`historical_split_travel` (M4, 2026-12-25); mid-chain `blade_insert`'s
position rode `historical_blade_inserts` (2026-12-26); `blade_delete`
records NOTHING beyond its claimed row (2026-12-26); `blade_move`'s landing
rode `historical_blade_moves` (2026-12-26 -- the last writer). With no
writers left, the table is DROPPED (with its view). The shift gate (visit 5,
2026-12-07) survives as LIVE-side behavior: the gapless rebuild still fires
on genuine shifts -- the RECORDING is now the argument tables. The
ruling-order twin (`historical_ruling_order`) is a separate axis, ALSO
RETIRED AND DROPPED (pass 5, user ruling 2026-12-26 -- retired by the
multi-pass ruling build; see its own section below). Old-shape sidecars keep
the dead tables (CREATE IF NOT EXISTS never drops;
per the no-installed-base ruling the fix is direct -- re-equip/rewrite).

**`historical_blade_moves` — the move-landing family (user ruling
2026-12-26).** A `blade_move` records ONE row per real move — the
destination chain + the RESOLVED landing index (`move_at_index`; omitted
index = tail -- the verb resolves it pre-branch). The blade rides the
anchor row's subject (the family subject principle); the source chain
re-derives from the live data at replay. Columns: `history_ordinal`
(PK + FK onto the history row -- the 1:1 table is self-describing, the
`historical_blade_inserts` precedent),
`dst_chain_uuid_ordinal` (sidecar-space registry ordinal),
`move_at_index`. The BASE token `blade / move` never varies its footprint
(every move writes exactly one row; the J1 true no-op writes nothing at
all). Rows mint NO `history_refs` mirror. The view
`vHistorical_blade_moves` renders `dst_chain_id` + the anchor's subject
(the blade) as uuid strings + the index as-is. Direct lookup: `SELECT … FROM historical_blade_moves f JOIN history h ON
 h.history_ordinal = f.history_ordinal WHERE h.write_uuid_ordinal = W` (the request's
 write anchor rides the anchor history row -- the table's own `write_uuid_ordinal`
 column DROPPED, user ruling 2026-12-27).
Replay: re-fire the verb with the recorded dst + index -- both gaps
re-derive (the source's close-ranks are mechanical).

**`historical_split_travel` — the M4 split-travel recording (user ruling
2026-12-25).** `chain_split` is the ONE order-changing verb that does NOT write
`historical_blade_order` — its as-is twin firing is RETIRED. The travel list
(which blades moved, in the `blades[]` argument order) is the split's ONLY
non-derivable datum: the source's post-state re-derives on replay by re-firing
the verb, and the new chain's order IS the argument order. It records ONE row
per MOVED blade — `history_ordinal` (anchored on the split's DRIVER row),
`new_chain_uuid_ordinal` (the minted chain — the datum the
old twin-dependency note flagged, now carried here), `blade_uuid_ordinal`, and
`travel_rank_ordinal` (1-BASED, the blade's rank within the travel — the
`write_rank_ordinal` precedent; the live `blade_pos` is 0-based, travel_rank -
1). Same log philosophy as the twins: no PK / index / constraint ceremony, rows
mint NO `history_refs` (the anchor is a pointer, not a claim), append-only. The
view `vHistorical_split_travel` renders `travel_rank_ordinal` AS `travel_rank`
(a dense rank, not a registry reference — it denormalizes to nothing). Direct
lookup: `SELECT … FROM historical_split_travel WHERE new_chain_uuid_ordinal = C
ORDER BY travel_rank_ordinal` (the request's write anchor rides the
 anchor history row -- the table's own `write_uuid_ordinal` column DROPPED,
 user ruling 2026-12-27).

**`historical_blade_inserts` — the mid-chain-insert argument family (user ruling
2026-12-26).** A mid-chain `blade_insert` is the ONE order-changing blade verb
whose as-is twin firing is RETIRED: the insert position argument is its ONLY
non-derivable datum (the shift cascade and the post-state re-derive on replay
by re-firing the verb against the replayed pre-state). It records ONE row per
`blade / insert / reordered` event — `history_ordinal` (PK + FK onto the
history row: the 1:1 table is self-describing, the `historical_blades`
precedent), and `insert_at_index` (the argument VERBATIM
as passed — 0-based, pre-state position, the verb parameter's own name). The
chain/blade endpoints are NOT repeated: they JOIN off the `historical_blades`
family row at the same `history_ordinal` (the family subject principle — the
anchor row carries the subject). The tail append (`blade / insert / simple`)
writes NOTHING here. Rows mint NO `history_refs` (the anchor is a pointer, not
a claim). The view `vHistorical_blade_inserts` renders the family row's
endpoints as uuid strings (`chain_id` / `blade_id`) + `insert_at_index` as-is
(an argument value, not a registry reference — it denormalizes to nothing).
Direct lookup: `SELECT … FROM historical_blade_inserts f JOIN history h ON
 f.history_ordinal = h.history_ordinal WHERE h.write_uuid_ordinal = W` (the request's
 write anchor rides the anchor history row -- the table's own `write_uuid_ordinal`
 column DROPPED, user ruling 2026-12-27). Replay: re-fire the verb with the recorded index —
the cascade re-derives identically (replay doesn't happen in a vacuum).

**`historical_ruling_order` — RETIRED AND DROPPED (user ruling 2026-12-26,
pass 5).** The fourth ordering axis's twin of the blade-order log; it carried
TWO recording styles (ruling recording redesign, 2026-12-20 —
scratch/RULING_RECORDING_SPEC.md), and the multi-pass ruling build retired
both faces: put's gained-parent face rides `historical_ruling_admin` (pass 1 —
ONE row per gained parent, extra NULL, anchored on the put's OWN row: a
standalone / ride-along / clone row, or the rescue's preemptive put; the slot
pos is dead — tail-only seating, rulings have no list-insertion mechanics by
design); the move / detach / delete reorder sets are RETIRED (passes 2-4 —
base tokens; the recording is the admin row / claimed row + the verb's
mechanics, the gapless renumbering re-deriving on replay by re-firing the
verb). Zero writers remained — the table and its view `vHistorical_ruling_order`
are DROPPED. Old-shape sidecars keep the dead table (CREATE IF NOT EXISTS never
drops; per the no-installed-base ruling the fix is direct). The companion
parentage-event log is `historical_ruling_admin` (the DDL above) — now the
COMPLETE parentage record: put (gained parent, extra NULL) / move (moved-from,
moved-to) / detach (popped, extra NULL); `ruling / delete` mints NO admin row.

The LIVE `ruling_order` is UNAFFECTED (the fourth ordering axis lives on the
live side). It has no FK (the parent is polymorphic — chain / blade / open item /
intention): the three delete verbs sweep a dying parent's slots explicitly
(intention delete GATES on ruling parents — user ruling 2026-12-18 — so it
never sweeps) (§3.22).

**Retention.** `history` rows never cascade with the entity: they survive
`chain_delete`, `blade_delete`, and `chain_merge` dissolution. `history_refs`
rows never cascade either — the 1:1 mirror is the permanent event index of the
FULL timeline, kept in the main db for join locality; a rewind (deferred)
rewrites entity tables only, never refs, and cuts at `write_id` boundaries.
The contract's promise that a dissolved header is recoverable via history
stands on this.

```json
{
  "name": "history",
     "description": "Event history for a UUID — the identity rows of the write timeline: which op touched which subject, in which request, when. Returns {genesis, history, trace}: genesis = the vambrace's sidecar birth-frame index as an ordered array (empty when no birth frame), each entry carrying kind, detail, history_id, created; history = limit-governed event rows (default 20), each self-describing (op, write_id, write_index, history_id, created) — identity-only since the Phase-3 condensation dropped the value slots — no join, no body; trace = every request touching the UUID via history_refs, each deepened with that request's event rows (the identity rows across every uuid the request touched) — the write is the why, one truth, same time window as the history page when it exists, else default 20. Carries no live state (current state is get's job); no include_live. The read-surface keys (count / emit_path / emit_format) apply — the section after this one.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "id": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$" },
      "limit": { "type": "integer", "minimum": 1, "description": "Default 20." },
      "count": { "type": "boolean", "description": "Optional. When present, the response is {count, total} instead of {genesis, history, trace}: count = history rows in the window (the genesis frames are never counted), total = unwindowed. Read-surface keys — the section after this one." },
      "emit_path": { "type": "string", "minLength": 1, "description": "Optional. Emit the result set to this file instead of returning it (parent directory must exist; atomic temp + os.replace); read-only against the armory — no timeline row, no signature, no register, no vambrace mutation. Not with count. Read-surface keys — the section after this one." },
      "emit_format": { "type": "string", "enum": ["json", "ndjson"], "description": "With emit_path: json | ndjson only (md/csv stay with furnish stack renders); the emitted file is the bare payload — no envelope, no exported_at. Read-surface keys — the section after this one." }
    },
    "required": ["vambrace", "id"]
  }
}
```

**Response shape** — `{genesis, history, trace}`:

- `genesis` — the sidecar's birth-frame index as an **ordered array** (empty
  when no birth frame): each frame `kind`, `detail`, `history_id`, `created`.
  Present even for dissolved entities; frames are never counted by `count` /
  `total`.
- `history` — the limit-governed page of event rows (default 20; `limit` as in
  the schema): `op`, `write_id`, `write_index`, `history_id`, `created` —
  IDENTITY-ONLY since the Phase-3 condensation (2026-12-20) dropped the value
  slots. The row is the record — no join, no body duplication.
- `trace` — the full trace: every REQUEST touching the UUID via
  `history_refs` — `write_id`, `ops`, `created` — each deepened with that
  request's `history` rows (the identity rows across every uuid the request
  touched). Same time window as the history page when history rows exist; else
  default 20, as before.

**Response keys vs storage columns.** The API contract is KEPT: the `history` verb still renders the `write_index` / `history_id` keys and the genesis frames' `history_id`, `list`'s log space still renders and filters on the entity's `uuid` key (the `uuid` filter key stays) — the Stage 1 naming pass (user directive 2026-12-18) renamed only the `history` / `history_refs` STORAGE columns (`history_ordinal` / `write_ordinal` / `subject_uuid`); the SQL reads through aliases (e.g. `r.write_ordinal AS write_index`), so the response shapes are unchanged.

Stage 1b (same day, user directive) extended the rename to every OTHER column that directly corresponds to `history.history_ordinal` and shares its exact name — the ten family tables' own PK columns, the two order twins' anchor columns, and `genesis.history_ordinal` — while the response keys stay: the genesis frames' `history_id` key and the history rows' `history_id` key render through `history_ordinal AS history_id` aliases.

Stage 2 (same day, user
ruling 2026-12-18 — the ordinals stage, under the governing convention "ids that
are uuid-based can retain the '<thing>_id' moniker. The rare ids that are
digit-based will be `<thing>_ordinal`.") renamed the ONE remaining digit-based
ID column: `deflected_writes.id` → `deflected_write_ordinal` (AUTOINCREMENT kept,
column stays first). The deflected-row renderer maps the column BACK to the `id`
response key (the bare records under `list` space `deflected_write` and the clear
response), and the `deflected_write` tool's `id` parameter is unchanged — its `id` key genuinely stays (the API pass, built 2026-12-20, ruled deflected writes OUT of its scope; §3.20).

Entity-PK stage (same day, user rulings 2026-12-18, under the same governing convention + the incremental directive -- one rename per checkpointed commit, each gated by the full suite + stress seeds): the five entity tables' UUIDv7 PK columns were renamed to their `<thing>_id` monikers -- `open_items.open_item_id`, `rulings.ruling_id`, `chain_intentions.intention_id`, `chain_blades.blade_id`, `chain_headers.chain_id`. The API surface is UNCHANGED: the render boundaries keep the `id` response key (the `_oi_render` / `_ruling_response` / `_intention_rec` / snapshot remaps, the autolink-registry + autoexport-stack `AS id` aliases, the get/list/search idcol maps), the tool parameters stay `id`, the error text stays. The FK/slot columns that already carried the names (`chain_blades.chain_id`, `chain_intention_map.intention_id`, `blade_order.blade_id`, `ruling_order.ruling_id`) kept theirs; after the hub rename `chain_headers.chain_id` (PK) shares its name with those FK/slot columns -- the joining SQL is alias-qualified. [EXECUTED 2026-12-20 — the API pass RAN; the closing API-pass clause below records the live shape.]

POS family (same day, user ruling 2026-12-18 -- "change blade_order.pos to blade_order.blade_pos / change rulings.pos to rulings.ruling_pos / apply to both dbs" -- partially revising the companion ruling "pos can stay as-is" for the COLUMN NAMES): the two ordering tables' duplicate `pos` columns were disambiguated per table -- `blade_order.pos` -> `blade_pos`, `ruling_order.pos` -> `ruling_pos`, in BOTH dbs (main + the sidecar twins `historical_blade_order` / `historical_ruling_order`). The response keys stay `pos`: the blade-side render boundaries alias `blade_pos AS pos` (the chain composite, the autoexport stack signature, the mythos codec); the ruling side renders no pos at all (`ruling_order` is absent from mythos + autoexport). [EXECUTED 2026-12-20 — see the closing API-pass clause below.]

Table renames (same day, user ruling 2026-12-18 -- "Let's adjust the table names. 1) chain_blades = blades 2) chain_headers = chains 3) chain_intentions = intentions / apply to both dbs"): the three entity tables were renamed to their space/stack vocabulary -- `chain_headers` -> `chains`, `chain_blades` -> `blades`, `chain_intentions` -> `intentions` -- with the sidecar twins: `historical_chain_headers` -> `historical_chains`, `historical_chain_blades` -> `historical_blades`, `historical_chain_intentions` -> `historical_intentions`. The mythos SPACES already carried these names -- the rename aligns the TABLES with the existing space/stack vocabulary; no file-format or space-key change. The FK clauses retargeted (blades.chain_id / chain_intention_map.chain_id / blade_order.chain_id -> REFERENCES chains(chain_id); chain_intention_map.intention_id -> REFERENCES intentions(intention_id)); `chain_intention_map` / `historical_chain_intention_map` / `historical_chain_merges` keep their names (not on the ruling's list). Checkpoints `9f0a48b` / `66b6aa6` / `61c3fad`; the API surface is UNCHANGED (the response keys / params stay; the API pass ran 2026-12-20 — see the closing clause below).

NAME FAMILY (same day, user rulings 2026-12-18 -- "chains.name = chain_name / intentions.name = intention_name / open_item_states.name = open_item_state / open_items.name = open_item_name / ruling_states.name = ruling_state / rulings.name = ruling_name"): the six generic `name` columns were disambiguated per table -- the four entity tables' name columns to their `<thing>_name` monikers and the two state registers' PK columns to `open_item_state` / `ruling_state`, the FK clauses retargeted (`open_items.state REFERENCES open_item_states(open_item_state)`, `rulings.state REFERENCES ruling_states(ruling_state)`). STANDING RULE (user ruling 2026-12-18, verbatim): "unless explicitly mentioned for whatever reason, the column renames apply to their live AND historical tables." -- the four twins (`historical_chains` / `historical_intentions` / `historical_open_items` / `historical_rulings`) renamed with their live tables; this generalizes the Stage 1b surface-first rule for all future renames. Checkpoints `e1eada9` / `6fcdac4` / `74e7a36` / `674b73c`. The API surface is UNCHANGED: response keys stay `name` / `state` -- the render-boundary remaps (`_oi_render` / `_ruling_response` / `_intention_rec` / the snapshot remaps) and the select / registry / autoexport `AS` aliases carry them; `deflected_writes` is OFF-LIMITS until its own pass (user ruling 2026-12-18). [EXECUTED 2026-12-20 — see the closing API-pass clause below.]

BODY FAMILY (same day, user rulings 2026-12-18 -- "blades.text = blade_body / open_items.text = open_item_body / rulings.body = ruling_body"): the three generic content columns were disambiguated per table -- `blades.text` -> `blade_body`, `open_items.text` -> `open_item_body`, `rulings.body` -> `ruling_body` -- in BOTH dbs under the STANDING RULE. The `historical_blades` twin's column was `blade_text`, an exact-NAME mismatch that surfaced the surface-first question; the user verified and ruled: "I believe blade_text was an early disambiguation that we're resolving now. Double check that it does in fact mirror the current blades.text field. If so, then blade_body would be the appropriate rename." -- VERIFIED: the three family captures (`_h_blade_insert` / `_h_blade_edit` / `_h_blade_delete`) feed the twin the blade's text value; the twin renamed `blade_body`. Checkpoints `3d5cab1` / `51de42c` / `6e21b22`, each gated by the full suite + stress seeds 999 / 862065475. The API surface is UNCHANGED: response keys stay `text` / `body` -- the render-boundary remaps (`_oi_render` / `_ruling_response` / the snapshot remaps) and the select `AS` aliases carry them; the tool parameters stay `text=` / `body=`; the `_rev` field token `text` (history vocabulary) stays. `created` / `updated` are ruled OUT of the naming pass (row-local timestamps); `reblade_kinds.kind` + `reblades.kind` stay NOT on the list [ANNOTATED: superseded as of Phase 3 NORMALIZATION step 2 (same day, user rulings 2026-12-18) -- the kind x2 renames landed as the normalization's indexed-value reference, not a naming-pass rename: `reblade_kinds.kind` -> `reblade_kind`, `reblades.kind` -> `reblade_kind_ordinal` (FK to the register's ordinal), + the self-contained sidecar register `historical_reblade_kinds` -- see the §2 normalization note; the API / response vocabulary stays `kind` on values]; `deflected_writes` remains OFF-LIMITS until its own pass. [EXECUTED 2026-12-20 — see the closing API-pass clause below.]

PASS 0 (user rulings 2026-12-19): the `v<Table>` VIEW convention (the home this paragraph is pointed at by the §2 Pass 0 prose) — the views denormalize an ordinal reference back to its register's TEXT for the CHECK/REVIEW surfaces, and expose the register's DISAMBIGUATED column name AS-IS: NO stripping aliases (user correction 2026-12-19, verbatim: "Don't strip away the type label in the view. That completely defeats the renames we did" — `vReblades` / `vHistorical_reblades` expose `reblade_kind`, never `kind`; the rule generalizes: the future passes' state views expose `open_item_state` / `ruling_state`, never bare `state`). Production rendering keeps the register-JOIN shape and its `AS` aliases (the API vocabulary is unchanged).

PASS 1 (user rulings 2026-12-19) indexed the open_item state leg: `open_items.state` -> `open_item_state_ordinal` (FK to the register's ordinal) + the self-contained sidecar register `historical_open_item_states` (the same 3 seeds / ordinals, seeded at bootstrap) + `historical_open_items`' state slot now the ordinal (FK onto the sidecar register) + the resolver `_open_item_state_ordinal` (register-specific, per-vambrace cache -- no generic funnel); the views `vOpen_items` / `vHistorical_open_items` expose `open_item_state` AS-IS (the NO-stripping rule travels); the API boundary is UNCHANGED (the response key `state`, the tool param `state=` on values, the mint default `open`, the not-clearable guard -- value-level).

PASS 2 (user rulings 2026-12-19) indexed the ruling state leg — `rulings.state`
-> `ruling_state_ordinal` (FK to the register's ordinal) + the self-contained sidecar
register `historical_ruling_states` (the same 4 seeds / ordinals, seeded at bootstrap)
+ `historical_rulings`' state slot now the ordinal (FK onto the sidecar register) + the
resolver `_ruling_state_ordinal` (register-specific, per-vambrace cache — no generic
funnel); the views `vRulings` / `vHistorical_rulings` expose `ruling_state` AS-IS (the
NO-stripping rule travels); the API boundary is UNCHANGED (the response key `state`,
the tool param `state=` on values, the mint default `active`, the plain-value/
no-state-machine guards — value-level).

THE NORMALIZATION SEQUENCE IS COMPLETE
(all three legs: reblades pass 0, open_item pass 1, ruling pass 2). See §2.

CONTENT NORMALIZATION walk 1, pass 1 (user rulings 2026-12-19): `historical_reblades.note` -> `note_ordinal` (polymorphic -- `historical_freeform` for reblade rows, `historical_uuids` for moved ruled-at rows; NO FK -- the history-car rule); the API boundary is UNCHANGED -- `reblade_put`'s `note` param stays a string VALUE and the `note` rendering is unaffected (the CHECK surface `vHistorical_reblades` resolves op-aware).

CONTENT NORMALIZATION walk 1, pass 2 (user rulings 2026-12-19): `historical_blades.blade_body` -> `blade_body_ordinal` (the body rides `historical_freeform` -- NO FK -- the history-car rule); the API boundary is UNCHANGED -- `blade_insert` / `blade_edit`'s `text` param stays a string VALUE, and the rendering column keeps the name `blade_body` via the `vHistorical_blades` view's alias.

CONTENT NORMALIZATION walk 1, pass 3 (user rulings 2026-12-19): `historical_intentions.intention_name` -> `intention_name_ordinal` (the name rides `historical_freeform` -- NO FK -- the history-car rule); the API boundary is UNCHANGED -- the intention verb's `name` param / response key stays a string VALUE, and the rendering column keeps the name `intention_name` via the `vHistorical_intentions` view's alias.

CONTENT NORMALIZATION walk 1, pass 4 (user rulings 2026-12-19): `historical_chains.chain_name` -> `chain_name_ordinal` (the name rides `historical_freeform` -- NO FK -- the history-car rule); the API boundary is UNCHANGED -- the chain verb's `name` param / response key stays a string VALUE, and the rendering column keeps the name `chain_name` via the `vHistorical_chains` view's alias.

CONTENT NORMALIZATION walk 1, pass 5 (user rulings 2026-12-19): `historical_open_items`' nine content columns EXCEPT state -> `*_ordinal` (they ride `historical_freeform` -- NO FK -- the history-car rule; the complete-snapshot semantics the user settled: "Every historical_open_item row is a complete snapshot of the live row, just now normalized" -- NULL stays NULL, NO clear-tracking); the view `vHistorical_open_items` was REBUILT to denormalize all nine back to their pre-normalization names (zero reconstruction logic); the API boundary is UNCHANGED -- the `open_item` tool's params (`name` / `text` / `state` / the seven freeform fields) stay values.

THE FREEFORM REGISTER ITSELF became STRICT + ANY the same day (the approved solution report, user-ratified 2026-12-19): `freeform_text` -> `freeform_value ANY NOT NULL` (no affinity -- values store AS-IS with their storage class), storage-class-sensitive uniqueness via the expression index `ux_historical_freeform_value (typeof(freeform_value), freeform_value)`, the resolver `_freeform_ordinal` type-aware (cache key (storage class, value)); requires SQLite >= 3.37.0 -- see §2.

CONTENT NORMALIZATION walk 1, pass 6 (user rulings 2026-12-19): `historical_rulings`' `ruling_name` / `ruling_body` -> `ruling_name_ordinal` / `ruling_body_ordinal` (they ride `historical_freeform` -- NO FK -- the history-car rule; captured at the put's fresh + O1 sites, shared by the host-side ride-along helpers); the view `vHistorical_rulings` was REBUILT to denormalize both back to their pre-normalization names (the open_item-pass precedent; pass-through); the API boundary is UNCHANGED -- the ruling tool's params stay values.

**WALK 1 IS COMPLETE** (all six families: reblade -> blade -> intention -> chain -> open_item -> ruling); walk 2 = the uuid leg, both dbs, pending -- see §2.

WALK 2 — THE write_id LINEAGE PASS (user rulings 2026-12-19; built first, ahead of the entity families): the timeline's `write_id` STORAGE became `write_uuid_ordinal` (registry ordinal, FKs onto the main `uuids` / sidecar `historical_uuids` registers in history + history_refs; the eleven sidecar family/twin tables carry `write_uuid_ordinal INTEGER` with NO FK — the history-car rule) and `write_ordinal` was renamed `write_rank_ordinal` (walk 2 op 1). The API boundary is UNCHANGED: the `write_id` response key renders the registry's uuid string back (the history verb's rows / trace / list log space / search hits via registry JOINs; the six `vHistorical_*` views render `w.uuid AS write_id`), and `write_index` renders `write_rank_ordinal` via alias; the J7 responses keep the in-hand string; `deflected_writes.group_id` stays TEXT (the noted outlier). Full record: §2's walk-2 paragraph.

WALK 2 BATCH (user rulings 2026-12-19; commits `10b6329`..`974892b`): THE NORMALIZATION BATCH IS COMPLETE — the entity passes A-F ordinalized every entity PK + entity-reference uuid column (`<thing>_uuid_ordinal`; FKs onto `uuids` / `historical_uuids` live, sidecar family-car columns NO FK — the history-car rule; `ruling_order`'s parent side polymorphic NO FK; the sidecar twins' endpoint columns ordinalize in sidecar space), pass G ordinalized `history.subject_uuid` / `history_refs.subject_uuid` → `subject_uuid_ordinal` (timeline FKs; genesis + vambrace_ops.source_uuid untouched — the vambrace exception), and pass H seeded the `historical_ops` register (25 pairs) with `history.op` → `op_id` (FK; the rendered vocabulary stays the `class / action` token). THE PATTERN (the x_id ruling): storage `<thing>_uuid_ordinal`; views + render boundaries keep the existing external keys rendering uuid STRINGS via registry JOINs; uuid-addressed WHEREs = uuid-gated subselects; renderers skip the ordinal key; the API surface UNCHANGED. Full record: AGENTS.md's per-pass entries.

No live state in the response: current state is `get`'s single plane, and this
shape carries no `include_live`.

Ruling recording redesign (2026-12-20): the ruling family's SIDECAR recording
was re-cut — `historical_ruling_admin` (the parentage-transfer log) + the
twin's TWO styles + the `historical_reblades` retirement (§3.17); the API
surface is UNCHANGED (the ruling tool's schemas / responses / description
untouched — a historical-recording change, not an API change).

**API pass — BUILT (2026-12-20).** The pass this note's stage records kept deferring
has RUN: Qatena tracks entities by type-specific ids, so the client receives
`<type>_id` — a bare `id` is type-ambiguous. Write verbs take and return
`chain_id` / `blade_id` / `intention_id` / `open_item_id` / `ruling_id` in BOTH params
and responses (§3.1–§3.8, §3.19, §3.21, §3.22's embedded schemas are the live
contract); `get` is the investigatory probe across the uuid space — its record keeps
the bare `id` and ALWAYS carries a top-level `space` naming the resolved type; `list`
is input-scoped (the caller supplies the space), so its items carry `<type>_id` with
no space key; nested `blades[]` carry `blade_id`. Ruled to stay: reblades'
`src` / `dst` / `kind` / `note` (polymorphic endpoints), search hits
`{space, id, name, context}`, the history / timeline vocabulary, `deflected_write`'s
`id`, the semantic params (`chain` / `to_chain` / `source` / `into` / `fold` /
`to_intention` / `to_parent` / `parents`), and the mythos + autoexport payload keys
(file-format contracts, a separate consumer). The "remains deferred" / "API surface
is UNCHANGED" clauses in the stage records above are the record as of each stage;
this clause is the live shape.

**Timeline access.** The timeline stays system-minted (§1.5): `history`'s
trace is the deepened per-entity read; `list` (space `log` — the legacy name
for the write timeline) stays the vambrace-wide view: one entry per REQUEST, keyed
by the request's `write_id` (a UUIDv7; entries carry `write_id` · `ops` ·
`created` · `events`), filters `uuid` (the request touched that entity, via
`history_refs`) / `since` / `until` (a zero-event request occupies no entry —
nothing recorded, nothing to show); `search` probes the timeline (the event `op`
token only — the value slots dropped at the 2026-12-20 condensation)
alongside the entity spaces. There is NO `get` for requests —
`write_id` stays a join key, not an address. No new verbs: the tool surface
stays 22.

### Read-surface keys (`count` / `emit_path` / `emit_format`)

All SIX read verbs (`get`, `search`, `list`, `reblades_of`, `follow`, `history` —
the Reads group; `inventory` is a key-less `vambrace` action and OUT of scope)
gain two optional keys. Agent context protection: a result can be counted before
it is fetched, or spilled to a file instead of the agent's context. No new verbs —
the tool surface stays 22.

- **`count`** (optional). When present, the response carries `count` + `total`
  **instead of the record set**. `count` is window-honest — "would have shown
  up", including limit / offset / window effects; `total` is the unwindowed
  count. Per verb: `list` = rows in the window · `search` = hits in the window ·
  `follow` = visited nodes · `reblades_of` = edges (no limit today, so `count`
  is a total) · `history` = history rows (the genesis frames are never counted) ·
  `get` = response size — a chain composite → its blade count, a bare record → 1,
  an unresolved UUID → 0 (and for `get`, `total` = `count`).
- **`emit_path`** + **`emit_format`** (optional, together). Emit the result set
  to a file **instead of the agent**: `emit_path` is used exactly as given (the
  parent directory must exist), and `emit_format` allows ONLY `json` | `ndjson`
  — md/csv stay with furnish stack renders. The emitted file is the **bare
  payload**: no envelope, no `exported_at`, no wrapper — provenance lives in the
  tool response. Omitted `limit` on the emit branch = the full result set; an
  explicit `limit` caps it. The write is atomic (temp file + `os.replace`) and
  read-only against the armory: no timeline row, no signature, no register, no
  vambrace mutation. Response: `{emitted, emit_path, emit_format, count, bytes,
  truncated}` — `count` = records emitted, `bytes` = the emitted file size,
  `truncated` = whether the set was cut by an explicit limit.
- **`count` + `emit_path` together = `validation_failed`** — a record set and a
  count are mutually exclusive, and the emit receipt already carries `count`.

### 3.18 `vambrace`

Create and route vambraces. `action: "equip"` mints a UUIDv7, instantiates an empty Qatena database
file named `<UUIDv7>.db` in the armory dir (or at an optional absolute `path` — the user's VCS
location; the path is NOT recorded in the vambrace's history), bootstraps its schema, and returns
exactly `{"vambrace": "<UUIDv7>"}` — that UUIDv7 is the vambrace's key, the required `vambrace`
argument of every other verb. `equip` takes an optional `saga` (the human-facing name,
conflict-checked case-insensitively against the registry's known sags before anything is minted;
omitted = no saga).

Twelve actions, in enum order: `equip`, `inventory`, `status`, `saga`, `acquire`,
`register_autoexport`, `deregister_autoexport`, `furnish`, `waylay`, `recover`, `dismantle`,
`move`. Any other action fails with `unsupported_action`. Four are **key-less**: `equip` (mint a
new one), `inventory` (list both populations), `status` (the server-status window:
`{version, armory_dir}`), and `acquire` (import a mythos snapshot as a new one). The other
eight are **key-bearing**: alongside `action` they take the vambrace's key as the `vambrace`
argument, validated fail-closed exactly like a routed verb (§1.9 — `missing_vambrace` /
`malformed_vambrace` / `unknown_vambrace`), plus the fields below.

The lifecycle actions (`waylay` / `recover` / `dismantle`) are **flag-only** in the armory
registry (§1.9): the file never moves; the registry row carries the waylaid flag. `saga` accepts a
live or waylaid key, `waylay` takes live keys only, `recover` / `dismantle` take waylaid keys
only, `move` acts on BOTH populations, and `register_autoexport` / `deregister_autoexport` /
`furnish` take live keys only (the routed-verb validation). Armory-level actions mint **no
`history` rows** — the armory registry and the responses are their record; the exceptions are the
birth frames (`equip` / `acquire` — the birth event + the genesis row, one
`write_id`, §3.17) and `saga` set/change (one row under the vambrace's own key
— the saga is state, §3.17).

`inventory` (key-less, no parameters): both populations — live and waylaid, **registry-driven**
(no directory scan; strays are invisible). Live entries
`{key, saga, size_bytes, modified}`; waylaid entries add `waylaid_at`, `dismantle_requests` (the
count), and `dismantles_until_destroy` (3 − the count). `size` / `modified` read from the file at
the row's path. A missing or corrupt registry is fail-closed: empty + warning + a best-effort
REBUILD (the armory TOP LEVEL only — `<uuidv7>.db` files, each db's meta saga, default paths;
rebuilt rows carry the waylay flag NULL and count 0 — the waylay flags and dismantle counts strand
on rebuild, accepted exposure), and flags `registry_rebuilt: true`; a failed registry write rides
`registry_warning`. Response:
`{"live": [...], "waylaid": [...]}` + `registry_rebuilt?` + `registry_warning?`.

`saga` (key-bearing; live or waylaid; unknown key → `not_found`, not `unknown_vambrace`): `label`
presence-masked — omitted = no-change (a READ, not a write: returns the current value, no
`write_id`), `null` or `""` is rejected `validation_failed` (a saga can NEVER be cleared — a
saga existing at all implies a human who cared to set it), a non-empty name = set/change. The
set path runs a case-insensitive conflict check against the OTHER known sags (self excluded,
live + waylaid — the registry IS the conflict ground truth); a conflict rejects `duplicate_name` naming
the offending key.

One small RW tx on the db (upsert the meta `saga` row + the `history` row
under the vambrace's own key — field `saga`, NULL→name on first set, name→name' on change,
§3.17), then the registry mirror. A label equal to the current value is a ZERO-EVENT write
(the `write_id` is minted but unrecorded). Response: `{"key", "saga": <effective>}` +
`write_id` when `label` was supplied + `registry_warning?`.

`acquire` (key-less; import): REQUIRED `path` (non-empty source file path) + `format`
(`md`|`csv`|`json`|`ndjson` — the same codec as `furnish`). Strictly ordered, pre-mint pipeline:
(1) file exists + readable (else `not_found`); (2) parses as a mythos snapshot — a stack-shaped file
(root/stack/counts/reblades, no meta) is rejected `validation_failed` as not a whole-vambrace
snapshot; corrupt file → `validation_failed`; (3) effective saga = supplied > file-carried > none
(supplied `""` = deliberate none, beats file-carried; non-string supplied saga →
`validation_failed`); (4) case-insensitive conflict vs known sags (live + waylaid) — a conflict
rejects `duplicate_name` naming the offending key; (5) mint a NEW UUIDv7 + bootstrap. The import
(`snapshot.import_mythos`) lands all six spaces verbatim in ONE RW tx: entity UUIDs preserved —
reblades and the graph land intact; reblade endpoints NOT resolved (polymorphic by
design); value registers `reblade_kinds` / `open_item_states` / `ruling_states` upserted from
imported rows (import extends a register, never fails on an unknown value). The BLADE
EPITHET is restored too (user ruling 2026-12-28, 3da69b6 — a NARROW unfreeze of the frozen
equip/acquire/saga surface, epithet-related updates ONLY): each snapshot blade record's
`epithet` resolves through the verb-assigned register growth (`verbs._epithet_ordinal` —
register on demand, live db only, never the sidecar) and lands as `blade_epithet_ordinal`;
absent / empty == NULL. The export/import round trip is LOSSLESS.

Then the **birth
frame** in the same tx: the birth `history` event under the new key (`op` `vambrace / acquire`)
+ its `history_refs` mirror + the genesis row
(`kind` `acquire`, `detail` = the source path) + the `historical_vambrace_ops` family row
(`source_uuid` = the SOURCE vambrace's uuid — the mythos payload carries the
exported key) — one `write_id`.

The import mints NO per-entity rows and NO
saga row: the export already exists and the import itself is a new timeline — nothing
changed in the acquired vambrace, so nothing is recorded beyond the birth; subsequent
writes replay against the imported state. The epithet restoration is LIVE-ONLY in the same
spirit: it writes the `epithets` register + the imported blade's `blade_epithet_ordinal`
inside the spanning tx, and the sidecar timeline stays birth-only — no `historical_*` row,
no buffer, no ride-along. The source's own timeline is NOT
imported — the mythos payload carries no history layer; it is provenance of the source
file.

The effective saga (when any) is written to meta — it rides the carry-over set, not
the timeline (the first `saga` set mints the first `saga` row).

A failed import removes
the new `<key>.db` + sidecars (zero file litter) → `validation_failed` or `db_error`;
then the registry row (the DEFAULT path — acquire's `path` argument is the SOURCE file and is
never repurposed as a destination) and a best-effort saga mirror (failure → `registry_warning`;
never fails the action — the in-db saga is truth). Response:
`{"key", "saga"?, "imported": {chains, blades, reblades, intentions, open_items, rulings — each a count}, "write_id"}` + `registry_warning?`.

**Autoexport.** A register names a *stack* — root + descendants, over intention → chain → blade
only — and a destination file + format:

- root = **intention**: the intention + every member chain + every blade of those chains
- root = **chain**: the chain + its blades (in `blade_order`)
- root = **blade**: the blade itself (a leaf; its parent chain appears in the `md` output as
  presentation context only)

Every committed write is followed by one post-commit check (one hook in the server's routed
write path; `batch` = one check for the whole transaction; read verbs and the register /
deregister actions themselves are excluded). For each active register the server compares the
**stack signature** — a stable content-only hash over the ordered stack and the register's
**reblade layer**: `(root uuid, root space, root name, fidelity mode)` + per chain `(uuid,
name, sorted intention names, [(blade uuid, text, epithet)] in pos order)` + the sorted reblade rows —
against the stored `last_sig`. On change, the child process
(`python -m qatena.autoexport <vambrace> <root> <path> <format>`) is spawned detached; it
re-reads committed truth, renders the format, and atomically rewrites the file. Timestamps,
`history` rows are excluded, so no-op upserts do not re-export — but a chain
refiled into / out of a registered intention does (membership is content), and the chain's own
register re-exports too (its intention list is in its signature). A blade root's stack is
`(uuid, text, epithet)` only, so moving a registered blade between chains does not re-export it (a
move changes no reblade row).

**The blade epithet rides the signature** (user ruling 2026-12-28, 26691cf): the epithet is
CONTENT, signed alongside the text — an epithet-only change re-exports. Absent signs as `""`,
so the canonical form stays uniform. Existing registers whose stored `last_sig` predates the
change re-export once on the next write (self-healing, §"Export lifecycle" below).

**Reblade layer (`reblade_fidelity`).** Each register selects which reblade rows the export
carries, against the stack's **endpoint set** `E` = the root UUID + every chain UUID + every
blade UUID in the stack (all live reblade endpoints; intentions count). Rows are carried as
**dead identifiers** — `{src, dst, kind}` + `note` when present — fetched in one query over
`reblades` (the kind VALUE rendered via the `reblade_kinds` register JOIN — normalization
step 2; the stored column is the ordinal, the sig + payload stay on values); endpoints are never resolved or traversed, so no mode can pull referenced content
into the export: every export is bounded and non-recursive by construction.

- `none` — no reblade rows (the pre-fidelity reblade-excluded behavior)
- `out` — rows with `src` in E (the stack's outbound references) — **default**, outward-facing
- `in` — rows with `dst` in E (backlinks: outside → inside)
- `both` — rows with either endpoint in E

Each row appears exactly once, sorted by `(src, dst, kind, note)`. Because the layer is
signed, `reblade_put` / `reblade_delete` re-export exactly the registers whose mode includes
the row's direction: an outside → inside write never re-exports an `out` register; an inside
→ outside write never re-exports an `in` one. Renaming an external endpoint re-exports
nothing (no endpoint name is carried). Liveness caveat: the file carries reblade identifiers,
not endpoint liveness — a deleted external endpoint leaves its UUID in the file until the
reblade row itself changes.

**The blade epithet in the render** (user ruling 2026-12-28, 26691cf): a blade's optional
epithet is exported alongside its body in all four formats — the file mirrors the API's
`{blade_epithet, blade_body}`. A blade WITHOUT an epithet renders exactly as it always did (the
common case): no key, an empty cell, no comment line. The export-local key is `epithet` — the
payload's own vocabulary, where `text` is the body key.

- `json` — the stack payload's blade entries carry `epithet` when set (key-present-only-when-set,
  the reblade-`note` convention); a blade root's entry carries it too (alongside its
  `chain_id` / `chain_name` context)
- `ndjson` — a blade line gains the `epithet` key when set
- `csv` — an `epithet` column after `text`
- `md` — an `<!-- epithet: X -->` field-comment line under the blade

The root `name` of a BLADE root stays the blade's TEXT: the epithet is a working label, not an
alias (§1.3, §1.6), so it never becomes the root name.

Renderers: `json` gains top-level `reblade_fidelity` + `reblades`; `ndjson` appends
`{"space": "reblade", "src", "dst", "kind"(, "note")}` lines after the entity lines; `csv`
`space,uuid,name,src,dst,kind,pos,text,epithet,note` (reblade rows leave `uuid`/`name`/
`epithet` blank); `md`
renders outgoing rows as `<!-- kind -> dst -->` comment lines under the owning entity
(plus `<!-- note: ... -->`), and modes `in` / `both` add a trailing `## Inbound` block of
`- src [kind] -> dst` rows — in `both`, a row with both endpoints inside the stack renders
exactly once (under its `src` owner), never duplicated into the block.

`register_autoexport` (key-bearing):

- `root` — must resolve to a LIVE `intention` / `chain` / `blade`. Other entity spaces →
  `validation_failed`; unknown / dissolved UUID → `not_found`.
- `emit_path` — used exactly as given; non-empty, parent directory must exist
  (`validation_failed` otherwise).
- `emit_format` — one of `md` | `csv` | `json` | `ndjson` (`validation_failed` otherwise).
- `reblade_fidelity` (optional) — one of `none` | `in` | `out` | `both`
  (`validation_failed` otherwise); see the reblade layer above. **Presence-masked**: omitted
  at creation → `out`; omitted on re-register → keep the stored value.
- Upsert on identity `(root_uuid, emit_path)` (stored as `(root_uuid_ordinal,
  emit_path)` — §2; the conceptual identity is unchanged): re-registering the same root + path with a
  different format **or** fidelity REPLACES it (`replaced: true` in the response).
- **Synchronous first export** at registration (the response reports the initial write):
  `exported: false` + `export_error` on failure — the register row is kept with
  `last_sig` NULL, so the next write to the vambrace (changed or not) re-exports.
- Mints NO timeline event (ruled 2026-12-04: out of history tracking —
  not relevant to rebuilding a vambrace, and a replay would harm the
  user-facing tracking of desired exports; the `autoexport_registers` row
  is the record): an EMPTY write — the `write_id` is minted but
  unrecorded (no sidecar `history` row, no `history_refs` row, no
  timeline entry). Response:
  `{root, root_space, emit_path, emit_format, reblade_fidelity, stack: {chains, blades},
  exported, exported_at (iso), replaced, write_id}`.

`deregister_autoexport` (key-bearing): deletes the register row for `(root, emit_path)`
(`not_found` if absent), mints NO timeline event (ruled 2026-12-04: an EMPTY write — the
`write_id` is minted but unrecorded; the `autoexport_registers` row was the record), and
returns `{root, emit_path, removed: true, write_id}`. **The exported file is left on disk** —
the server never deletes user files.

`furnish` (key-bearing): one-shot export — the renamed `export`. The same fields as
`register_autoexport` (`root`, `emit_path`, `emit_format`, optional `reblade_fidelity`),
executed immediately with **no vambrace mutation**: the vambrace opens **read-only**, and no
register row, `history` row, `history_refs`, or stored signature is written. `root` selects the scope:

- root = a live `intention` / `chain` / `blade` uuid — the stack export. `reblade_fidelity`
  here is the explicit reblade layer for this one render (default `out`) — there is
  **no presence-masking**: the register row is never consulted. The file lands via the same
  atomic mechanism as the child process (shared `write_export`: temp + `os.replace`).
  Response: `{root, root_space, emit_path, emit_format, reblade_fidelity,
  stack: {chains, blades}, exported: true, exported_at (iso)}` — deliberately **no
  `replaced`, no `write_id`** (nothing was registered, nothing was logged). Unresolvable root
  → `not_found`; root space not stackable (intention/chain/blade) → `validation_failed`; a
  root that is neither a UUID nor the literal `'mythos'` → `malformed` (a malformed root
  must never silently degrade into a wider scope).
- root = the literal `'mythos'` — the whole-vambrace snapshot (`snapshot.write_mythos`:
  open read-only, compute, render, atomic temp + `os.replace` — the vambrace is never
  written). `reblade_fidelity` is inapplicable (the whole db is the scope; no reblade
  layers) and is rejected if supplied. Response:
  `{root: "mythos", emit_path, emit_format, bytes, exported: true}`.

File-write failure → `export_failed`; sqlite → `db_error`.

**Mythos (the whole-vambrace snapshot).** A mythos file is the payload
`{exported_at, key, saga?, spaces: {chains, blades, reblades, intentions, open_items,
rulings}}` — all six entity spaces in the bare-record vocabulary (NULLs omitted), plus
the meta: the `key` is the source vambrace's key (provenance, not identity — `acquire` mints
a new one) and the `saga` from meta (omitted when unset); `exported_at` is ISO-8601 UTC.
Excluded by design: `deflected_writes` (declared memory, not truth),
`autoexport_registers` (machine-local config; an acquired vambrace starts with none), and the
history layer (the sidecar file + `history_refs`) — mythos is a snapshot of live truth, not of
the timeline; an acquired vambrace starts a fresh timeline at its import.

One
codec, two directions: the same `md` / `csv` / `json` / `ndjson` render serves `furnish`
(root = `'mythos'`) out and `acquire` in. Mythos identification is uniform across formats —
the presence of the meta records; a stack-shaped payload (root/stack/counts/reblades, no
meta) is rejected, and corrupt input fails cleanly (`validation_failed`), never a crash.

**Round-trip**: `furnish(mythos)` → `acquire` → `furnish(mythos)` is identical in all four
formats except `exported_at`, the new key, and the acquired db's birth frame (the birth event + its genesis row).
The blade epithet is part of that round trip (user ruling 2026-12-28, 26691cf + 3da69b6): the
blade record carries `epithet` when set (NULLs omitted, as everywhere in the payload), the `md`
codec renders it AND parses it back as a field comment, the `csv` codec carries it in its
`epithet` column (`extra` remaining the lossless carrier), and `acquire` restores it into
`blade_epithet_ordinal` — lossless in all four formats.

**Export lifecycle (convention).** Re-exports are sig-gated: the file is rewritten only when
the stack signature actually changed. Self-healing: any failed export (disk full, path lost,
crash) leaves `last_sig` stale, so the next changed write re-triggers automatically — no queue,
no retry bookkeeping. The child process is the one sanctioned exception to the sole-write
surface: it opens the vambrace **read-only** (first re-reading its own register row — absent,
i.e. deregistered in flight, is a clean no-op: no file write, no history row), then does exactly one
small read-write transaction (store `last_sig` / `last_emitted` — no `history` row: the
register's row already records the event, and a re-export is its re-written output, sig-gated).

Cascade: deleting a registered root (`chain_delete` / `blade_delete`) deletes
its register rows in the same transaction — a dead root can never re-trigger, and UUIDs are
never reused. Any db file lacking the column gets it added by `schema.bootstrap`
on next open, with default `out`, idempotently.

**Waylay lifecycle.** The `waylay` / `recover` / `dismantle` actions suspend and end a
vambrace. They are **flag-only** in the armory registry (§1.9) — the file never moves — and
mint no `history` rows.

`waylay` (key-bearing, **live keys only**): suspends the vambrace. REQUIRED `emit_path`
(non-empty, parent directory must exist) + `emit_format` (`md`|`csv`|`json`|`ndjson`) — an
inline whole-vambrace snapshot (root = `'mythos'`) lands at `emit_path` and is verified
**non-empty**, and only then does the registry row get flagged waylaid
(`waylaid = <iso timestamp>`; `dismantle_count` resets to 0 — a fresh suspension) —
**NO file movement**.
All-or-nothing against the armory: any rejection before the flag leaves the row untouched
(a successful snapshot may remain on disk — a valid snapshot, kept; the server
never deletes user files). A waylaid key → `validation_failed` (already waylaid: `recover`
it or continue with `dismantle`); no live or waylaid vambrace → `not_found`. A failed
registry write never fails the action (the registry row is the record;
`registry_warning`). The suspended autoexport register
count is **info, not rejection**: the registers ride with the vambrace, inert while waylaid,
resuming on the next relevant write after `recover` (deregistering requires `recover`
first — it is a routed action). Response: `{key, waylaid: true, export: {path, bytes},
suspended_autoexport_registers}` + `note?` (when registers) + `registry_warning?`.

`recover` (key-bearing, **waylaid keys only**): clears the registry row's waylay flag:
the dismantle count **RESETS** (the intent
chain broke; a later re-waylay starts fresh at 0) — **NO file movement**. No `history` row
minted. The autoexport register count is info:
the registers ride back, exports resume on the next relevant write. No waylaid vambrace for the
key → `not_found` (waylay a live key first). Response: `{key, recovered: true,
count_reset}` + `note?` (when registers) + `registry_warning?`.

`dismantle` (key-bearing, **waylaid keys only**): ends a waylaid vambrace. A **live** key is
rejected `validation_failed` — waylay it first. Requests 1-2 **succeed** (not errors) with
escalating warnings naming the saga (or the key), what the next request does, and
`recover` as the escape hatch; nothing is destroyed (`dismantle_count` increments).
Request 3 destroys: the registry row is deleted **ALWAYS**, and the vambrace files are
deleted only when the row's path is **inside** the armory folder — a relocated vambrace
(path outside the armory) keeps its files as intentional orphans (ruled). Deletion covers
the whole file unit: the main db + its `-wal`/`-shm` + the sidecar + the sidecar's
`-wal`/`-shm` (absent is fine). Registered emit files on disk are orphaned — the
server never deletes them. The request count reads the row's `dismantle_count`
strictly: an anomalous count (not an int in 0..2) zeroes **fail-closed** — uncertainty never
destroys, it only delays; a tampered count is surfaced as `registry_warning`. Responses:
requests 1-2 → `{key, dismantled: false, request, of: 3, warning}`; request 3 → `{key,
dismantled: true}` — each + `registry_warning?`.

`status` (key-less, no parameters): a window into server status — returns
`{version, armory_dir}`: the running server's version and the resolved armory dir.
Read-only; mints nothing.

`move` (key-bearing, **live AND waylaid keys** — the lifecycle is flag-only, so
relocating disturbs no state): relocates the vambrace's files (the main db + the history
sidecar) and updates the registry row's `path`. `path` is either the literal sentinel
`'armory'` (move back to the default `<armory>/<key>.db`) or an absolute destination
(parent must exist; the destination must be free — no file there, no other registry row).
Sequence: validate → the db is closed first (open-and-close forces the WAL checkpoint, so
SQLite drops `-wal`/`-shm` of its own accord) → the move is REJECTED with `db_error` if any
`-wal`/`-shm` survive the close (the db is open elsewhere) → move ONLY main.db + sidecar.db
(the WAL files are never hand-moved) → update the registry row. If the row update fails
after the files moved, the files are moved back best-effort; a failed move-back surfaces as
a `registry_warning` naming the STRANDED state — never a silent split-brain. NO `history`
row is minted (registry + file location are armory-level state, outside the history layer).
Moving to the current path is a true no-op. Response: `{key, path}`.

**Armory registry (contract).** `<armory>/armory.db` is the armory's SQLite registry — the
record of every vambrace's LOCATION and lifecycle state. Shape:
`vambraces (vambrace_id TEXT PRIMARY KEY, saga TEXT, waylaid TEXT NULL = live / ISO timestamp,
dismantle_count INTEGER NOT NULL DEFAULT 0, path TEXT NOT NULL UNIQUE)` + a unique index on
`lower(saga)` (the case-insensitive saga-conflict semantics; multiple NULL sagas are legal). The
registry is the record of **location** — each row's absolute `path` is where the vambrace's main
db lives (a relocated vambrace's row points outside the armory) — and the **saga-conflict ground
truth** (the conflict checks consult the registry, every row counting); the in-db `meta 'saga'`
row remains the in-db source of truth (the registry mirrors it). The registry db is created on
first write, never on a read. Fail-closed: a missing or corrupt registry never blocks an action —
empty + warning + a best-effort rebuild (the armory TOP LEVEL only: `<uuidv7>.db` files, each
db's meta saga, default paths; the waylay flags and dismantle counts strand on rebuild —
accepted exposure); count uncertainty never destroys, it only delays. `inventory` is
registry-driven (no stray-file scan; strays are invisible). A failed registry write never fails
the action — the response carries `registry_warning`.

```json
{
  "name": "vambrace",
  "description": "Armory control. action=equip mints a UUIDv7, instantiates an empty Qatena database file named <UUIDv7>.db in the armory dir (or at an optional absolute 'path' — the user's VCS location; default <armory>/<key>.db; the path is NOT recorded in the vambrace's history), bootstraps its schema, and returns exactly {\"vambrace\": \"<UUIDv7>\"} — the vambrace's key, required on every other verb's call; it takes an optional 'saga' (the human-facing name), conflict-checked case-insensitively against the known sags before anything is minted. inventory is key-less with no parameters: both populations (live and waylaid) with saga, size, mtime, and the waylay dismantle counts. status is key-less with no parameters: returns {version, armory_dir} — the running server's version and the resolved armory dir, a window into server status; read-only, mints nothing. saga is key-bearing (live or waylaid keys; an unknown key is not_found): 'label' is presence-masked — omitted = no-change, a non-empty name = set/change; null or \"\" is rejected (validation_failed) - a saga can never be cleared. A supplied label that changes the stored saga mints one field-`saga` event under the vambrace's own key (NULL->name on first set, name->name' on change), carrying the write id in the response; a label equal to the current value is a zero-event write (the id is minted but unrecorded); an omitted label is not a write. acquire is key-less: REQUIRED 'path' (an existing readable file) + 'format' (md|csv|json|ndjson) import a whole-vambrace snapshot as a NEW vambrace - the mythos shape is required (stack-shaped files are rejected), entity UUIDs are preserved verbatim (reblades and the graph land intact; the source's timeline is NOT imported — the mythos carries no history layer), value registers are upserted from the imported rows, the birth frame is minted (the birth event under the new key + the genesis row, one write_id, riding the import's one spanning tx), and the effective saga (supplied > file-carried > none) conflict-checks before the mint. register_autoexport, deregister_autoexport, and furnish are key-bearing vambrace actions: alongside 'action' they take the vambrace's key as the 'vambrace' argument (validated fail-closed exactly like every routed verb — missing_vambrace / malformed_vambrace / unknown_vambrace), plus 'root' and 'emit_path', and 'emit_format' for register and furnish. register and deregister mint NO timeline event (ruled 2026-12-04: out of history tracking — not relevant to rebuilding a vambrace, and a replay would harm the user-facing tracking of desired exports; the autoexport_registers row is the record); a same-path format/fidelity replace, a sig-gated re-export, and furnish likewise mint no event. furnish is one-shot: root = a live intention/chain/blade uuid exports that stack to emit_path immediately; root = the literal 'mythos' snapshots the whole vambrace (all six spaces + meta). Both are read-only against the vambrace (no register row, no timeline row, no stored signature). The lifecycle actions are flag-only in the armory registry (NO file movement): waylay is key-bearing, live keys only, with REQUIRED emit_path + emit_format — an inline whole-vambrace snapshot (root = 'mythos') to emit_path, verified non-empty, before the registry row is flagged waylaid; recover is key-bearing, waylaid keys only — clears the waylay flag and resets the dismantle count; dismantle is key-bearing, waylaid keys only — requests 1-2 warn (dismantled: false) and request 3 destroys: the registry row is always deleted, and the vambrace files are deleted only when the row's path is inside the armory folder (a relocated vambrace keeps its files as intentional orphans); a live key is rejected with 'waylay first'. move is key-bearing, live AND waylaid keys — the relocation action (the lifecycle trio above are flag-only; move DOES move files): relocates the vambrace's files (main db + history sidecar) to a new location and updates the registry row; 'path' is the sentinel 'armory' (move back to the default <armory>/<key>.db) or an absolute destination (parent must exist, destination must be free); the db is closed first (SQLite drops the WAL of its own accord) and the move is REJECTED if -wal/-shm survive the close (the db is open elsewhere); only main.db + sidecar.db are moved (WAL files are never hand-moved); no history row; moving to the current path is a no-op. equip and acquire each mint the birth frame (the birth event + the genesis row, one write_id, one spanning tx). The saga set/change joins the timeline (SPEC 3.17); the other armory actions (incl. register/deregister) mint nothing. See SPEC 3.18.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "action": {"type": "string", "enum": ["equip", "inventory", "status", "saga", "acquire", "register_autoexport", "deregister_autoexport", "furnish", "waylay", "recover", "dismantle", "move"], "description": "equip: key-less — mints a new vambrace (optional 'saga'; optional 'path' (absolute) places the vambrace files elsewhere (user VCS); default <armory>/<key>.db; not recorded in vambrace history). inventory: key-less, no other parameters — lists both populations (live and waylaid). status: key-less, no other parameters — returns {version, armory_dir}, a window into server status. saga: key-bearing (live or waylaid key; unknown key -> not_found) — 'label' presence-masked: omitted = no-change, a name = set/change; null or \"\" is rejected (a saga can never be cleared). acquire: key-less - REQUIRED 'path' + 'format', imports a whole-vambrace snapshot (the mythos shape; stack-shaped rejected) as a new vambrace with the birth frame (the birth event under the new key + the genesis row, one write_id; the source's timeline is not imported); the effective saga (supplied > file-carried > none) conflict-checks pre-mint. register_autoexport / deregister_autoexport / furnish: key-bearing — also pass 'vambrace' (the vambrace's key), 'root', and 'emit_path'; register_autoexport and furnish additionally require 'emit_format'. furnish is one-shot: root = a live intention/chain/blade uuid exports that stack to emit_path immediately, read-only against the vambrace (no register row, no log, no signature; reblade_fidelity selects the reblade layer for this render, default out); root = the literal 'mythos' snapshots the whole vambrace (reblade_fidelity is rejected if supplied). waylay: key-bearing, live keys only, REQUIRED 'emit_path' + 'emit_format' — the inline whole-vambrace snapshot (root = 'mythos') to emit_path, verified non-empty, before the registry row is flagged waylaid (flag-only: NO file movement; the suspended autoexport register count is info, not rejection). recover: key-bearing, waylaid keys only — flag-only: clears the waylay flag and resets the dismantle count (the intent chain broke; NO file movement). dismantle: key-bearing, waylaid keys only — requests 1-2 succeed with escalating warnings (dismantled: false) naming recover as the escape hatch; request 3 destroys: the registry row is always deleted, and the vambrace files are deleted only when the row's path is inside the armory folder (a live key is rejected with 'waylay first'). move: key-bearing, live AND waylaid keys — relocates the vambrace's files (main db + history sidecar) to a new location and updates the registry row; 'path' is the sentinel 'armory' (move back to the default <armory>/<key>.db) or an absolute destination (parent must exist, destination must be free); the db is closed first (SQLite drops the WAL of its own accord) and the move is REJECTED if -wal/-shm survive the close (the db is open elsewhere); only main.db + sidecar.db are moved (WAL files are never hand-moved); no history row; moving to the current path is a no-op. equip and acquire each mint the birth frame (the birth event + the genesis row, one write_id, one spanning tx)."},
      "vambrace": {"type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "For the key-bearing actions (register_autoexport / deregister_autoexport / furnish / saga / waylay / recover / dismantle / move): the vambrace's key (returned by action=equip; saga and move accept live or waylaid keys; waylay takes live keys only; recover and dismantle take waylaid keys only). Not used by equip, inventory, or status."},
      "root": {"type": "string", "description": "The stack root. furnish: the UUID of a live intention/chain/blade, or the literal 'mythos' (the whole-vambrace snapshot). register_autoexport: a LIVE intention, chain, or blade (the literal 'mythos' is rejected). deregister_autoexport: the registered root. Not used by equip, inventory, or saga."},
      "emit_path": {"type": "string", "minLength": 1, "description": "For register_autoexport / deregister_autoexport / furnish / waylay: destination file path, used exactly as given; the parent directory must exist. Not used by equip, inventory, saga, recover, or dismantle."},
      "emit_format": {"type": "string", "enum": ["md", "csv", "json", "ndjson"], "description": "For register_autoexport, furnish, and waylay: export format. register: re-registering the same root+path with a different format replaces it. Not used by equip or deregister."},
      "reblade_fidelity": {"type": "string", "enum": ["none", "in", "out", "both"], "description": "For register_autoexport and furnish only: reblade layer (none|in|out|both). register: 'out' at creation, presence-masked on re-register, signed into the stack signature. furnish: the mode for this one-off stack render; omitted = 'out'; rejected if supplied with the mythos root. Not used by equip or deregister."},
      "label": {"type": "string", "description": "For action=saga only: the saga (the human-facing name of the vambrace), presence-masked — omitted = no-change, a non-empty name = set/change; null or \"\" is rejected (validation_failed) - a saga can never be cleared. A set runs a case-insensitive conflict check against the OTHER known sags (self excluded, live + waylaid). Not used by any other action."},
      "saga": {"type": "string", "description": "For action=equip or acquire: the human-facing name of the vambrace - stored in the database itself (meta 'saga'; it travels with the file) and mirrored in the armory registry. equip: omitted = no saga. acquire: omitted = the file-carried saga (or none); '' = deliberate none (beats file-carried); a conflicting name (case-insensitive, across live and waylaid) rejects before anything is minted. Not used by any other action."},
      "path": {"type": "string", "minLength": 1, "description": "For action=acquire: the SOURCE file path of the whole-vambrace (mythos) snapshot to import, used exactly as given; the file must exist and be readable (acquire mints a NEW vambrace key - the key carried by the file is provenance, not identity; acquire's registry row always uses the default <armory>/<key>.db destination). For action=equip: an OPTIONAL ABSOLUTE destination path placing the new vambrace's files elsewhere (the user's VCS); the parent directory must exist and the path must not already exist; default <armory>/<key>.db; never recorded in the vambrace's history. For action=move: the DESTINATION - either the sentinel 'armory' (move back to the default <armory>/<key>.db) or an ABSOLUTE path (parent must exist, destination must be free); relocates an existing vambrace's files and updates the registry row. Not used by any other action."},
      "format": {"type": "string", "enum": ["md", "csv", "json", "ndjson"], "description": "For action=acquire only: the snapshot format (the same codec as furnish: md|csv|json|ndjson). Not used by any other action."}
    },
    "required": ["action"]
  }
}
```

The key-bearing actions' (`register_autoexport` / `deregister_autoexport` / `furnish` /
`saga` / `waylay` / `recover` / `dismantle` / `move`) `vambrace` argument is the routing key itself
(§1.9); the schema carries it as an optional property (UUIDv7 pattern) — `equip`,
`inventory`, `status`, and `acquire` take no key, so it is omitted there — and it is validated
fail-closed exactly like every routed verb (with the key rules above: `saga`
accepts a live or waylaid key, `waylay` a live key only, `recover` / `dismantle` a
waylaid key only, `move` BOTH populations).

### 3.19 `open_item`

The write surface for the `open_item` space — the human-driven space where the agent is a
caretaker. A single `action`-driven verb (as `vambrace` is): actions `put` | `delete`; any
other action fails `validation_failed`.

As open_item is human-driven there are certain special behaviors designed to
accommodate a human presence, as well as some mitigations against unintended
agent interpretation. The table below explains this verb’s divergent behaviors.

| rule | behavior |
|---|---|
| name | an open item must have a human-readable name to even exist: creation always goes through a non-empty name — a nameless item can never be minted |
| minimal call | `vambrace` + `action` + `open_item_id` on an existing item (routing key, operation, target); on a **mint** `name` takes `open_item_id`’s place — the name is the creation key, the item's id is minted |
| addressing | `open_item_id` (uuid, shape-checked) takes precedence over `name`; neither supplied → `validation_failed` |
| repeated name | idempotent: supplied fields apply as an update of the found item — repeated names are lookups, not faults; the response is the full row, all non-null fields (NULLs omitted, not zero-filled; a sparse row comes back sparse) — no clobber, no error |
| `created` marker | always on the name-addressed response (`true` fresh mint / `false` found); it takes the `created` key slot there, so the row’s created timestamp is omitted (recoverable via `get`); id-addressed responses render `created` as the ISO timestamp, no marker |
| no-op put | a zero-event write: the `write_id` is minted but unrecorded (no `history` row, no refs); does not bump `updated` |
| rename | `open_item_id` + a differing `name` on `put` (as `chain_put` is); a rename onto another item’s name fails `duplicate_name` |
| presence-mask | `name`, `state`, body, all seven freeform — all OPTIONAL; an explicit `null` clears a stored field, an absent one leaves it unchanged; `state` defaults to `open` on creation |
| state | validates against the `open_item_states` register (`validation_failed` otherwise); not clearable; defaults to `open` on mint -- all VALUE-level; stored as the register's ORDINAL (`open_item_state_ordinal`, normalization pass 1, user rulings 2026-12-19) |
| response | the row’s non-null fields (NULLs omitted, not zero-filled), `created`/`updated` as iso, plus `write_id` |
| addressing guard | missing/empty `name` is checked against `open_item_id` first: resolvable → update of it; unresolvable → `not_found`. Hard guard, not a convention: this is the human-driven space, and it must not get mangled by the agent |
| surface shape | one `action`-driven verb (`put` \| `delete`), not a set of verbs — the surface stays under the ~25 enabled-tools threshold where goose degrades; no separate rename or state actions (`state` is a field); reads stay on the generic `get` / `list` / `search` |
| batch exclusion | `open_item` ops are deliberately **not** `batch` ops — freeform items are too easy to co-mangle by a bad prompt into one all-or-nothing transaction; the human-driven surface stays one call per item |

`put` — create-or-update, presence-masked; the table above is the contract. An optional `rulings` array rides the put: entries upserted by name, each fresh entry minting its `ruling / put` ride-along row following the primary row (§3.17, §3.22).

`delete` — by `open_item_id` or `name` (an `open_item_id` + `name` mismatch is `validation_failed`; neither or
unresolvable is `not_found`). The row is deleted; its **outgoing** reblades are
cascade-deleted (no dangling endpoints) and its **incoming** reblades are preserved and
reported, as `chain_delete` reports them. Response: `{open_item_id, name, incoming: [...], killed_rulings}` + `write_id` — `killed_rulings` reports the child rulings left parentless by the death (one of the three cascade sites, §3.17 / §3.22).

Both actions join the routed write path (one `write_id` per request, §1.5): a `put` that
modifies the row claims exactly one `history` row (identity-only since the Phase-3
condensation, §3.17), a no-op put claims none,
and a `delete` claims its one forensic row — and the post-commit autoexport check runs
(an open item can never be an autoexport root, so the check is a no-op for them).

```json
{
  "name": "open_item",
  "description": "Open-item tracking row (the human-driven space; the agent is a caretaker). action=put: create-or-update, presence-masked (only supplied fields change; explicit null clears a stored field, absent leaves it unchanged). Address by open_item_id (takes precedence) or name; a name-addressed put whose name already resolves to an item is idempotent (no clobber, no error; supplied fields apply as an update) and the response always carries the created marker (true on a fresh mint, false on a found one) on that path only. Hard guard: a missing/empty name plus an open_item_id that does not resolve to an open item is rejected not_found - creation always goes through a non-empty name, a nameless put can never mint. The body and all seven freeform fields are optional - a pure tracking row has no body. action=delete: by open_item_id or name; the row is deleted and its incoming reblades are preserved and reported in the response. State is validated against the open_item_states register (default open on mint); state is not clearable. action=put: the `rulings` param rides rulings (upserted by name) onto the item as a live parent. Returns the item's non-null fields (plus the upserted rulings when supplied) with the minted write id (put) or the deleted item with its incoming reblades (delete).",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "action": { "type": "string", "enum": ["put", "delete"], "description": "put = create-or-update presence-masked with explicit-null-clears; idempotent name-addressed put (always-present created marker on that path only); hard guard: missing/empty name + unresolvable open_item_id -> not_found. delete = by open_item_id or name, incoming reblades preserved and reported." },
      "open_item_id": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Open item uuid. Takes precedence over name." },
      "name": { "type": "string", "minLength": 1, "description": "Open item name. Creation key on a mint; a rename when supplied on an id-addressed put." },
      "state": { "type": "string", "enum": ["open", "shelved", "resolved"], "description": "Item state (default open on mint; validated against the open_item_states register)." },
      "text": { "type": ["string", "null"], "description": "Item body. Optional - a pure tracking row has no body. Omit to leave unchanged; explicit null clears." },
      "current": { "type": ["integer", "null"], "description": "Quantity tracking: current. Omit to leave unchanged; explicit null clears." },
      "pending": { "type": ["integer", "null"], "description": "Quantity tracking: pending. Omit to leave unchanged; explicit null clears." },
      "total": { "type": ["integer", "null"], "description": "Quantity tracking: total. Omit to leave unchanged; explicit null clears." },
      "next": { "type": ["string", "null"], "description": "Key-position tracking: next. Omit to leave unchanged; explicit null clears." },
      "last": { "type": ["string", "null"], "description": "Key-position tracking: last. Omit to leave unchanged; explicit null clears." },
      "due": { "type": ["string", "null"], "description": "Due date label. Omit to leave unchanged; explicit null clears." },
      "priority": { "type": ["string", "null"], "description": "Priority label. Omit to leave unchanged; explicit null clears." },
      "rulings": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "name": { "type": "string", "minLength": 1, "description": "Ruling name (creation key; upsert key for existing rulings)." },
            "state": { "type": "string", "enum": ["active", "corrected", "deferred", "final", "obsolete", "proposed", "rejected", "retracted", "superseded"], "description": "Ruling state; default active on a fresh mint; validated against the ruling_states register." },
            "body": { "type": "string", "description": "Ruling body." }
          },
          "required": ["name"]
        },
        "description": "Rulings created/updated by NAME, riding this write: each named entry makes the host a live parent of that ruling (a disk-only `ruled-at` edge + ruling_order slot when absent); a fresh entry additionally mints one `ruling / put` ride-along row following the host's primary row (array order); an existing entry's state/body change -- or a FRESH host edge (a parent-gain; the uniform-shape fix, user ruling 2026-12-27) -- claims one history row; absent = no ruling change. The response carries the upserted rulings (uuid + name)."
      }
    },
    "required": ["vambrace", "action"]
  }
}
```

The seven optional freeform fields are provided to the user as individually
updateable convenience trackers. Qatena performs no enforcement or validation of
these values beyond the advertised insert-level protections.

### 3.20 `deflected_write`

The failed content-write cache. Any tool-level failure of any content-write verb — the
14 in the write dispatch: `chain_put` … `reblade_delete`, `batch`, `open_item`
(both actions), `intention`, `ruling` (`deflected_write` itself is never deflected) —
parks the failed call in the vambrace's `deflected_writes` table (§2),
so a failed write's intent survives to the next session. Never cached: the `vambrace`
verb (armory management, not content), the read verbs (re-issuable by definition), and
pre-routing failures (the call never reached a database — inherent to fail-closed routing,
§1.9).

**Deflection (server layer, observational).** After the failed transaction has rolled
back, the server opens a small separate RW transaction and: inserts the row(s) — a
single verb mints one row (`group_id` NULL); a failed `batch` mints **one row per op**
sharing one minted `group_id` (the rollback loses all of them) — the error text goes on
the failing op's row, `NULL` on its siblings, and on **every** row for a transaction-level
failure — and mints no `history` / `history_refs` rows — the cache row itself is the record (the deflected space is memory, not the timeline; §3.17's nothing-mints list). The failed
call's **response is unchanged** (test-locked — the cache is additive); if the cache
transaction itself fails, the original error is returned unmodified (stderr warning).

**Canonical args** — the one shared string rule in the design:
`json.dumps(args, sort_keys=True, separators=(",", ":"))`. Object keys sorted (callers do
not re-emit keys in stable order); the routing key is stripped; a `batch` op's args default
to `{}` when absent. **Lists keep their order** — membership order (e.g.
`chain_put.intentions`) is semantically significant; no list normalization, ever.

**Auto-clear (verb layer, user-authorized).** A later *identical* successful write — same
verb, same canonical args — flips every matching `pending` row to `cleared` **inside the
satisfying write's own transaction** (one UPDATE before COMMIT; a `batch` = one UPDATE
per op, so siblings clear one-at-a-time or together). The row is a claim; an identical
successful write pays it off. A re-issue with *changed* args (rename, reword, reordered
list) does not match — the row stays `pending`; that is the gap `clear` exists for. An
idempotent no-op success (a found `open_item` put, an existing `reblade_put`) also clears —
the intent is satisfied. Failure again appends a **new** `pending` row (attempts are
visible); when it finally lands, all matching rows clear at once. No extra timeline rows — the
satisfying write's own rows already record the op.

**Read** — the generic `list` verb, space `deflected_write` (filters `state` / `since` /
`until`; other keys warned-and-ignored; `search` does **not** probe `args`). Records are
bare — NULLs omitted, ns rendered ISO, `args` re-parsed from canonical JSON to an object
— `ORDER BY deflected_write_ordinal`, standard `limit` / `offset`. The row RENDERS
under its `id` key: the record mapper maps the storage column back to the API's
term (the API pass — built 2026-12-20 — ruled this verb's `id` term out of its scope; §3.17's "Response keys vs storage columns").

**Erase** — this verb, `action: "clear"`, the only v1 action (action-driven, open_item
pattern — growth slot). **Exactly one of `id` / `group_id`** (both or neither →
`validation_failed`); no implicit bulk — a clear with no target never wipes the backlog.
Idempotent on already-cleared rows (returned, no error); nothing matches → `not_found`.
Flips `pending` → `cleared` + `cleared_at`; one small RW transaction; no `history` rows
(the cleared rows are the record). Response: `{ "cleared": [ …bare rows… ], "count":
<rows addressed>, "write_id": … }` — `count` is rows addressed, including rows an
auto-clear already flipped. The `id` parameter and the error text keep the API's
term — they address the row's `deflected_write_ordinal` storage column (Stage 2
renamed the column only; the API pass ran 2026-12-20 and left this term as ruled).

**`replay` is REJECTED** (user-directed; a standing invariant, not a deferred item).
Blind re-drive of stored ops risks semantic mangling: creative work is not financial
records that reconcile until they land — a half-landed batch is easy to fix *before*,
essentially impossible *after*. The rows are **memory for the next session, not an
execution queue**: re-issue deflected writes deliberately (op by op, or as a batch
re-validated against the current state).

```json
{
  "name": "deflected_write",
  "description": "Manage the deflected-writes cache: failed content writes parked for post-compaction recovery. action=clear erases a row (by id) or a whole deflected batch (by group_id) from the backlog - for abandoned intents or intents satisfied by a variant call. Exactly one of id/group_id is required (both/neither -> validation_failed); idempotent on already-cleared rows; not_found if no row matches. Reads go through the generic list verb (space deflected_write). The cache is MEMORY, not an execution queue - re-issue deflected writes deliberately, against the current state.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace." },
      "action": { "type": "string", "enum": ["clear"] },
      "id": { "type": "integer", "minimum": 1, "description": "Row id of a single deflected write." },
      "group_id": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Group a whole deflected batch." }
    },
    "required": ["vambrace", "action"]
  }
}
```

## 4. Migration notes (source → Qatena)

- Migration output lands in a vambrace created by the `vambrace` verb (`action: "equip"`); there is
  no separate migration database path, and `QATENA_DB` is retired (§1.9).
- Source pins → `chains` (+ blades from split points; migration script's problem, not the schema's).
- Source `pins` prose references → `reblades` rows (`name-ref` for bare mentions; `source` /
  `part-of` where the prose is structural).
- Source `open_items.refs` and `ruling_tags` → dissolved into `reblades` (the one-graph design).
- Source history → the import's birth frame: the acquired vambrace's timeline starts with its birth event only (`op` `vambrace / acquire`, §3.17); the source's own timeline is not imported — provenance of the source file.
- State registers are seeded as in §2; unknown source state strings are a migration error, not a silent passthrough.

### 3.21 `intention`

`intention` is the write surface for the intention space (SPEC 3.21). Actions: `put` /
`rename` / `detach` / `attach` / `move` / `delete`; only `put` can mint the entity — the other five
address existing intentions (a fresh `move` destination is the exception: an unresolvable
`to_intention` NAME is minted via an `intention / put` ride-along).

Every call mints a `write_id` (row or not, §1.5); the
per-action `history` rows follow the one-verb mint law (§3.17): `put` claims the
entity row (a no-op upsert claims none), `rename` claims one row, `detach`
claims the membership-event row UNDER THE INTENTION (the subject, ruling
2026-12-06), `attach` claims its MIRROR membership-event row, `move` claims ONE
membership-event row per moved chain UNDER THE SOURCE intention, and `delete` claims the forensic row. A no-op action is a
zero-event write: no `history` row, no refs, no bump.

The visit-3 spin-out
(put + delete + rename + detach + attach, ruled 2026-12-06; move joined as
the visit-3 extension):
the put's AND the rename's payload ride 1:1 in `historical_intentions`
(the wide snapshot: the name + no_autolink -- the entity's entire content surface (the
name slot is `intention_name_ordinal` since walk 1, pass 3, user rulings
2026-12-19); the subject is derived from the anchor, so the table carries no
intention_id; the chain_put / chain_split ride-along mints land there
too; the rename's post-image -- the new name + the traveling flag --
rides the SAME table), the detach's AND the attach's chain endpoints ride
`historical_chain_intention_map` (the non-subject endpoint -- the
subject is the intention, ruling 2026-12-06), the move's TWO non-subject
endpoints (the mover + the destination) ride `historical_intention_moves`
(the subject is the SOURCE intention), and the delete mints NO
family row (replay re-fires delete by uuid off the anchor).

- `put` — open_item-style presence-masked upsert by name. `intention_id` takes precedence and must
  agree with a supplied `name` (an id-addressed put is not a rename — rename is the
  name-change path; disagreement is `validation_failed`). A missing/empty name plus an
  `intention_id` that does not resolve is `not_found`: a nameless put can never mint. A
  name-addressed put whose name already resolves is idempotent (no clobber, no error)
  and its response ALWAYS carries the `created` marker (true on a fresh mint, false on a
  found one). Fields, presence-masked: `no_autolink` (0|1, default 0 on mint). A minted or renamed no_autolink=0 intention
  enters the autolink alias registry automatically (the registry reads live rows); a
  no_autolink=1 intention is excluded entirely (exact-mint and candidate both silenced —
  1.6). Returns the intention record + the minted write id.

- `rename` — address by `intention_id` (takes precedence) or `name`; `new_name` required; mints
  the `name` row (old→new, §3.17). Case-insensitive collision with ANOTHER intention
  is `duplicate_name` (self excluded — a rename onto the current name is a zero-event
  write). Only the name column (`intention_name`) changes: the membership rows and the `no_autolink` flag
  travel (membership is keyed by intention id); a no_autolink=0 intention aliases under
  the new name automatically. Returns the record + write id.

- `detach` — required `chain` (id or name string) + the intention addressed by `intention_id` /
  `name`. Deletes the membership row if present. Idempotent: the response carries
  `detached: true|false`; a no-op is a zero-event write (the `write_id` is minted but
  unrecorded — no `history` row, no refs). An actual removal moves the owning chain's
  `updated` and mints ONE membership-event row on the INTENTION (the subject —
  user ruling 2026-12-06;
  `op` `intention / detach`, the moved chain riding `historical_chain_intention_map`,
  per §3.17) — the intention's entity row is untouched. Unknown
  intention or unresolvable chain is `not_found`. Returns the intention record + write id.

- `attach` — required `chain` (id or name string) + the intention addressed by `intention_id` /
  `name`. Adds the membership row if absent. Idempotent: the response carries
  `attached: true|false`; a no-op is a zero-event write (the `write_id` is minted but
  unrecorded — no `history` row, no refs). An actual addition moves the owning chain's
  `updated` and mints ONE membership-event row on the INTENTION (the subject —
  user ruling 2026-12-06, symmetric with detach; `op` `intention / attach`, the
  added chain riding `historical_chain_intention_map`, per §3.17) — the intention's entity row is
  untouched. Unknown intention or unresolvable chain is `not_found`. Returns the
  intention record + write id. (User ruling 2026-12-06: any recorded op needs a
  visible tool surface — attach is the standalone surface; the chain_put
  ride-along attach mints are BUILT -- each newly inserted membership mints it under the intention (2026-12-06).)

- `move` — the membership-side mirror of `blade_move` (ruled 2026-12-06): relocates chain
  membership(s) from the addressed SOURCE intention to a destination. `chain` is the mover:
  a single chain id-or-name, OR an ARRAY of them (batch move). `to_intention` is the
  destination, by id or name. `to` == `from` is a TRUE NO-OP (`moved: 0`; zero events,
  nothing bumped); a chain NOT under the source deflects `not_found` — ATOMIC: one spanning
  tx, a single bad chain fails the WHOLE call (rollback + deflection), no partial success
  (a duplicate chain in the batch trips this on the second hit); a chain ALREADY under the
  destination is a non-blocking dedupe — the detach leg runs, the attach leg no-ops, the
  move row STILL mints (no marker). A `to_intention` NAME that does not resolve is MINTED —
  an `intention / put` ride-along emitted BEFORE the move rows (payload →
  `historical_intentions`); an unresolvable `to_intention` ID (uuid format) stays
  `not_found`. Each moved chain mints ONE `intention / move` history row UNDER THE SOURCE
  intention (the subject — the membership being popped), the two NON-subject endpoints
  riding `historical_intention_moves` (`chain_uuid_ordinal` = the mover, `to_intention_uuid_ordinal` = the
  destination; NO `history_refs` mirror — outside the full-bijection subject set). A batch
  of N chains = N move rows under ONE `write_id`, `write_rank_ordinal` spanning them (the one-verb
  ruling's exception — the parameters describe discrete per-chain actions); atomic
  pass-or-fail. The core principle: a deliberate, discrete entity-relationship action mints
  its own row; an inherent consequence of an aggregate operation doesn't — `chain_merge`'s
  intention moves mint NOTHING (merge is non-destructive combination — the union is
  preservation, not relocation). Returns the intention record + write id, with `moved`
  (int: 0 for to == from, N otherwise).

- `delete` — address by `intention_id` or `name`. While member chains exist OR ruling parents exist (the ruling-parents gate
  checks SECOND — user ruling 2026-12-18), reject `not_empty`
  (the message carries the member count + a few names) and delete nothing — emptiness
  must be established by prior detaches, never asserted; there is no one-call path from
  non-empty to gone. The gate order mirrors the handler: member chains first,
  then ruling parents (a gated intention never dies by delete — its rulings
  must be detached or moved off first; the cascade trigger set stays EXACTLY
  the three delete verbs). Otherwise delete the row, claiming its one forensic `history` row
  (`op` `intention / delete`, per §3.17); returns the deleted record + write id.

The tool never touches any chain's content (blades, name); membership is its only
chain-side effect.

```json
{
  "name": "intention",
  "description": "The write surface for the intention space. Actions: put (presence-masked upsert by name; intention_id takes precedence and must agree with a supplied name; a nameless put with an unresolvable intention_id is not_found and can never mint; the name-addressed response carries the created marker; no_autolink 0|1 default 0 on mint; put mints ONE history row on the intention's own uuid (a fresh mint always - a first appearance is a change; an existing entity whose refining variables change claims one history row), a no-op put mints nothing), rename (intention_id/name + required new_name; case-insensitive collision with another intention is duplicate_name, self excluded; mints its one history row; a rename onto the own name is a no-op write without a row; membership rows and the no_autolink flag travel), detach (required chain by id or name; deletes the membership row if present; idempotent - the response carries detached true|false and a no-op still occupies its write id; an actual removal moves the owning chain's updated and mints the membership-event row UNDER THE INTENTION - the subject, ruling 2026-12-06 - op `intention / detach`, the moved chain riding the family table; the intention's entity row is untouched; unknown intention or unresolvable chain is not_found), attach (required chain by id or name; adds the membership row if absent; idempotent - the response carries attached true|false and a no-op still occupies its write id; an actual addition moves the owning chain's updated and mints the membership-event row UNDER THE INTENTION - the subject, ruling 2026-12-06, symmetric with detach - op `intention / attach`, the added chain riding the family table; the intention's entity row is untouched; unknown intention or unresolvable chain is not_found), move (REQUIRED chain by id or name, or an ARRAY of them for a batch move; the SOURCE intention is addressed by intention_id/name -- the membership being popped; to_intention is the destination by id or name; relocates chain membership(s) from the source to the destination - the membership-side mirror of blade_move; ONE row mints per moved chain, subject = the source intention, the two non-subject endpoints (the chain + the destination) ride historical_intention_moves; a to_intention NAME that does not resolve is MINTED (an intention / put ride-along, emitted BEFORE the move rows), an unresolvable ID is not_found; to == from is a true no-op (moved: 0, nothing bumped); a chain NOT under the source deflects not_found (ATOMIC - one bad chain fails the whole batched call, no partial success); a chain ALREADY under the destination is a non-blocking dedupe (the detach leg runs, the attach leg no-ops, the row still mints); the response carries moved), delete (rejects not_empty while member chains OR ruling parents exist; nothing is deleted -- intentions are valid ruling carriers, user ruling 2026-12-18). Only put mints the entity row (move's fresh-destination mint is a put ride-along). Returns the intention record and the minted write id.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": {"type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."},
      "action": {"type": "string", "enum": ["put", "rename", "detach", "attach", "move", "delete"]},
      "intention_id": { "type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Intention uuid. Takes precedence over name." },
      "name": {"type": "string", "minLength": 1, "description": "Intention name (creation key on a put mint; addresses the intention otherwise)."},
      "new_name": {"type": "string", "minLength": 1, "description": "rename only: the new name."},
      "chain": {"anyOf": [{"type": "string", "minLength": 1}, {"type": "array", "items": {"type": "string", "minLength": 1}, "minItems": 1}], "description": "detach/attach: a single member chain, by id or name. move: a single chain OR an array of them (batch move), each by id or name."},
      "to_intention": {"type": "string", "minLength": 1, "description": "move only: the destination intention, by id or name; a NAME that does not resolve is minted (an intention / put ride-along), an unresolvable id is not_found."},

      "no_autolink": {"type": "integer", "enum": [0, 1], "description": "put only: presence-masked; default 0 on mint. 1 = excluded from the autolink alias registry entirely."}
    },
    "required": ["vambrace", "action"]
  }
}
```

### 3.22 `ruling`

The write surface for the ruling space (§2 DDL). A ruling sits under one or more
**parents** (chains / blades / open items / intentions — addressed by UUID;
blades have no name, so resolution is single; a ruling is never a valid parent;
intentions became valid ruling carriers — user ruling 2026-12-18) via `ruled-at` reblades,
direction **parent → ruling**, ordered per parent in `ruling_order` — the **fourth
ordering axis** of the store, with the `blade_order` machinery verbatim. Rulings are
never autolink targets (§1.6). **No state-machine logic of any kind**: `state` is a
plain value validated against the `ruling_states` register (default `active` on
mint); `force1` is the sole death gate.

**The reblade closure.** Ruling parentage lives in the `ruling` verb family and the
structural verbs, never the public reblade surface: `reblade_put` / `reblade_delete`
with kind `ruled-at` are rejected `protected_kind` and deflected (the guard sits at
the public dispatch, so a `batch` op of the kind fails the batch — rollback +
deflection; the ruling handlers' internal edge path is unaffected). The kind is
dropped from `reblade_put`'s schema enum and kept in the read enums (§3.15 /
§3.16). Every `ruled-at` edge operation thus has a closed account: the four actions
below + the split's clone / move rows + the merge's relink.

**Actions** (`action: "put" | "move" | "detach" | "delete"`; any other action fails
`unsupported_action`):

- **`put`** — `{name, state?, body?, parents[]}`: presence-masked upsert by name
  (`ruling_id` takes precedence and must agree with a supplied name; a nameless put can
  never mint). `parents` = UUID array, deduped silently — **REQUIRED on a fresh
  mint** (a free-floating ruling cannot exist), **optional on an update** (a found
  ruling already has at least one parent: supplied = upserts fresh edges, absent =
  no parentage change). A fresh mint = ONE primary row; a row-changing update
  (a content column OR a gained parent) = ONE row; a no-op = ZERO rows. Parent
  edges are disk-only `ruled-at` reblades (unclaimed — replay re-fires the
  put); a gained parent appends a `ruling_order` slot. Recording (redesign
  2026-12-20, revised by user ruling 2026-12-26): the put's face splits across
  tables — the BODY (name/state/body)
  rides `historical_rulings` ONLY when the body is involved (a fresh mint
  always; a parents-only put claims ZERO family rows), the PARENTAGE rides
  `historical_ruling_admin` as gained-parent rows — ONE per GAINED parent
  (extra NULL; re-supplying an already-held parent records nothing —
  user ruling 2026-12-20), anchored on the put's own row. `updated` bumps
  only on an actual content change (parentage is not content). Response: the record
  (non-null fields), its post-verb live `parents`, the `created` marker on the
  name-addressed path, and the minted `write_id`.
- **`move`** — `{ruling_id/name, to_parent}`: the 1:1 parentage transfer — requires
  **EXACTLY one** live parent (multi → `validation_failed`; the batch
  remove-then-add footgun on the public surface is gone with the closure), ONE row
  (`ruled-at` old→new, `op` `ruling / move`); a move onto the current parent is a
  TRUE no-op (zero events, no order churn). The cascade is NEVER invoked — a
  transfer is not a death. Recording (redesign 2026-12-20, revised by user
  ruling 2026-12-26): the transfer rides ONE
  `historical_ruling_admin` row (`parent` = moved-from, `extra` = moved-to) and
  NOTHING else — the reorder face is RETIRED (BASE token `ruling / move`; the
  departed parent's gapless renumbering re-derives on replay by re-firing the
  verb; the moved-to parent is always a tail append). The `rulings` row is
  unmodified (no `updated` bump).
  Response: the record, its post-verb live `parents`, and the minted `write_id`.
- **`detach`** — `{ruling_id/name, parents[]}`: pops the ruling off the listed parents
  **without destroying the ruling itself**; ONE history row (the per-parent fan-out moved OUT — redesign
  2026-12-20, revised by user ruling 2026-12-26: N `historical_ruling_admin`
  rows, one per popped parent — `parent` = popped, `extra` NULL — and NOTHING
  else, the reorder face RETIRED — BASE token); a listed parent that is not
  live is a no-op pop (no row, no error). The **orphan rescue**: a detach that
  would leave the ruling with ZERO live parents lands it — in the one spanning tx,
  in this emission order — in the server-constant intention **`Orphaned Qatena
  Rulings`** (the holding pen): (1) the pen's birth row, minted ONLY on the
  first-ever orphanage (`intention / put`, seeded no_autolink=1 — the
  backbone pattern; afterwards a true no-op; a user intention bearing the
  name is adopted via the lookup — user ruling 2026-12-18; an empty pen
  stays deletable and self-heals on the next orphanage); (2) the rescue row
  (`ruled-at` NULL→pen, `op` `ruling / put` — the clone row's exact shape: a
  parent-gain) + the disk edge + the pen's `ruling_order` slot, minted ONLY on an
  actual parent-gain (an already-live pen stands and is not re-minted) — the preemptive put
  records its OWN `ruling / put` row + a gained-parent admin row for the pen
  (user ruling 2026-12-26); (3) the detach itself — its ONE history row + the
  N admin rows. The ruling is never parentless at any point (the would-orphan
  condition is state-derivable at the boundary: replay re-derives the rescue
  identically). When the rescue fires the pen is the **last word**: a detach
  listing the pen AND the last other parent EXCLUDES the pen from the effective
  detach set (its re-addition stands — no P→NULL row for a parent that ends the
  verb live). **Refusal**: a detach listing the pen as the ruling's SOLE live
  parent is refused `not_empty` and deflected — with exactly one parent, `ruling`
  `delete` `force1` is the verb that finishes the job (the drain). Response: the
  record, its post-verb live `parents`, an `orphaned` marker naming the pen when
  the rescue fired, and the minted `write_id`.
- **`delete`** — `{ruling_id/name, force1?}`: the **default REJECTS** `not_empty`,
  returning ALL live parent UUIDs (refusals are deflected; the list is the
  information). `force1` succeeds iff **exactly one** live parent — the ruling +
  its last edge die (the edge removal is verb-inherent, disk-only), exactly ONE
  forensic row (`name` v→NULL, `op` `ruling / delete`); `force1` is the **sole
  death gate** (`detach` structurally cannot reach the zero-parent state — the
  rescue inserts first). The sole slot drops on the LIVE side (the gapless
  renumbering re-derives on replay by re-firing the delete — the reorder set
  is RETIRED, user ruling 2026-12-26, BASE token); the death claims NOTHING
  beyond the forensic row — no family row, no twin row, no admin row.
  Incoming reblades of other kinds are preserved and reported.

**Ordering.** Live `ruling_order` (main db): a slot is appended per parent
(`put` / gained parent / rescue / split clone), dropped per detached parent,
dropped + appended on `move`, dropped on `force1`; `chain_split` appends to the
new chain (clone) / swaps (`move_rulings`) / touches nothing (`stay_rulings`);
`chain_merge` relinks the fold's slots onto the survivor appended in relative
order (a `(survivor, ruling)` pair already in the survivor's sequence keeps its
position); the three delete verbs sweep a dying parent's whole sequence (no FK —
the parent is polymorphic; intention delete GATES on ruling parents — user
ruling 2026-12-18 — so it never sweeps).

Sidecar: the twin `historical_ruling_order` is RETIRED AND DROPPED (passes
1-5, user ruling 2026-12-26 — §3.17); the parentage events ride the
`historical_ruling_admin` log (append-only, anchored, outside the bijection
subject set — §3.17) — the COMPLETE parentage record: put (gained parent,
extra NULL — re-supplying an already-held parent records nothing) / move
(moved-from, moved-to) / detach (popped, extra NULL); `ruling / delete` mints
NO admin row. A parent that ends a
verb empty contributes no ordering rows.

**Cascades.** A ruling left with zero live `ruled-at` parents dies — inherent,
unclaimed, re-derived on replay. **Trigger set: EXACTLY the three delete verbs**
(`chain_delete` incl. its cascade blades, `blade_delete`, `open_item` `delete`);
each response reports the killed child rulings (`killed_rulings`, uuid + name). A
split is not a death; a transfer is not a death; the orphan rescue structurally
prevents `detach` from producing the zero-parent state. **Mixed-parentage
immunity** (user ruling 2026-12-18): chain ops (the split's dispositions, the
merge's relink, a delete's cascade) act on a ruling via its CHAIN parent edge
only — an intention parent is never cloned / moved / relinked / killed by
a chain op (a mixed ruling survives its chain's delete via the intention
parent); and intention delete GATES on ruling parents (the second gate), so a
gated intention never joins the trigger set by dying.

**Host-side `rulings` array.** `chain_put` / `blade_insert` / `open_item` `put`
take an optional `rulings` array: entries upserted by name, each fresh entry =
one `ruling / put` ride-along row FOLLOWING the host's primary row (array order)
+ a disk-only host→ruling edge + a host `ruling_order` slot; an existing entry's
`state` / `body` change claims one history row, AND a FRESH host edge (a
parent-gain) claims one too -- the unchanged entry + fresh-edge case claims
`ruling / put / parent`, mirroring the standalone parent-gain (the
uniform-shape fix, user ruling 2026-12-27); only an entry with NEITHER change
is a deduped no-op. A fresh edge's parentage face is ONE admin row (the gained
parent = the host, extra NULL), anchored on the entry's own row -- every
fresh-edge entry claims one now (the twin's placement face retired in its
favor; the block-anchor fallback gone, user ruling 2026-12-27). (The symmetry: rulings are created
by name, host side; the `ruling` put's `parents` are parent ENTITIES, by UUID.)

```json
{
  "name": "ruling",
  "description": "The write surface for the ruling space. A ruling sits under one or more parents (chains / blades / open items / intentions) via `ruled-at` edges, ordered per parent (the fourth ordering axis). Actions: put (upsert by name; parents = UUID array -- REQUIRED on a fresh mint, optional on an update (a found ruling already has a parent), deduped, each a chain / blade / open item / intention; fresh = one primary row, a row-changing update (a content column OR a gained parent) = one row, a no-op = zero rows; parent edges are disk-only and mint nothing), move (the 1:1 parentage transfer: requires EXACTLY one live parent, one history row + one admin row recording the transfer (moved-from -> moved-to); a move onto the current parent is a true no-op; the batch remove-then-add footgun is gone with the reblade closure), detach (pops the listed parents WITHOUT destroying the ruling; one history row per call + one admin row per detached parent, param order; a detach that would leave ZERO live parents is ORPHAN-RESCUED in the same transaction into the server-constant intention 'Orphaned Rulings' (the pen is born only on the first-ever orphanage; the response carries the orphaned marker); popping the pen as the SOLE live parent is REFUSED not_empty - with exactly one parent, ruling delete force1 is the verb that finishes the job), delete (default REJECTS not_empty returning ALL live parent UUIDs; force1 succeeds iff EXACTLY one live parent, minting exactly one forensic row - the sole death gate). Rulings are never autolink targets, and kind 'ruled-at' is protected on the public reblade surface (reblade_put / reblade_delete with it are rejected protected_kind and deflected). A parent that ends a verb empty contributes no ordering rows. Returns the ruling record, its post-verb live parents, and the minted write id.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "vambrace": {"type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."},
      "action": {"type": "string", "enum": ["put", "move", "detach", "delete"]},
      "ruling_id": {"type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "Ruling uuid. Takes precedence over name."},
      "name": {"type": "string", "minLength": 1, "description": "Ruling name (the creation key on a put; addresses the ruling otherwise)."},
      "state": {"type": "string", "enum": ["active", "corrected", "deferred", "final", "obsolete", "proposed", "rejected", "retracted", "superseded"], "description": "put only: presence-masked; default active on mint; validated against the ruling_states register (a plain value - no transition logic)."},
      "body": {"type": "string", "description": "put only: the ruling's body."},
      "parents": {
        "type": "array",
        "items": {"type": "string"},
        "minItems": 1,
        "description": "put: the ruling's parents (chain / blade / open-item / intention UUIDs, deduped; REQUIRED on a fresh mint, optional on an update). detach: the parents to pop (rows mint in param order)."
      },
      "to_parent": {"type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$", "description": "move only: the target parent uuid (a chain / blade / open item / intention). A 1:1 transfer - the ruling must carry exactly one live parent."},
      "force1": {"type": "boolean", "description": "delete only: permit the death iff the ruling carries EXACTLY one live parent; the default refusal returns the live parent list."}
    },
    "required": ["vambrace", "action"]
  }
}
```

## 5. Open items

1. **UUID storage → `BLOB(16)`** — DEFERRED (ruled 2026-12-02): storage stays `TEXT(36)` until the features get properly fixed up — text verifies cleanly in a regular db viewer; binary blobs would not render well. Storage-only change; the tool surface is unaffected either way. Not a scheduled finalizing step.
2. **Agent-authored entries — RESOLVED (2026-11-28)**: settled as the strata/context-view model. Entryless chains are the registered-name layer: reblade endpoints with globally unique names (one surface string = one referent; strata are memberships, not separate referents). Stratum intentions are seeded context views: seeding is SERVER DEFAULT behavior, not a request parameter — the original `seed` parameter (a per-vambrace list of intention names, no hard-coded set) is REMOVED (2026-11-30); `equip` will mint the backbone strata as a server constant, each with `no_autolink=1`, excluding it from the autolink alias registry entirely (the exact-mint and the candidate suggestion are both silenced). The constant-set minting is BUILT (user rulings 2026-12-24/25): the 9 seeded terms -- Characters, Glossary, History, Locations, Notes, Organizations, Plot, Systems, Themes (plain names -- the tag was rejected: it erroneously reintroduced the Terms space the no_autolink flag replaced) -- each `no_autolink=1`, minted at equip as their OWN `intention / put` events; `acquire` guarantees them through a seed pass (the seeded registers by INSERT OR IGNORE — the op vocabulary excluded, history is not transported — and the backbone intentions via the normal put path: create-if-absent / no-op-if-flagged / flip-on-collision). The orphan pen is NOT a seed (user ruling 2026-12-25): it is born on the first-ever orphanage. Ad-hoc working sets are plain intentions minted lazily on first filing. Autolink stays flat and wide: an exact name match mints a name-ref reblade automatically inside blade_insert/blade_edit; candidates are returned but never linked; every non-name-ref kind requires an explicit reblade_put. Known boundary: cross-stratum homonyms (the same string carrying a different referent per stratum) are not representable under global name uniqueness; the named future option is stratum-scoped matching (recorded, not built). v1's timeline is system-minted only.
3. **FTS5 for `search`** — only if LIKE-probe latency ever matters at this scale; if built, as a vambrace toggle (index tables in each `<key>.db`, maintained by the write verbs).
4. **`terms` entity disposition** — RESOLVED: the space is dropped (DDL, autolink union, space enums, mythos eight → seven spaces — the later proper-logs build dropped `logs` from mythos: seven → six); a concept is a messy multi-fact closure the agent needs whole, or it invents from statistically likely priors, and that shape is a chain's (facet per blade, relations as reblades, `follow` traverses the closure, name-ref autolink targets the chain by name). Replacement, three layers: **chains** crystallise one idea; **intentions** are context views — seeded permanent strata (chosen per-vambrace at equip) plus ad-hoc working sets minted on first filing, the many-to-many membership with chains *being* the strata mechanism; **reblades** connect. A name with no body of its own is an **entryless chain** (`chain_put` with a name only) — registered name and reblade endpoint; the shallow registry view is `list(space="chain", filter={"intention": <stratum>})`. Matching: names are globally unique (one string = one referent), the alias union is flat and wide, exact matches mint name-refs automatically inside `blade_insert` / `blade_edit`, candidates are returned never linked, every non-name-ref kind is an explicit `reblade_put`; a cross-stratum homonym (one string, different referents) is the recorded boundary — stratum-scoped matching is the future option, not built.
5. **Verb terminology: `furnish` → `supply`, `autoexport` → `resupply`** — DECIDED 2026-11-28, not started: the one-shot export action `furnish` and the autoexport registration surface (table + register/deregister actions) are renamed to `supply` / `resupply` across the project (tool schemas, server, docs, tests, gitignored harness).
6. **Rulings: own space vs intention-space** — RESOLVED (2026-12-04, built 2026-12-04): OWN SPACE via the `ruling` tool (the 22nd tool, §3.22) — the write surface for the `rulings` entity space (per-ruling parentage under chains / blades / open items via the `ruled-at` kind
(intentions joined the parents vocabulary — user ruling 2026-12-18), per-parent `ruling_order`, the orphan rescue, the reblade closure, the three-site cascade). The intention-fold alternative (a "rulings" intention with states as blades under a seeded ruling-state chain) is out.
