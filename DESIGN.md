# Qatena Design

SQLite-based note storage for local AI agents, tailored to the freeform needs of complex personal creative projects.

## Goal

Build **durable, itemizable, addressable, and malleable** note storage:

- **Durable** — SQLite-backed, local-first, crash-safe writes; safe for agents to touch repeatedly.
- **Itemizable** — notes decompose into individually addressable units (blades) that can be created, edited, moved, and deleted.
- **Addressable** — first-class cross-references between notes and blades that agents can create, follow, and traverse.
- **Malleable** — schema and structure are not frozen; notes can be split, merged, and restructured without migration pain.

## Terminology

### Core terms

The five nouns of the data model itself - the chain-weapon theme a note is built from: routing (vambrace), grouping (intention), content (chain/blade), and cross-reference (reblade).

| Term | Meaning |
|---|---|
| **vambrace** | the per-project routing key: the UUIDv7 minted by the `vambrace` verb (action: equip), naming the project's database file `<key>.db` in the armory dir - every routed call is addressed by it |
| **intention** | a category; the view layer of the note space. Many-to-many: a chain can belong to **any number of intentions** (including zero), and an intention can contain any number of chains - overlapping is the design. Membership is chain-only |
| **chain** | the unit of note (the source system's "pin") — a header plus ordered blades plus intention membership |
| **blade** | an individually addressable unit of a chain's body (the source system's "bullet") |
| **reblade** | a typed, UUID-addressed link between entities |

### Auxiliary terms

Everything else peculiar to the project: the armory and its lifecycle (saga, waylaid), the creation and export paths (equip, acquire, furnish, stack, mythos), and the failed-write cache (deflected write).

| Term | Meaning |
|---|---|
| **acquire** | the key-less second creation path: imports a mythos snapshot file as a NEW vambrace - the minted key is the armory's, the file's carried key is provenance; entity UUIDs preserved, the birth frame (the birth event + the genesis row, one `write_id`) lands in the sidecar (§3.17) |
| **armory** | the storage dir for vambraces (default `%LOCALAPPDATA%\Qatena`, falling back to `./.qatena` when `LOCALAPPDATA` is unset; env `QATENA_ARMORY` is an optional override): the `<key>.db` file pairs (relocatable via the `move` action) and `armory.db` - the registry (each vambrace's path + saga + waylay flag + dismantle count; the record of location and the saga-conflict ground truth); the `vambrace` tool is "the armory verb" - its 12 actions govern the dir |
| **deflected write** | a failed content-write call parked in the per-vambrace `deflected_writes` cache (verb + canonical args + error): memory for the next session, not an execution queue - `replay` is rejected; an identical successful write auto-clears its rows in-transaction; read via `list` (space `deflected_write`), erased by the `deflected_write` tool |
| **equip** | the key-less `vambrace` action that births a vambrace: mints a UUIDv7, instantiates `<key>.db` in the armory dir, bootstraps the schema, and returns the key; optional `saga` names it at birth |
| **furnish** | the one-shot export action: renders an export to a file immediately (one call, one file, no bookkeeping), opening the vambrace **read-only** - no register row, no `history` row, no stored signature; `root` selects the scope (a live stack root, or the literal `mythos`) |
| **mythos** | a whole-vambrace snapshot: all six entity spaces + meta (saga when set), in the furnish/acquire codec (md/csv/json/ndjson); the special `furnish` root and the only shape `acquire` imports; deliberately excludes deflected_writes (memory, not truth), autoexport_registers (machine-local config), and the history layer (the timeline is provenance of its file, not snapshot data) |
| **saga** | the human-facing name of a vambrace; stored in the database itself (the meta `saga` row) — the source of truth, travels with the file; mirrored in the armory registry, which is the saga-conflict ground truth; conflict-checked case-insensitively across live + waylaid |
| **stack** | the downward closure of a live root over intention → chain → blade - the unit `furnish` exports and `register_autoexport` watches; its **endpoint set** `E` = the root UUID + every chain UUID + every blade UUID in the stack, the filter set for the reblade layer |
| **waylaid** | a vambrace suspended via its armory-registry flag (`waylay` is flag-only — the file never moves; the `<armory>/waylay/` subdir is retired): exports inert; the lifecycle state lives in the registry row's `waylaid` flag — live (NULL) / waylaid (timestamp) / gone (dismantle request 3) |

Themed after a chain weapon system in the project that prompted this design. The relational model (overlapping intentions, first-class blades, UUID reblades) intentionally goes beyond what the old markdown/filesystem system could express.

## Identity and addressing

- Immutable **UUIDv7 key IDs** are the identity for all tracked entities: chains, blades,
  intentions, open items, rulings. The sidecar timeline's dense integer `history_ordinal`
  (per event) and internal lookup registers are the exceptions; the timeline's `write_id`
  is a UUIDv7 minted per request (§3.17).
- The naming passes disambiguated the storage columns family by family, under the naming
  convention ("ids that are uuid-based can retain the '<thing>_id' moniker"):
  - the entity-PK stage (user ruling 2026-12-18): `chains.chain_id` /
    `intentions.intention_id` / `blades.blade_id` / `open_items.open_item_id` /
    `rulings.ruling_id`;
  - the API pass (user ruling 2026-12-20) renamed the surface to match: the write verbs
    take and return the type-specific ids -- `chain_id` / `blade_id` / `intention_id` /
    `open_item_id` / `ruling_id` -- while `get`, the investigatory probe across the whole
    uuid space, keeps the bare `id` and always returns a top-level `space` key naming the
    resolved type; `list` items carry `<type>_id` (the caller supplies the space).
  - the `<thing>_name` family (user rulings 2026-12-18, checkpoints e1eada9 / 6fcdac4 /
    74e7a36 / 674b73c): `chains.chain_name` / `intentions.intention_name` /
    `open_items.open_item_name` / `rulings.ruling_name`, plus the state registers' PKs
    `open_item_states.open_item_state` / `ruling_states.ruling_state` (FK clauses
    retargeted) -- under the STANDING RULE "unless explicitly mentioned for whatever
    reason, the column renames apply to their live AND historical tables" (the four
    twins renamed with their live tables); the `name` key genuinely stays through the
    API pass -- a name is not an id.
  - the `<thing>_body` family (user rulings 2026-12-18, checkpoints 3d5cab1 / 51de42c /
    6e21b22): `blades.blade_body` / `open_items.open_item_body` / `rulings.ruling_body`
    -- with the twins `historical_blades.blade_body` (the former `blade_text`, an early
    disambiguation the user resolved after verifying it mirrors `blades.text`) /
    `historical_open_items.open_item_body` / `historical_rulings.ruling_body`; the
    `text` / `body` keys likewise stay.
- WALK 2 (user rulings 2026-12-19) ordinalized the uuid legs: every entity PK +
  entity-reference uuid column became `<thing>_uuid_ordinal` (FK onto the registries
  `uuids` live / `historical_uuids` sidecar -- the self-contained-lookup pattern, per-db;
  lockstep registration at mints; the resolvers `_main_uuid_ordinal` /
  `_history_uuid_ordinal`); the sidecar family-car columns carry NO FK (the history-car
  rule) while the TIMELINE tables (`history` / `history_refs`) carry FKs (the op-3
  shape); the sidecar carries `historical_ops` (the seeded op-token register: 28 rows
  as of the ruling build — base tokens plus the surviving qualified pairs
  `blade / insert simple|reordered` + `ruling / put full|body|parent`; the
  op-qualifier arc, rulings 2026-12-24..26; `history.op_id`).
- THE PATTERN (the x_id ruling -- "retain rendering as x_id where it already exists.
  That's the actual key that's being interacted with from the outside"): VIEWS + render
  boundaries keep the EXISTING external keys rendering uuid STRINGS via registry JOINs;
  uuid-addressed WHEREs are uuid-gated subselects; renderers skip the ordinal key; the
  API surface was UNCHANGED during that pass -- the write verbs' bare `id` keys were
  renamed to the actual types by the later API pass (2026-12-20, above).
- UUIDv7 gives creation-time ordering and global uniqueness without a central counter.
- **Core key identity is UUIDv7-STRICT** (user ruling 2026-12-28, 3da69b6): every uuid-shaped
  pattern checker site validates the version nibble, not just the 36-char lowercase shape —
  "core key identity" must not be sloppy, and every tracked uuid is a minted UUIDv7. ONE
  reference (`^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$`) across all of
  it: the entity-id schema properties on BOTH surfaces (the standalone schemas + the batch
  `args_<verb>` blocks — TWO-PLACE), the `vambrace` routing key, and the compiled runtime
  checkers (`verbs._UUID_RE` at the six verb-site shape checks, `server._ANY_UUID_RE` at the
  furnish root gate — its former any-version / any-case looseness retired: its rationale died
  once every tracked uuid is v7). A wrong-version uuid is therefore `validation_failed`, never
  `not_found`. The schema patterns are CLIENT-SIDE ADVISORY (the MCP client enforces them; the
  server does not re-validate schema patterns at runtime) — the compiled checkers are the
  runtime enforcement points, and all of them are pinned.
- **Names are aliases, not identity**: every named entity carries a human-facing name that is queryable and renameable. Nothing structural references a name.
- **The epithet is NOT an alias** (user ruling 2026-12-28): a blade's optional key-like
  working-reference label — stored normalized (`blades.blade_epithet_ordinal` → the
  `epithets` register; verb-assigned growth, NOT seeded), UNIQUE per chain,
  CASE-SENSITIVE (the deliberate house-NOCASE break). NOT summonable: no
  alias-registry entry, no name-ref target, no name-based resolution — addressing
  stays uuid + position. Purpose: an easier JSON import path (the
  nested/intermediate-key mapping is out of scope — later JSON-import scaffolding).
- Reblades reference immutable UUIDs only, so renames, splits, merges, and blade rewrites are **reference-neutral**.

## Interface layer

A **stdio MCP server** (goose extension). The tool surface is **verb-level**: a small
number of well-shaped, composite, batch-capable operations — one logical operation is
one call, not raw data access.

Rationale: LLM round-trips dominate cost; tool count has recurring context cost (goose
performs best under ~25 enabled tools); a resident server keeps DB state warm across
calls.

Where an entity's operations naturally form a set, they consolidate into **one verb
with an `action` parameter** rather than separate verbs — armory control does this
today (`vambrace`), and so do the `open_item` write surface (SPEC §3.19), the `ruling`
write surface (SPEC §3.22), and the `deflected_write` cache eraser (SPEC §3.20).

## Multi-vambrace routing

One server process, many vambraces: each project gets its own Qatena database file. The armory verb,
`vambrace` (`action: "equip"`), mints a UUIDv7, instantiates `<key>.db` in the armory dir
(default `%LOCALAPPDATA%\Qatena`, fallback `./.qatena`; env `QATENA_ARMORY` overrides),
bootstraps its schema, and returns that UUIDv7 as the
vambrace's **key** — every other verb call carries that key in a required `vambrace`
argument, and the server routes the call to the right file. `action: "acquire"` is the
second creation path: it imports a mythos snapshot (a whole-vambrace snapshot file) as a NEW
vambrace — the minted key is the armory's; the file's carried key is provenance.

Routing state is the ARMORY REGISTRY (`<armory>/armory.db`) — the ground truth for vambrace
behavior — so routing survives server restarts: a key routes only when its row exists and is
LIVE (a waylaid vambrace is NOT routable), and the row's `path` column resolves the db file,
so a relocated vambrace routes to its actual location. An unregistered stray file is not a
vambrace; a row whose file is gone fails closed. The lifecycle is FLAG-ONLY (the
`<armory>/waylay/` subdir is retired — `waylay` / `recover` / `dismantle` flip registry flags;
the file never moves), and the `move` action relocates a vambrace's files, updating the
registry row's path. The key rules:

- **Strict vambrace-or-nothing** — every call is routed by an explicit key.
- **No default vambrace, ever** — a default would let an un-oriented agent land in the wrong
  project's data.
- **Fail closed** — missing key → `missing_vambrace`; malformed key → `malformed_vambrace`;
  key with no registry row (or a waylaid row) → `unknown_vambrace`. The server never silently
  creates or falls back.

## Furnish

The `furnish` vambrace action renders an export to a file immediately — the one-shot path:
one call, one file, no bookkeeping. The vambrace is opened **read-only**: no register row,
no `history` row, no stored signature is written, and the file lands atomically (temp file +
`os.replace`). `root` selects the scope: a live stack root, or the literal `mythos`.

**The stack.** A stack is the downward closure of a live root over intention → chain →
blade:

- root = **intention** — the intention + every member chain + every blade of those chains
- root = **chain** — the chain + its blades (in `blade_order`)
- root = **blade** — the blade itself (a leaf; its parent chain appears in the `md` output
  as presentation context only)

Four codecs render the same stack: `md` (human), `csv` (flat), `json` and `ndjson`
(machine).

**The blade epithet rides every rendering** (user ruling 2026-12-28, 26691cf): a blade's
optional epithet is exported alongside its body — the file mirrors the API's
`{blade_epithet, blade_body}` — and a blade WITHOUT one renders exactly as it always did (the
common case: no key, an empty cell, no comment line). The export-local key is `epithet`: the
payload's own vocabulary, where `text` is the body key.

- `json` / `ndjson` — the key is present ONLY when the blade carries an epithet
  (key-present-only-when-set, the reblade-`note` convention)
- `csv` — an `epithet` column after `text`
- `md` — an `<!-- epithet: X -->` field-comment line under the blade

The root `name` of a blade root stays the blade's TEXT: the epithet is a working label, not an
alias (Identity and addressing, above).

**The reblade layer.** An optional `reblade_fidelity` (`none` | `in` | `out` | `both`,
default `out`) selects which reblade rows the file carries, against the stack's
**endpoint set** `E` = the root UUID + every chain UUID + every blade UUID in the stack.

Rows are carried as **dead identifiers** — `{src, dst, kind}` + `note` when present —
fetched in one query over `reblades` (the kind VALUE rendered via the `reblade_kinds`
register JOIN — normalization step 2). Endpoints are never resolved or traversed, so
no mode can pull referenced content into the export: every export is bounded and
non-recursive by construction.

- `none` — no reblade rows
- `out` — rows with `src` in E (the stack's outbound references) — the default
- `in` — rows with `dst` in E (backlinks: outside → inside)
- `both` — rows with either endpoint in E

Each row appears exactly once, sorted by `(src, dst, kind, note)`. Per format:

- `json` gains top-level `reblade_fidelity` + `reblades`
- `ndjson` appends `{"space": "reblade", "src", "dst", "kind"(, "note")}` lines after
  the entity lines
- `csv` is `space,uuid,name,src,dst,kind,pos,text,epithet,note` (reblade rows leave
  `uuid`/`name`/`epithet` blank)
- `md` renders outgoing rows as `<!-- kind -> dst -->` comment lines under the owning
  entity (plus `<!-- note: ... -->`), and `in` / `both` add a trailing `## Inbound`
  block of `- src [kind] -> dst` rows — in `both`, a row with both endpoints inside
  the stack renders exactly once (under its `src` owner), never duplicated into the
  block

Liveness caveat: the file carries reblade identifiers, not endpoint liveness — a
deleted external endpoint leaves its UUID in the file until the reblade row itself
changes.

**The mythos root.** `root` may instead be the literal `mythos`: the whole-vambrace
snapshot, payload `{exported_at, key, saga?, spaces: {chains, blades, reblades,
intentions, open_items, rulings}}` — all six entity spaces in the bare-record
vocabulary (NULLs omitted), plus the meta: the `key` is the source vambrace's key
(provenance, not identity — `acquire` mints a new one) and the `saga` from meta
(omitted when unset).

Excluded by design: `deflected_writes` (declared memory, not truth) and
`autoexport_registers` (machine-local config; an acquired vambrace starts with none).

One codec, two directions: the same `md` / `csv` / `json` / `ndjson` render serves
`furnish` (root = `'mythos'`) out and `acquire` in; a mythos round-trip is identical
in all four formats except `exported_at`, the new key, and the acquired db's birth
(write 1 + its genesis row). The BLADE EPITHET round-trips LOSSLESSLY (user ruling
2026-12-28, 3da69b6): the blade record carries `epithet` when set (NULLs omitted), the `md`
codec renders AND parses it back as a field comment, `csv` carries it in its column (`extra`
staying the lossless carrier), and `acquire` restores it into `blade_epithet_ordinal` through
the verb-assigned register growth. `reblade_fidelity` is inapplicable to mythos (the whole
db is the scope) and is rejected if supplied.

Autoexport (below) is this same render, kept current by the server.

## Autoexport

Autoexport builds on furnish: a **register** names the same furnish export — a stack root,
a destination file, a format, a reblade layer — plus a stored signature, and the server
keeps the file current instead of rendering once.

After every committed write (one post-commit check in the server's routed write path;
`batch` = one check for the whole transaction; read verbs and the register / deregister
actions themselves are excluded), each active register's **stack signature** is compared
against its stored `last_sig`.

The signature is a stable content-only hash over the ordered stack and the register's
reblade layer: `(root uuid, root space, root name, fidelity mode)` + per chain
`(uuid, name, sorted intention names, [(blade uuid, text, epithet)] in pos order)` + the sorted
reblade rows (SPEC 3.18). The epithet is signed alongside the text (user ruling 2026-12-28: it
is CONTENT — an epithet-only change must re-export; absent signs as `""` so the canonical form
stays uniform), so an existing register whose stored `last_sig` predates the change re-exports
once on the next write — self-healing, no migration.

On change, a detached child process (`python -m qatena.autoexport <vambrace> <root>
<path> <format>`) re-reads committed truth and re-lands the file with the exact furnish
render — so the file is always the current truth while the tool return stays fast:
change identification stays in the server process, file writing in the side process.

**Why signature-diff** (rather than extending the per-write transaction footprint): the
footprint would need every write handler to record every structurally-relevant UUID —
membership changes, blade re-parenting, membership unions in merges — fragile by
construction. A bounded read of the stack is *provably* correct for "did the stack change,
in any way" and costs nothing measurable at this scale.

Timestamps, `history` rows are excluded, so no-op upserts don't re-export — but a chain
refiled into / out of a registered intention does (membership is content), and the
chain's own register re-exports too (its intention list is in its signature). A blade
root's stack is `(uuid, text, epithet)` only, so moving a registered blade between chains does
not re-export it (a move changes no reblade row).

**The fidelity mode is signed.** Changing the register's `reblade_fidelity` re-exports, and
a reblade write re-exports exactly the registers whose mode includes the row's direction —
an outside → inside write never re-exports an `out` register; an inside → outside write
never re-exports an `in` one. Renaming an external endpoint re-exports nothing (no endpoint
name is carried).

Registration does a **synchronous first export** (the response reports the initial
write); a failed first export keeps the register with `last_sig` NULL, so the next
write to the vambrace re-exports.

The child process opens the vambrace **read-only** (re-reading its own register row
first — absent, i.e. deregistered in flight, is a clean no-op: no file write, no
`history` row), then does exactly one small read-write transaction (store `last_sig` /
`last_emitted` — no `history` row: the register's row records the event; re-exports
are sig-gated) — the one sanctioned exception to the server-as-sole-write-surface
rule. A failed export leaves the signature stale, so the next changed write
re-triggers: self-healing with no queue or retry bookkeeping.

**Lifecycle.** Upsert on identity `(root, emit_path)`: re-registering the same root + path
with a different format or fidelity REPLACES it; fidelity is presence-masked (omitted at
creation → `out`, omitted on re-register → keep the stored value). Deregister removes the
register row only — **the exported file is left on disk**; the server never deletes user
files. Deleting a registered root (`chain_delete` / `blade_delete`) cascade-deletes its
register rows in the same transaction — a dead root can never re-trigger, and UUIDs are
never reused.

## Data model

### Core tables

| Table | Columns (rough) | Notes |
|---|---|---|
| `chains` | chain_uuid_ordinal (UUIDv7 registry ordinal -- PK, FK `uuids`; walk 2 pass C), chain_name, created, updated | Headers may be **stubs** (zero blades) |
| `intentions` | intention_uuid_ordinal (UUIDv7 registry ordinal -- PK, FK `uuids`; walk 2 pass B), intention_name, no_autolink flag | 1 = excluded from the autolink alias registry entirely |
| `chain_intention_map` | chain_uuid_ordinal, intention_uuid_ordinal (the intention side FKs `uuids` -- walk 2 pass B; the CASCADE intent covered by the delete GATE) | M2M — independent and **overlapping** groups |
| `blades` | blade_uuid_ordinal (UUIDv7 registry ordinal -- PK, FK `uuids`), chain_uuid_ordinal (FK `chains`), blade_body, blade_epithet_ordinal (FK `epithets`, NULL = absent); walk 2 pass D | `UNIQUE (chain_uuid_ordinal, blade_epithet_ordinal)` -- the per-chain epithet uniqueness (user ruling 2026-12-28), CASE-SENSITIVE via the register's BINARY equality; a collision retries verb-side with the epithet mangled to `epithet::blade_id` (the dedupe retry; the `epithet_deduped` response flag on insert/edit/move, a LIST of mangled blade ids on chain_merge) |
| `epithets` | epithet_ordinal (dense INTEGER PK, verb-assigned rowid alias), epithet (NOT NULL UNIQUE -- BINARY collation, case-SENSITIVE) | The blade epithet register (user ruling 2026-12-28): VERB-ASSIGNED growth, NOT seeded -- the register starts empty and each write registers a new distinct epithet on demand (the resolvers `_epithet_ordinal` / `_hist_epithet_ordinal`); an `acquire` import grows it from the snapshot's blades too (live db only, user ruling 2026-12-28); the sidecar carries its OWN twin `historical_epithets` -- the self-contained-lookup pattern; case-sensitivity is a DELIBERATE break from the house NOCASE (the whole-project case-sensitivity move is a separate future consideration) |
| `blade_order` | chain_uuid_ordinal, blade_uuid_ordinal, blade_pos (walk 2 pass D) | One total order per chain (gapless 0..n−1) |
| `ruling_order` | parent_uuid_ordinal, ruling_uuid_ordinal, ruling_pos (walk 2 pass E) | The fourth ordering axis: a ruling's per-parent slot list, essentially identical to `blade_order` (gapless 0..n−1 per parent); the ruling side FKs `rulings(ruling_uuid_ordinal) ON DELETE CASCADE` (item 16, user ruling 2026-12-20 — declarative only: every ruling death was already preceded by its slot rows dropping, so the cascade never fires at runtime — the slot rows BELONG to the ruling); the parent side carries NO FK — the parent is polymorphic (chain / blade / open item / intention; the `uuids` registry is the shared namespace), and the three delete verbs sweep a dying parent's slots explicitly (intention delete GATES on ruling parents — user ruling 2026-12-18 — so it never sweeps) |
| `reblades` | src_uuid_ordinal, dst_uuid_ordinal (FKs `uuids` -- walk 2 pass F), reblade_kind_ordinal, note?, created | No UUID of its own — the `(src, dst, kind)` VALUE triple is the identity (the PK, stored as `(src_uuid_ordinal, dst_uuid_ordinal, reblade_kind_ordinal)` — Phase 3 normalization step 2, user ruling 2026-12-18: the edge carries the `reblade_kinds` register's ORDINAL, not the value string); polymorphic over the whole UUID space |
| `reblade_kinds` | reblade_kind_ordinal (dense value-ordinal INTEGER PK — Phase 3 normalization step 1, 2026-12-18), reblade_kind (NOT NULL UNIQUE — renamed from `kind`, step 2) | The seeded kinds register (the 8 kinds); the sidecar carries its OWN twin `historical_reblade_kinds` — the self-contained-lookup pattern, step 2; the CHECK/REVIEW surface reads the `v<Table>` views `vReblades` / `vHistorical_reblades` — denormalizing the ordinal back to its register TEXT, exposed under the register's disambiguated column name `reblade_kind` AS-IS — NO stripping aliases (pass 0, user ruling 2026-12-19; user correction 2026-12-19; production rendering keeps the JOINs) |

**Invariants**

- `blade_order` indices are **gapless per chain**, maintained in the same transaction as any blade insert/delete/move: a full gapless rebuild when an existing blade's slot shifts, a targeted append/removal for tail-only legs (visit 5 shift gate, ruled 2026-12-07 — the gapless invariant holds either way). Storage columns disambiguated per table (user ruling 2026-12-18): `blade_pos` / `ruling_pos` (main + twins); the API response keys stay `pos` — `pos` is presentation, not addressing, and stays by ruling through the API pass (2026-12-20) — rendered via the blade-side `blade_pos AS pos` aliases.
- `ruling_order` slots are **gapless per parent**, re-established in the same
  transaction as the ruling verb that changes them; a parent that ends a verb empty
  contributes no ordering rows.
- The sidecar `historical_ruling_order` twin is RETIRED AND DROPPED (user ruling
  2026-12-26, passes 1-5 of the multi-pass ruling build — SPEC §3.17): put's
  gained-parent face rides `historical_ruling_admin` (pass 1 — one row per gained
  parent, extra NULL; the slot pos is dead, tail-only seating is derivable); the
  move / detach / delete reorder faces are RETIRED (passes 2-4 — base tokens; the
  gapless renumbering re-derives on replay by re-firing the verb). Zero writers
  remained — the table + its view are dropped; the LIVE `ruling_order` axis is
  UNAFFECTED.
- The companion parentage-event log is `historical_ruling_admin` (append-only,
  anchored — the anchor is NOT unique: a detach / multi-parent put fans out to N rows;
  user ruling 2026-12-26: put's gained-parent rows ride here too; NO FKs, the
  history-car rule; no `history_refs` mirror — the order-twin parity invariants
  otherwise stand).
- `reblades` endpoints are any UUID in the tracked-entity space (chains, blades, intentions, open items, rulings); endpoint *type* is implicit in the UUID, never stored as a column.
- Intention membership is **chain-only** — intentions are the view layer of the note space; operational entities are not filed into intentions. Membership is unconstrained in degree: a chain can belong to any number of intentions (including zero), and an intention can contain any number of chains — groups are independent and overlapping by design.

### Non-core tables (creative-project tracking)

| Table | Columns (rough) | Notes |
|---|---|---|
| `history` (sidecar) | history_ordinal (per-event dense integer, global emission order), write_uuid_ordinal (the request's UUIDv7 as a registry ordinal — FK onto the sidecar's `historical_uuids`; walk 2 op 3, user rulings 2026-12-19 — the uuid string renders back under the unchanged `write_id` API key), write_rank_ordinal (1-based ordinal within the request — renamed from `write_ordinal`, walk 2 op 1; the API key stays `write_index`), op_id (FK `historical_ops` — walk 2 pass H; the rendered vocabulary stays the `class / action` token), subject_uuid_ordinal (FK `historical_uuids` — walk 2 pass G), timestamp | The append-only event timeline: one row per row-modifying event -- IDENTITY-ONLY since the Phase-3 condensation (built 2026-12-20): the `field` / `old_val` / `new_val` value slots dropped and the Phase-2 stamp machinery removed (the verb's primary + its ride-alongs; verb-inherent consequences mint nothing, §3.17); the former main-db `logs` table is retired (no title, no raw JSON body). The sidecar file also holds the `genesis` birth frames, the family tables, and the registers — **Sidecar contents** below |
| `open_items` | open_item_uuid_ordinal (UUIDv7 registry ordinal -- PK, FK `uuids`; walk 2 pass A), open_item_name, open_item_state_ordinal, open_item_body, created, updated | open_item_state_ordinal → `open_item_states(open_item_state_ordinal)` -- the indexed-value reference (normalization pass 1, user rulings 2026-12-19); the API boundary keeps the `state` value vocabulary; the CHECK/REVIEW surface reads the view `vOpen_items` (denormalizing back to the register TEXT, `open_item_state` exposed AS-IS -- NO stripping aliases); production rendering keeps the JOIN |
| `open_item_states` | open_item_state_ordinal (dense value-ordinal INTEGER PK — Phase 3 normalization step 1, 2026-12-18), open_item_state (NOT NULL UNIQUE) | e.g. open / shelved / resolved; the sidecar carries its OWN twin `historical_open_item_states` -- the self-contained-lookup pattern extended, pass 1 (user rulings 2026-12-19; same 3 seeds / ordinals, seeded at bootstrap); the CHECK/REVIEW surface reads `vOpen_items` / `vHistorical_open_items` (the pass-0 convention; `open_item_state` AS-IS) |
| `rulings` | ruling_uuid_ordinal (UUIDv7 registry ordinal -- PK, FK `uuids`; walk 2 pass E), ruling_name, ruling_state_ordinal, ruling_body?, created, updated | ruling_state_ordinal → `ruling_states(ruling_state_ordinal)` — the indexed-value reference (normalization
pass 2, user rulings 2026-12-19); the API boundary keeps the `state` value vocabulary; the
CHECK/REVIEW surface reads the view `vRulings` (denormalizing back to the register TEXT,
`ruling_state` exposed AS-IS — NO stripping aliases); parentage is `ruled-at` reblades (no column — the fourth ordering axis, `ruling_order`), ordered per parent |
| `ruling_states` | ruling_state_ordinal (dense value-ordinal INTEGER PK — Phase 3 normalization step 1, 2026-12-18), ruling_state (NOT NULL UNIQUE) | load-bearing markers (active / corrected / deferred / final / obsolete / proposed / rejected / retracted / superseded) are **state values, not prose**; the sidecar carries its OWN twin
`historical_ruling_states` — the self-contained-lookup pattern extended, pass 2
(user rulings 2026-12-19; same 4 seeds / ordinals, seeded at bootstrap); the CHECK/REVIEW
surface reads `vRulings` / `vHistorical_rulings` (the pass-0 convention; `ruling_state` AS-IS) |
| `history_refs` | history_ordinal, write_uuid_ordinal (FK onto the main db's `uuids` registry — walk 2 op 3), write_rank_ordinal, subject_uuid_ordinal (FK `uuids` — walk 2 pass G) | The 1:1 event mirror of the sidecar `history` — the same `history_ordinal` set, landed in the same spanning transaction (never out of sync); `subject_uuid_ordinal` = the SUBJECT entity. The main db's join index to the sidecar timeline (§3.17) — append-only, permanent, outlives every entity it names |

**Sidecar contents** — one bullet per table (none of them is ever a reblade endpoint):

- `genesis` — the birth frames.
- `historical_ruling_order` — RETIRED AND DROPPED (user ruling 2026-12-26,
  pass 5): the ruling-order twin (the fourth ordering axis), retired by the
  multi-pass ruling build — put placement rides `historical_ruling_admin`; the
  move / detach / delete reorder faces re-derive on replay; the LIVE
  `ruling_order` axis is UNAFFECTED. The BLADE-order twin
  (`historical_blade_order`) is ALSO RETIRED AND DROPPED
  (user ruling 2026-12-26): the recording arc that emptied it — chain_split's travel
  rode `historical_split_travel` (M4, 2026-12-25); mid-chain inserts' positions rode
  `historical_blade_inserts` (2026-12-26); deletes record NOTHING beyond their
  claimed row (2026-12-26); moves' landings rode `historical_blade_moves` (2026-12-26,
  below -- the last writer). The shift gate (visit 5, 2026-12-07) survives as
  LIVE-side behavior only.
- `historical_blade_moves` — the move-landing family (user ruling 2026-12-26): ONE
  row per `blade_move` — the destination chain + the RESOLVED landing index
  (`move_at_index`; omitted = tail). The blade rides the anchor row's subject; the
  source chain re-derives from the live data at replay. PK+FK onto the history row
  (the 1:1 precedent); the base token `blade / move` never varies its footprint
  (the J1 true no-op writes nothing at all).
- `historical_split_travel` — the M4 split recording (user ruling 2026-12-25): the
  split's travel list — ONE row per moved blade (travel_rank 1-based in the blades[]
  argument order), anchored on the driver row. The travel list is the split's only
  non-derivable datum (the source's post-state re-derives on replay by re-firing the
  verb); the new-chain uuid rides `new_chain_uuid_ordinal`. The view renders
  `travel_rank_ordinal` AS `travel_rank`.
- `historical_blade_inserts` — the mid-chain-insert argument family (user ruling
  2026-12-26): ONE row per reordered `blade_insert` — `insert_at_index` (the argument
  verbatim, 0-based) + PK/FK onto the history row. The insert position is the verb's
  only non-derivable datum (the shift cascade re-derives on replay by re-firing); the
  chain/blade endpoints JOIN off the `historical_blades` family row at the same
  `history_ordinal` (the family subject principle — no repetition). The tail append
  writes nothing here.
- `historical_vambrace_ops` — the family table (Phase 2 visit 1).
- `historical_open_items` — the family table (Phase 2 visit 2: the open_item put's wide
  snapshot, the write_id double anchor RETIRED -- the write anchor rides the anchor history row, user ruling 2026-12-27; pass 1, user rulings 2026-12-19: the state slot
  is `open_item_state_ordinal`, FK onto the sidecar's own seeded register
  `historical_open_item_states`; pass 5, user rulings 2026-12-19: the nine content
  columns EXCEPT state are `*_ordinal` -- they ride `historical_freeform` as verb-aware
  ordinals, NO FK, the history-car rule; the complete-snapshot semantics the user
  settled -- NULL stays NULL, NO clear-tracking; the view `vHistorical_open_items`
  denormalizes all nine back).
- `historical_intentions` — the family table (Phase 2 visit 3: the intention put's wide
  snapshot -- the name + no_autolink (the name slot is `intention_name_ordinal` -- the
  name rides `historical_freeform` as a verb-aware ordinal since content normalization
  walk 1, pass 3, user rulings 2026-12-19 -- NO FK, the history-car rule; the view
  `vHistorical_intentions` denormalizes back to `intention_name`), the subject derived
  from the anchor; the orphan-rescue pen birth rides it since user ruling 2026-12-18 --
  op `intention / put`, seeded no_autolink=1).
- `historical_chain_intention_map` — the family table (Phase 2 visit 3: the detach's AND
  attach's chain endpoint -- the non-subject endpoint, the subject being the intention).
- `historical_intention_moves` — the family table (Phase 2 visit-3 extension: the move's
  TWO non-subject endpoints -- chain_uuid_ordinal (the mover) +
  to_intention_uuid_ordinal (the destination), the subject being the SOURCE intention,
  never repeated).
- `historical_chains` — the family table (Phase 2 visit 4: the chain put's wide snapshot
  — the post-put name (the name slot is `chain_name_ordinal` -- the name rides
  `historical_freeform` as a verb-aware ordinal since content normalization walk 1, pass
  4, user rulings 2026-12-19 -- NO FK, the history-car rule; the view
  `vHistorical_chains` denormalizes back to `chain_name`), covering the fresh birth +
  the rename's post-image (the orphan-rescue pen birth MOVED OUT — user ruling
  2026-12-18: the pen is an intention now, riding `historical_intentions`);
  `chain / delete` mints zero family rows; the `chain / split` driver carries its new
  chain's name on the driver's history_ordinal — user ruling 2026-12-07, a standard
  header, no specialized table).
- `historical_blades` — the family table (Phase 2 visit 5: the live blades
  value-address mirror — chain_uuid_ordinal + blade_uuid_ordinal +
  blade_body_ordinal (the body rides `historical_freeform` as a verb-aware ordinal since
  content normalization walk 1, pass 2, user rulings 2026-12-19 -- NO FK, the
  history-car rule; the view `vHistorical_blades` denormalizes back to `blade_body`) +
  blade_epithet_ordinal (the epithet post-image, user ruling 2026-12-28 -- NO FK, the
  same rule; the view denormalizes back to `blade_epithet`; the RECORDING FOOTPRINT is
  unchanged — no new op token) +
  the `reordered` flag; EVERY claiming blade op's row gets exactly one family row;
  split / merge bypass it).
- `historical_epithets` — the epithet twin (user ruling 2026-12-28): the sidecar leg
  of the `epithets` register — same shape, verb-assigned growth (no seeds), BINARY
  (case-sensitive); registers each blade epithet post-image ordinal at recording
  time, same spanning write transaction. NEVER cross-file (sidecar reads join this
  register, main reads join `epithets`).
- `historical_reblades` — the family table (Phase 2 visit 6: the reblade family floor --
  the basic family first, rulings ignored this pass -- kind + dst_uuid_ordinal + the
  reclaimed note (the note slot is `note_ordinal` since content normalization walk 1,
  pass 1, user rulings 2026-12-19 -- POLYMORPHIC: reblade rows -> `historical_freeform`,
  moved ruled-at rows -> `historical_uuids`; PK0 cleared=0 / absent=NULL; NO FK -- the
  history-car rule; the view `vHistorical_reblades` resolves op-aware); the remove row's
  note stays NULL, ruled 2026-12-09; every claiming reblade op's row gets exactly one
  family row -- birth or the note-update's post-image; Phase 3 normalization step 2,
  user ruling 2026-12-18: the kind payload IS `reblade_kind_ordinal`, FK onto the
  sidecar's OWN seeded register `historical_reblade_kinds` -- the self-contained-lookup
  pattern, seeded at equip/bootstrap with the same 8 seeds / ordinals, the pattern
  extrapolating to any future lookup table; the capture feeds the ordinal it wrote
  live); visit 7, ruled 2026-12-18, F5 UNIFIED: the ruled-at parentage payloads ride
  the SAME table -- kind='ruled-at', dst_uuid_ordinal = the parent endpoint, the column
  reading as "the endpoint that is not the HID subject" since the subject of every
  ruling-verb row is ALWAYS the ruling (user ruling 2026-12-18), note NULL except a
  `ruling / move` row whose note carries the OLD parent's uuid -- the transfer's only
  unrecoverable datum, riding `historical_uuids` as `note_ordinal` since content
  normalization walk 1, pass 1 [SUPERSEDED for the ruling family 2026-12-20 — the
  ruling recording redesign retired the family from this table: zero ruled-at rows mint
  here; the transfers ride the new `historical_ruling_admin`]).
- `historical_rulings` — the family table (Phase 2 visit 7: the ruling put's wide
  snapshot — ruling_name_ordinal / ruling_state_ordinal / ruling_body_ordinal, the state
  slot the ordinal since normalization pass 2 (user rulings 2026-12-19; FK onto the
  sidecar's own seeded register `historical_ruling_states`); the name + body slots the
  ordinals since content normalization walk 1, pass 6 (user rulings 2026-12-19 — they
  ride `historical_freeform` as verb-aware ordinals, NO FK, the history-car rule; the
  view `vHistorical_rulings` denormalizes back), fed by `ruling / put` rows ONLY when
  the body (name/state/body) is involved — the fresh mint + the body-changing update +
  the host-side ride-along fresh/O1 rows (a PARENTS-ONLY put claims ZERO family rows —
  the 2026-12-20 recording redesign); id / created / updated excluded; the pen birth
  rides `historical_intentions`).
- `historical_ruling_admin` — the log (ruling recording redesign, 2026-12-20 —
  scratch/RULING_RECORDING_SPEC.md; user ruling 2026-12-26: put's GAINED-PARENT rows
  ride here too: the ruling family's parentage EVENTS — TRANSFERS (move / detach) +
  put gains — `parent_uuid_ordinal` = the DEPARTING parent (move / detach) or the
  GAINED parent (put), `extra_uuid_ordinal` = the moved-to parent (move) or NULL
  (detach / put gain); a move = 1 row, a detach
  / multi-parent put fans out to N under its ONE history row (the anchor is NOT
  unique); append-only anchored log, NO FKs (the history-car rule),
  no `history_refs` mirror; the view `vHistorical_ruling_admin` renders the
  denormalized names (`parent_id` / `extra_id` / `write_id`; extra a LEFT join)).
- `historical_chain_merges` — the family table (2026-12-18 field-sweep gap-fix, user
  ruling 2026-12-18: one row per merge, `into_uuid_ordinal` = the survivor's uuid — the
  driver's `into` parameter, whose pre-stamp value-slot carrier died with the
  2026-12-07 COMPLETE flip; the row set is unchanged — the driver remains the merge's
  only history row).
- `historical_freeform` / `historical_uuids` — the registers (content normalization walk
  1, pass 1, user rulings 2026-12-19: the raw freeform register -- names + bodies +
  notes + saga, PK0 cleared=0 / absent=NULL, no seeding -- plus the uuid registry born
  for the move-note datum; walk 2 extends it with the live `uuids` register + lockstep
  birth registration; both FK-free -- the history-car rule; the freeform register is
  STRICT + ANY since walk 1 pass 5, user rulings 2026-12-19 -- `freeform_value ANY NOT
  NULL` (no affinity, values store AS-IS with their storage class; the `freeform_text`
  rename), storage-class-sensitive uniqueness via the expression index
  `ux_historical_freeform_value (typeof(freeform_value), freeform_value)`, requires
  SQLite >= 3.37.0).

The unified UUID/reblade space dissolves the source system's `ruling_tags` and `open_items.refs` prose-reference columns: those relationships become ordinary reblade rows. Likewise `history_refs` replaces any free-text "affected items" list: writes are queryable by UUID, and the rows mirror the sidecar's events 1:1 in the same spanning transaction, so they cannot drift.

**Value-register normalization (Phase 3, step 1 — user ruling 2026-12-18).** The three registers (`open_item_states` / `ruling_states` above, `reblade_kinds` with the core tables) carry dense value-ordinal INTEGER PKs (`<thing>_ordinal` — the rowid alias, "like `history`"; the seeds carry explicit dense ordinals, new values auto-assign max+1 via the alias).

**Step 2 (same day, user rulings 2026-12-18 — the indexed-value reference, the reblade family first):** "change: reblades.kind = reblade_kind_ordinal / reblade_kinds.kind = reblade_kinds.reblade_kind / Then, go through everywhere relevant to update the SQL statements to reflect normalized references." The KIND leg is now indexed — `reblades.reblade_kind_ordinal` FKs `reblade_kinds(reblade_kind_ordinal)` (the value column renamed `kind` → `reblade_kind`), and the sidecar carries its OWN kinds register `historical_reblade_kinds` (ordinal PK + value, seeded at equip/bootstrap with the same 8 seeds / ordinals) for `historical_reblades` to reference. Governing principle (user, verbatim): "We want lookup tables to be self-contained within each db per whatever is actually getting looked up" — extrapolated to any future lookup table (a live register + a seeded historical twin, seeded directly alongside its live counterpart; same seeds, same ordinals). Write direction: a per-VAMBRACE-cached helper (`_kind_ordinal(conn, value)` in verbs.py; `{main-db path: {value: ordinal}}` — the register grows only at acquire, frozen per vambrace thereafter; a future register-write path MUST invalidate; a miss raises fail-closed); `mint_name_refs` gained the `kind_ordinal` parameter (callers pass the resolved ordinal — autolink cannot import verbs' helper, circular). Read direction: no cache — render sites JOIN the register and alias the value back (API / response vocabulary stays `kind` on values; the API rendering layer is explicitly out of scope beyond parsing data in / out). The protected-kind guard stays VALUE-level (2 Python checks at the public reblade handlers — caller-boundary enforcement; SQLite has no caller identity); the ruling machinery's edge ops are trusted by construction; `RULED_AT` stays as vocabulary.

**Pass 1 (user rulings 2026-12-19): the open_item state leg landed** — `open_items.open_item_state_ordinal` FKs `open_item_states(open_item_state_ordinal)` (the value column keeps `open_item_state` — the naming pass disambiguated it), the sidecar carries its OWN register `historical_open_item_states` (ordinal PK + value, seeded 1 open / 2 shelved / 3 resolved directly at bootstrap — the self-contained-lookup pattern extended) and `historical_open_items`' state slot is the ordinal (FK onto the sidecar register — the family snapshot carries the ordinal); resolver `_open_item_state_ordinal(conn, value)` — register-specific, per-vambrace cache (no generic funnel); read direction: production rendering JOINs and renders the VALUE under the API's `state` key (the get override + the list select JOIN-alias; `_oi_render` resolves the slot via a direct register read) — the API boundary unchanged (the response key `state`, the tool param `state=` on values, the mint default `open`, the not-clearable guard — value-level); the CHECK surfaces read `vOpen_items` / `vHistorical_open_items`, exposing `open_item_state` AS-IS (the NO-stripping rule travels).

**Pass 2 (user rulings 2026-12-19): the ruling state leg landed — THE SEQUENCE IS
COMPLETE (all three legs: reblades pass 0, open_item pass 1, ruling pass 2)** —
`rulings.ruling_state_ordinal` FKs `ruling_states(ruling_state_ordinal)` (the value column
keeps `ruling_state`), the sidecar carries its OWN register `historical_ruling_states`
(ordinal PK + value, seeded ordinal-free with the 9 states directly at
bootstrap — the self-contained-lookup pattern) and `historical_rulings`' state slot
is the ordinal (FK onto the sidecar register); resolver `_ruling_state_ordinal(conn, value)`
 — register-specific, per-vambrace cache (no generic funnel); read direction:
production rendering JOINs and renders the VALUE under the API's `state` key (the get
override + the list select JOIN-alias; `_ruling_response` + the put/delete response
comprehensions resolve the ordinal slot via a direct register read) — the API
boundary unchanged (the response key `state`, the tool param `state=` on values, the mint
default `active`, the plain-value/no-state-machine guards — value-level); the CHECK
surfaces read `vRulings` / `vHistorical_rulings`, exposing `ruling_state` AS-IS (the
NO-stripping rule travels); `deflected_writes` off-limits. No migration machinery — re-emit policy.

**Pass 0 (user rulings 2026-12-19): the `v<Table>` VIEW layer** — the convention (user, verbatim): "As a general convention, I prefer vOpen_items/vHistorical_open_items/etc. It helps disambiguate in my db viewer." A view denormalizes an ordinal reference back to its register's TEXT value — "we almost never want to check against ordinals because that doesn't tell us if we're storing correctly" — so the CHECK/REVIEW surfaces (the battery, the stress snapshot, the test helpers' value reads) read the VIEWS while production rendering (responses / mythos / autoexport) KEEPS the register JOINs. **NO stripping aliases** (user correction 2026-12-19, verbatim: "Don't strip away the type label in the view. That completely defeats the renames we did" — the original `AS kind` aliases are GONE; a view exposes the register's DISAMBIGUATED column name as-is: `reblade_kind`, never `kind`. The rule generalizes to the future passes' state views — `open_item_state` / `ruling_state`, never bare `state`). Built: `vReblades` (main) + `vHistorical_reblades` (sidecar), the reblade tables already ordinal-normalized in step 2; register-specific resolvers only — no generic ordinal funnel (user ruling: "We'll have more ordinals later as we normalize content"). Sequence: pass 0 (the reblade views) → pass 1 (`open_item_states`) → pass 2 (`ruling_states`), each checkpointed — ALL THREE COMPLETE as of pass 2 (user rulings 2026-12-19) — "Don't mix'n'match when normalizing as that will make it harder to identify bugs as they arise."

**CONTENT NORMALIZATION opened the same day (user rulings 2026-12-19)** — the two-walk plan + walk 1 pass 1 (the reblade note -> `note_ordinal`): the paragraph below.

**Content normalization — two walks (user rulings 2026-12-19); walk 1 pass 1 BUILT.** CONTENT NORMALIZATION runs as two walks, each type-driven, walking every family per family: walk 1 = the FREEFORM type (sidecar-only; live content stays raw — "Qatena isn't about filling in structured forms; rather, the goal is freeform note taking"), walk 2 = the UUID type (both dbs). Freeform walk FIRST; uuid leg LAST ("Don't mix. We'll want to do the uuid leg last as that touches more integral stuff"); walk 1 family order: reblade → blade → intention → chain → open_item → ruling; the VAMBRACE family is EXCLUDED — deliberate exception ("There's scant few rows that get recorded and it just complicates things"); the history rows' value slots are ignored ("ignore them. They carry nothing useful and will be dropped soon").

The freeform leg is a SINGLE raw register `historical_freeform` ("the history db is append-only and mostly lax on constraints, it's sufficient to use a single historical_freeform register for everything") holding "essentially ANYTHING the user passes" (names + bodies + notes + saga) with PK0 semantics (cleared = 0, absent = NULL) — a raw table ("what pattern??? it's a raw table"; no standalone register pass, born with walk 1's first family).

**WALK 1 PASS 1 (the reblade pass):** the sidecar gains `historical_freeform` + `historical_uuids` (both FK-free — "There's zero reason to use FKs in the history car so zero reason to constraint a verb-aware ordinal"; the uuid registry born NOW for the move-note datum, walk 2 extends it with the live `uuids` register + lockstep birth registration — "No need to make it complicated. the uuid table can be `uuids`, with `uuid_ordinal` and `uuid` columns" — on-demand INSERT OR IGNORE registration keeps assignments consistent meanwhile),

and `historical_reblades.note` becomes the POLYMORPHIC `note_ordinal` — reblade rows → the freeform register, moved ruled-at rows (`ruling / move` + the split's move dispositions) → the uuid registry ("The note_ordinal will point at historical_uuids for moved ruled-at reblades"); remove / clone / detach / rescue rows stay NULL.

`vHistorical_reblades` resolves the note op-aware (CASE: ruled-at with a non-NULL note_ordinal → the uuid registry, else the freeform text; a cleared 0 misses both joins → NULL). verbs.py gained the verb-aware resolvers `_freeform_ordinal` / `_uuid_ordinal` (INSERT OR IGNORE registration + lookup; per-vambrace caches; the `_hist_attached` guard → None on bare conns): the ordinal is assigned by the VERB at write time (vs seeded register values) — the VERB-AWARE ORDINAL; replay is verb-aware. Gate protocol: the full suite + stress seeds 999 / 862065475 + battery 88/88 + ref suite 81 (in flight at this entry's write time).

**WALK 1 PASS 2 (the blade pass) BUILT.** The blade family's freeform content surface is EXACTLY ONE thing — the body text: chain_id / blade_id are entity references (walk 2's uuid leg), `reordered` is a 0/1 flag, live content stays raw, and NO new registers are born — the body rides the existing `historical_freeform`. `historical_blades.blade_body` becomes the verb-aware `blade_body_ordinal` (NO FK — the history-car rule; via `_freeform_ordinal`, the reblade pass's `note_ordinal` precedent); PK0 documented but blade text has no clear path, so the register always holds a real value.

Captures: insert / edit (the post-image) / move (both branches, the post-move body) / delete (the dying text — preserved losslessly per the visit-5 ruling; the ruling's substance stands, its storage changed).

NEW view `vHistorical_blades` (sidecar) denormalizes the ordinal back to text — the rendering column keeps the pre-normalization name `blade_body` (the `vHistorical_reblades` precedent). The API boundary is UNCHANGED (`blade_insert` / `blade_edit`'s `text` param stays a string VALUE). Gate protocol: the full suite + stress seeds 999 / 862065475 + battery 88/88 + ref suite 81 (in flight at this entry's write time).

**WALK 1 PASS 3 (the intention pass) BUILT.** The intention family's freeform content surface is EXACTLY ONE thing - the name: `intention_id` is an entity reference (walk 2's uuid leg), `no_autolink` is a 0/1 flag, live content stays raw, and NO new registers are born - the name rides the existing `historical_freeform`. `historical_intentions.intention_name` becomes the verb-aware `intention_name_ordinal` (INTEGER NOT NULL, NO FK - the history-car rule; via `_freeform_ordinal`, the blade pass's `blade_body_ordinal` precedent).

SEVEN capture sites: the verb's fresh + O1 rows, the chain_put / chain_split ride-along fresh + O1, the rename post-image, the move fresh-destination ride-along, and the pen birth (the constant ORPHAN_PEN registers like any other value).

NEW view `vHistorical_intentions` (sidecar) denormalizes the ordinal back to text - the rendering column keeps the pre-normalization name `intention_name` (the `vHistorical_blades` precedent); `no_autolink` renders as-is. The API boundary is UNCHANGED (the intention verb's `name` param stays a string VALUE). Gate protocol: the full suite + stress seeds 999 / 862065475 + battery 88/88 + ref suite 81 (in flight at this entry's write time).

**WALK 1 PASS 4 (the chain pass) BUILT.** The chain family's freeform content surface is EXACTLY ONE thing — the chain name: `chain_id` is an entity reference (walk 2's uuid leg), live content stays raw, and NO new registers are born — the name rides the existing `historical_freeform`. `historical_chains.chain_name` becomes the verb-aware `chain_name_ordinal` (INTEGER NOT NULL, NO FK — the history-car rule; via `_freeform_ordinal`, the intention pass's `intention_name_ordinal` precedent).

THREE capture sites: the chain_put fresh birth, the chain_put rename post-image, and the chain_split driver (the new chain's name — the visit-4 family-carrier ruling); `chain / delete` mints ZERO family rows (the visit-2 precedent), and the pen is not here (migrated to the intention family by the carrier work).

NEW view `vHistorical_chains` (sidecar) denormalizes the ordinal back to text — the rendering column keeps the pre-normalization name `chain_name` (the `vHistorical_intentions` precedent). `historical_chain_merges.into_uuid` stays TEXT (a uuid reference — walk 2's leg, not freeform). The API boundary is UNCHANGED (the chain verb's `name` param stays a string VALUE). Gate protocol: the full suite + stress seeds 999 / 862065475 + battery 88/88 + ref suite 81 (in flight at this entry's write time).

**WALK 1 PASS 5 (the open_item pass) BUILT + the STRICT+ANY register (user rulings 2026-12-19).** The open_item family's freeform content surface: the NINE content columns EXCEPT state — `open_item_name`, `open_item_body`, and the seven `freeform_*` tracking fields (`open_item_state_ordinal` rides the seeded register — pass 1, a register value, not freeform); the live table is UNCHANGED (walk 1 is sidecar-only); NO new registers — the nine ride the existing `historical_freeform`.

`historical_open_items`' nine columns become `*_ordinal INTEGER` (NO FKs — the history-car rule; verb-aware freeform references). The snapshot semantics the user settled: "Every historical_open_item row is a complete snapshot of the live row, just now normalized" — read-back of the post-put row, NULL stays NULL, NO clear-tracking (the reblade pass's clear→0 PK0 does NOT apply to this family — the read-back machinery can't distinguish clears, and the user's framing settled it); `open_item / delete` mints ZERO family rows (the visit-2 precedent — unchanged).

`vHistorical_open_items` REBUILT: nine LEFT JOINs to `historical_freeform` rendering each column under its pre-normalization name + the state register JOIN — zero reconstruction logic (plain pass-through retains the stored class). The open_item columns are NOT type-bound (user: "We don't enforce it and SQLite doesn't either") — a quantity like 5 rides as an integer, "soon" as text.

THE REGISTER ITSELF became STRICT + ANY (the approved solution report, user-ratified 2026-12-19, after an external consult; supersedes the original TEXT declaration — an AGENT choice made in the reblade pass before the type question existed, recorded for provenance): `freeform_value ANY NOT NULL` (no affinity — values store AS-IS with their SQLite storage class; NULL prohibited by NOT NULL) + the expression index `ux_historical_freeform_value ON historical_freeform (typeof(freeform_value), freeform_value)` — uniqueness is STORAGE-CLASS-SENSITIVE (INTEGER 5 / REAL 5.0 / TEXT '5' are distinct registrations, deliberate; within a class, normal equality). The column renamed `freeform_text` → `freeform_value` (user: "good name change, do that").

The resolver `_freeform_ordinal`: `ON CONFLICT(typeof(freeform_value), freeform_value) DO NOTHING` registration + typeof()-gated lookup; TYPE-AWARE cache key (storage-class, value) — a plain dict collides 5 with 5.0; the value bound in its ORIGINAL Python type. Requires SQLite >= 3.37.0 (STRICT; machine: 3.45.3); migration moot under the no-installed-base re-emit policy. Design verified in isolation first (scratch/_test_strict_any_register.py — all tests passed). The API boundary is UNCHANGED (the `open_item` tool params stay values). Gate protocol: the full suite + stress seeds 999 / 862065475 + battery 88/88 + ref suite 81 (in flight at this entry's write time).

**WALK 1 PASS 6 (the ruling pass) BUILT — WALK 1 COMPLETE (user rulings 2026-12-19).** The ruling family's freeform content surface is EXACTLY TWO things — the name and the body: `ruling_id` is an entity reference (walk 2's uuid leg), `ruling_state_ordinal` rides the seeded register (pass 2 — a register value, not freeform), live content stays raw, and NO new registers are born — the two ride the existing STRICT+ANY `historical_freeform`. `historical_rulings`' `ruling_name` / `ruling_body` become the verb-aware `ruling_name_ordinal` / `ruling_body_ordinal` (NO FKs — the history-car rule; via `_freeform_ordinal`).

Capture sites: the put's fresh mint + the O1 update (the two content-row sites; the host-side ride-along helpers share them); the edge ops (move / detach) ride `historical_reblades` (F5 UNIFIED — no content payload), `ruling / delete` mints ZERO family rows (visit-2 precedent), and the pen birth rides the intention family (carrier migration).

`vHistorical_rulings` REBUILT: two LEFT JOINs to `historical_freeform` rendering ruling_name / ruling_body back (the open_item-pass precedent; pass-through, no reconstruction) + the state register JOIN.

Surfaced during the smoke (pre-existing live semantics, NOT changed by this pass): the ruling put's presence-mask reads body via `args.get` — `body=None` is ABSENT (no clear path for ruling body, unlike open_item's explicit-null path). The API boundary is UNCHANGED (the ruling tool params stay values).

**WALK 1 IS COMPLETE** — reblade → blade → intention → chain → open_item → ruling, all six families walked; walk 2 = the uuid leg, both dbs, pending. Gate protocol: the full suite + stress seeds 999 / 862065475 + battery 88/88 + ref suite 81 (in flight at this entry's write time).

**WALK 2 — the write_id lineage pass BUILT (user rulings 2026-12-19).** The write_id line lands FIRST across the entire code base (the scope revision: "write_id stays TEXT" was an AGENT scope proposal, never a user ruling — corrected by the user). Safe-revert points recorded before the pass opened: main repo @ ad508cb / scratch repo @ 8f44288.

Five checkpointed ops (each gated: suite 618 OK; stress 999 / 862065475; battery 88/88; ref 81): (1) `99b4e19` — `write_ordinal` → `write_rank_ordinal` (both dbs; pure rename; the user: "Rank is used over pos because this value does matter for addressing."; `deflected_write_ordinal` untouched). (2) `2b6b46d` — registry activation: `_main_uuid_ordinal` (main `uuids`) + `_history_uuid_ordinal` (sidecar `historical_uuids`, renamed from `_uuid_ordinal` — the pair mirrors the db aliases main/hist) + `_register_write_id` at all four write_id mint sites (`_run_write` / equip birth / saga action / acquire birth), same spanning tx, bare-conn guarded. (3) `9d7a36d` — the timeline ordinalized: `history` + `history_refs` `write_id` → `write_uuid_ordinal INTEGER NOT NULL` WITH FKs onto their registries; indexes renamed; the timeline readers render the uuid string back under the unchanged API keys (registry JOINs; internal ordinals for the write meta/rows/trace grouping). (4) `2566e16` — the family double anchors: all 11 sidecar tables with a write_id column → `write_uuid_ordinal INTEGER` NO FK (the history-car rule; the nine family tables + both order twins; `historical_vambrace_ops` has none); the six `vHistorical_*` views render `w.uuid AS write_id` via the registry JOIN (reblades' view: TWO uuid joins — the move-note + the write anchor); the anchor JOINs compare integer-to-integer. (5) — the obvious-fixes sweep: no stale references; `deflected_writes.group_id` STAYS TEXT (the noted outlier — "re-align once there is something to align to"); J7 responses keep the in-hand string; no code changes.

**WALK-2 POSITION after op 5: the write_id lineage was DONE at that point; the entity families + the history-layer `subject_uuid` pass followed — see the batch paragraph below.**

**WALK 2 BATCH COMPLETE — the entity passes + the subject_uuid + the op-token passes BUILT (user rulings 2026-12-19; commits `10b6329`..`974892b`; THE NORMALIZATION BATCH IS COMPLETE).** Entity passes A-F (open_item → intention → chain → blade → ruling → reblade): every entity PK + entity-reference uuid column → `<thing>_uuid_ordinal` (FKs onto `uuids` / `historical_uuids`; lockstep registration at mints; the sidecar family-car columns NO FK — the history-car rule); `chain_intention_map`'s intention side FKs `uuids`; `ruling_order`'s parent side polymorphic NO FK (the uuids registry is the shared namespace), ruling side FKs `rulings` ON DELETE CASCADE (item 16, user ruling 2026-12-20); `reblades` endpoints both ordinalize.

Pass G: `history.subject_uuid` / `history_refs.subject_uuid` → `subject_uuid_ordinal` WITH FKs (timeline FKs — the op-3 shape); genesis + `historical_vambrace_ops.source_uuid` untouched (the vambrace exception).

Pass H: the seeded `historical_ops` register (25 pairs) + `history.op` → `op_id` (FK; SEEDED, not verb-aware; the fail-closed `_op_id` resolver; the rendered vocabulary stays the `class / action` token).

THE PATTERN (the x_id ruling): storage `<thing>_uuid_ordinal`; views + render boundaries keep the existing external keys rendering uuid STRINGS via registry JOINs; uuid-addressed WHEREs = uuid-gated subselects; the API surface UNCHANGED. Gates at every pass: suite + stress 999 / 862065475 + battery 88/88 + ref 81.

`open_items` carries seven NULL-defaulted freeform tracking columns — `freeform_current` / `freeform_pending` / `freeform_total` (INTEGER) and `freeform_next` / `freeform_last` / `freeform_due` / `freeform_priority` (TEXT) — for quantity / key-position / due / priority tracking. The future open_item contract exposes them as seven OPTIONAL fields without the `freeform_` prefix (see SPEC open_items note).

**The terms entity is dropped (SPEC 5 item 4, RESOLVED).** Provenance: agent-inherited from the reference's `terms` table (a 71-row sectioned glossary), never ratified — no recorded decision.

The user's rationale for concepts-as-chains: this is not a dictionary — every concept is a messy multi-fact closure, and the agent needs the full closure or it invents from statistically likely priors. A chain carries that shape (facet per blade, relations as reblades, `follow` is the closure traversal, name-ref autolink targets the chain by name); a term record can only hold an undifferentiated blob.

Replacement, three layers: chains crystallise one idea; intentions are context views — seeded permanent strata (server-seeded at equip) plus ad-hoc working sets minted on first filing, the many-to-many membership with chains *being* the strata mechanism; reblades connect.

A name with no body of its own is an entryless chain (`chain_put` with a name only) — registered name and reblade endpoint; the shallow registry view is `list(space="chain", filter={"intention": <stratum>})`.

Names are globally unique (one string = one referent); the autolink alias union is flat and wide (three tables — chain / intention / open item names; rulings are never autolink targets), exact matches mint automatically, candidates are never linked, every non-name-ref kind (other than `ruled-at`) is an explicit `reblade_put`; cross-stratum homonyms are the recorded boundary (stratum-scoped matching is the future option, not built).

A `no_autolink` flag excludes an intention from the alias registry entirely; the 21st tool `intention` toggles it on an existing intention, and stratum seeding is server-default behavior (the original `seed` parameter is removed — SPEC 5 item 2).

## Reblade semantics

`kind` expresses the reblade's **semantic relationship** — never the endpoint type.

Seeded kinds: `name-ref` (mentions by name; the kind auto-linking mints at write time) · `supersedes` · `part-of` · `source` (provenance) · `see` (loose relatedness) · `conflict` (the endpoints contradict) · `depends-on` (one gates the other) → `ruled-at` (ruling parentage, direction parent → ruling — the fourth ordering axis's edge kind; PROTECTED on the public reblade surface: `reblade_put` / `reblade_delete` with it are rejected `protected_kind` and deflected — the closed account is the `ruling` verb family plus the structural verbs, SPEC §3.22; the kind stays in the read enums).

The set is extensible as needs surface.

The `reblade_kinds` register carries a dense `reblade_kind_ordinal` INTEGER PK under the same normalization (step 1, 2026-12-18); step 2 (same day) renamed its value column `kind` → `reblade_kind` and made `reblades` reference the ORDINAL (`reblade_kind_ordinal`) — the value vocabulary stays at the API / prose level via the register JOINs. Pass 0 (user ruling 2026-12-19) layers the `v<Table>` VIEW convention on top: `vReblades` / `vHistorical_reblades` denormalize the ordinal back to its register TEXT value — under the register's disambiguated column name `reblade_kind`, exposed as-is with NO stripping alias (user correction 2026-12-19) — for the CHECK/REVIEW surfaces (production rendering keeps the JOINs).

**Auto-linking:** when text is written (blade insert/edit, chain put), exact name matches mint `name-ref` reblades; anything less than exact returns *candidates* in the response — the server never links silently. Rulings are never autolink targets: the alias registry is the chain / intention / open item name columns only (rulings attach via the `ruled-at` edge family, never word-boundary matching).

**Sync (the retroactive leg, user ruling 2026-12-25):** every entity minted in a name-ref space — the fresh `chain_put`, the fresh `intention` put, the fresh `open_item` put, the host-side intention ride-along mints, the `chain_split` clone chain, the `intention` move's fresh destination — syncs DIRECTLY after its core mint operation and before the write moves to the next history-ID-generating operation: the mint scans the EXISTING blade text for exact word-boundary matches of the entity's name and mints `name-ref` reblades (blade → entity) for each hit. Same consequence shape as the autolink leg: disk-only (NO history rows — replay re-fires the mint verb and the sync re-derives), idempotent. A `no_autolink=1` mint skips (a flagged entity is not in the name-ref space); a later 1→0 flip does NOT re-sync. Scope: the sync rides VERB mint operations — acquire's bulk as-is import is not a mint operation, and renames are not mints.

## Revision tracking

Settled, built this pass: the history layer owns the timeline. The sidecar `<key>.history.db` holds the **`history` table** — one row per row-modifying event (`history_ordinal`, `write_uuid_ordinal` (the request's UUIDv7 as a registry ordinal — FK onto `historical_uuids`; walk 2, user rulings 2026-12-19), `write_rank_ordinal`, `op_id` (FK `historical_ops`; the register carries the `class / action` pair — walk 2 pass H), `subject_uuid_ordinal` (FK `historical_uuids`; walk 2 pass G), `timestamp`) -- IDENTITY-ONLY since the Phase-3 condensation (built 2026-12-20): the `field` / `old_val` → `new_val` value slots dropped and the Phase-2 stamp machinery removed; the row records which verb touched which subject in which request when -- all-scalar, no JSON, no body (the former main-db `logs` table is retired: no title, no raw JSON) — plus the **`genesis`** birth-frame index (one row per lineage birth: `equip` / `acquire`; `regenesis` when the deferred rewind lands). The main db keeps the live projection plus **`history_refs`** — the 1:1 mirror of the sidecar's event keys (`history_ordinal`, `write_uuid_ordinal`, `write_rank_ordinal`, `subject_uuid_ordinal` = the subject), landed in the same spanning transaction: the same `history_ordinal` set in both files, never out of sync; append-only and permanent.

**One user-requestable verb = one `history_ordinal`:** a write's rows are the PRIMARY (the verb's own row) + the RIDE-ALONGS (parameters that independently describe a discrete action — `saga` on `equip`, `intentions` on `chain_put` / `chain_split`); everything verb-inherent mints nothing (replay re-fires the recorded verb and re-derives it).

`chain_split` / `chain_merge` claim their one anchored driver row. `chain_split`'s driver anchors the **`historical_split_travel`** travel rows (M4, user ruling 2026-12-25 — the split no longer fires the `historical_blade_order` twin) AND the **`historical_ruling_admin`** parentage rows (the clone / move dispositions; user ruling 2026-12-26 — the ruling-order twin is dropped); `chain_merge` (TWIN-EXEMPT, user ruling 2026-12-07) anchors **`historical_chain_merges`** (the `into` parameter) + the conditional ruling rows. A reordered `blade_insert` anchors its own **`historical_blade_inserts`** row (user ruling 2026-12-26 — the insert no longer fires the twin; the tail append anchors nothing); `blade_delete` anchors NOTHING beyond its claimed row (user ruling 2026-12-26 — no family row, no twin; the replay contract is fully carried by the identity row + the verb's mechanics); every real `blade_move` anchors its own **`historical_blade_moves`** row (user ruling 2026-12-26 — dst chain + the resolved landing index; the J1 true no-op anchors nothing). The blade-order twin is DROPPED (user ruling 2026-12-26). A true no-op mints nothing.

`history` returns the entity's event rows with its full write trace (every request touching it via `history_refs`, each deepened with that request's rows), so the identity-only event rows and the coarse per-request trace arrive in one response.

Per-verb row sets (SPEC §3.17): the primary + ride-alongs only — `chain_put` header + intention-entity ride-alongs + attach ride-alongs; `chain_split` driver + fresh-intention ride-alongs + the SUPPLIED-membership attach ride-alongs + the ruling clone / move rows (the split's INHERITED intention attaches are INTRINSIC — ruled 2026-12-06 — NO attach rows; the SUPPLIED ones are PARAMETER-DRIVEN — ruled 2026-12-25 — they mint attach rows exactly like chain_put's; a split never cascade-kills); `chain_merge` the driver alone (the ruling relink is disk-only); blade writes the blade row (autolinks disk-only); explicit reblades first-class (an idempotent duplicate add mints nothing; `ruled-at` is refused on this surface — `protected_kind`); deletes one forensic subject row; the `ruling` verb mints its per-action rows — `put` primary / O1, `move` the transfer row, `detach` ONE row + N `historical_ruling_admin` rows (the 2026-12-20 recording redesign), led by the orphan rescue's preemptive `ruling / put` (the pen birth row only on the first-ever orphanage), `delete` the forensic row under `force1` (the sole death gate; its twin face is RETIRED — user ruling 2026-12-26: a death claims NOTHING beyond the forensic row — no family row, no twin row, no admin row) — with the host-side `rulings` array on `chain_put` / `blade_insert` / `open_item` put riding as `ruling / put` ride-alongs (SPEC §3.22).

`equip` / `acquire` mint the birth frame (acquire: the birth event ONLY — no per-entity import rows, no saga row); `saga` set/change mints its one row; `register_autoexport` / `deregister_autoexport` mint NO timeline row (ruled 2026-12-04 — out of history tracking; the `autoexport_registers` row is the record).

Machine columns, the live `blade_order` table, reblade notes, deflected writes, and no-op writes mint nothing. Rows and refs never cascade with the entity — a dissolved header stays recoverable via history.

**Phase 2 visit 1** (ruled 2026-12-05; built + confirmed by the user 2026-12-05): the vambrace op family (the `equip` / `acquire` births + the `saga` rows) is spun out into the sidecar's **`historical_vambrace_ops`** — one row per claiming `history` row (PK = that row's `history_ordinal`, FK onto the sidecar's `history`), WIDE new-value-only columns (the op tells replay which column to read: `source_uuid` = the own key on equip, the SOURCE vambrace's key on acquire; `saga` = the value on the saga rows); under the then-live Phase-2 convention the claiming rows' value slots carried the spin-out stamp `--->[PHASE 2]` INSTEAD of the payload (the `history` columns were never dropped as spin-outs land; the stamp flipped to `[PHASE 2][COMPLETE]` on the user's confirmation) — machinery since removed with the condensation.

**Phase 2 visit 2** (ruled 2026-12-05; built `aadda0b`; CONFIRMED by the user 2026-12-05 - the stamp flip landed in the confirmation pass): the `open_item` family is spun out into the sidecar's **`historical_open_items`** - one row per claiming `history` row (PK = that row's `history_ordinal`, FK onto the sidecar's `history`; the request's `write_id` rides as a regular column - the double anchor, "the pair catches a whole payload"), the WIDE SNAPSHOT shape: the complete post-put image of the item's ten content columns (the recorded datum is the state after the verb, not the delta; a clear records NULL) - replay re-fires the put with all ten columns supplied (NULL where the snapshot is NULL) and the live verb's presence-masked diffing reproduces exactly the change, clears included; `open_item / delete` mints NO family row (replay walks the main `history` as the source of truth) and its single row also carried a family stamp (ruled 2026-12-05: a family's delete token joins the stamping lifecycle - `--->[PHASE 2]` during the shape work, `[PHASE 2][COMPLETE]` after confirmation; the put's and the delete's rows both had flipped by the confirmation); the host-side `rulings` ride-alongs carry no family payload (rulings get their own shape-establishing visit).

The PK0 value-index form (NULL = index 0 in the value register, "even if it wasn't actually seeded" - the user's stated method to prevent errant NULL writes during replay) is the Phase 3 normalization direction for indexed value forms, not the Phase 2 raw wide shape.

**Phase 2 visit 3** (ruled 2026-12-06; BUILT 2026-12-06, put + delete + rename + detach + attach; move joined as the visit-3 extension; CONFIRMED by the user 2026-12-06 — the confirmation pass flipped all six tokens' stamps to `[PHASE 2][COMPLETE]` under the then-live convention): the `intention` family's put AND rename spin out into `historical_intentions` - the wide snapshot of the entity's ENTIRE content surface (intention_name + no_autolink); the subject uuid rides the anchor (the family tables never repeat it - "derived on the JOIN walk"), so the table carries no intention_id (the subject column); the chain_put / chain_split ride-along mints land there too, the family op; the rename's post-image (the new name + the traveling flag) rides the SAME table.

The detach's AND the attach's chain endpoints ride `historical_chain_intention_map` (the non-subject endpoint - the subject is the intention, ruling 2026-12-06). The move's TWO non-subject endpoints ride `historical_intention_moves` (chain_uuid_ordinal = the mover + to_intention_uuid_ordinal = the destination - the subject being the SOURCE intention, never repeated):

one `intention / move` row per moved chain, stamped, subject = the source; a batch of N chains = N rows under ONE write_id with write_rank_ordinal spanning them; a fresh `to_intention` NAME spawns an `intention / put` ride-along emitted BEFORE the move rows; to == from is a true no-op (moved: 0); a chain NOT under the source deflects not_found ATOMICALLY (one bad chain fails the whole batched call); a chain ALREADY under the destination is a non-blocking dedupe (the move row still mints).

The core principle: a deliberate, discrete entity-relationship action mints its own row; an inherent consequence of an aggregate operation doesn't - `chain_merge`'s intention moves mint NOTHING (the union is preservation, not relocation).

`intention / attach` is a new standalone surface action (user ruling 2026-12-06: any recorded op needs a visible tool surface); the chain_put ride-along attach mint IS NOW BUILT (each newly inserted membership mints the attach ride-along under the intention); the chain_split's attaches are INTRINSIC (user ruling 2026-12-06: the membership duplication is verb-inherent, like chain_merge's map union -- disk-only, NO rows). `intention / delete` mints NO family row (the visit-2 precedent) and its row carried the stamp under the then-live convention.

**Phase 2 visit 4** (ruled 2026-12-06; BUILT 2026-12-06, the chain family's put + delete increment; PUT + DELETE CONFIRMED by the user 2026-12-06 -- put's earlier hold (the per-token stamp vs the same-token DEFERRED pen-birth site) resolved: the pen birth's ruling behavior is recorded; the pen later migrated to an intention carrier (ruled + built 2026-12-18)): the `chain` family's put spins out into `historical_chains` - one row per claiming `history` row (PK = that row's `history_ordinal`, FK onto the sidecar's `history`), the WIDE SNAPSHOT shape: the complete post-put name, covering the `chain / put` row sites (the fresh birth, the rename's post-image - the old name stays derivable by walking the prior snapshots, the visit-1 new-value-only ruling) (the orphan-rescue pen birth moved OUT - user ruling 2026-12-18: the pen is an intention now, minted under ruling detach but op `intention / put`, riding `historical_intentions`, seeded no_autolink=1; uniform treatment intact - the token IS the family); `name` is NOT NULL (a chain always has a name: birth requires it, rename always sets it, no clear path); `chain / delete` mints ZERO family rows (the visit-2 #5 precedent) and its forensic row carries op + uuid only (the name no longer rides the row; replay re-fires the delete by uuid, the name derivable from the last snapshot); the `chain_split` drivers were stamped `[PHASE 2][COMPLETE]` (CONFIRMED by the user 2026-12-06 after the on-disk verification of the attach-is-intrinsic build -- the driver's placeholder field + the new chain's uuid never rode the row's value slots; the Phase 2 revisit of the driver's table shape RESOLVED 2026-12-07: no specialized table -- the `chain / split` driver row IS the new chain's birth (the new uuid rides its value slot) and its NAME rides `historical_chains` on the driver's history_ordinal (a standard header)); the `chain_merge` driver rows were likewise stamped `[PHASE 2][COMPLETE]` (CONFIRMED by the user 2026-12-07 -- the visit's intent pass settled the row set + the outgoing re-source ruling; the placeholder field + the fold->survivor value never rode the value slots).

**Phase 2 visit 5** (ruled 2026-12-07; BUILT 2026-12-07, the blade family): the `blade` family's insert / edit / move / delete spin out into `historical_blades` -- the live `blades` VALUE ADDRESS mirror ("just like in the live db") + the `reordered` flag; EVERY claiming blade op's history row gets exactly one family row (PK 1:1): insert (the new text + reordered=1 iff mid-chain), edit (the post-text, reordered=0 -- both minting paths), move (the destination chain + the text + per-side shift), delete (the DYING text -- the row is minted for the reorder flag; the lossless copy stands in the blade's own insert/edit rows). The twin (`historical_blade_order`) is SHIFT-GATED as of this visit: it fires ONLY for genuine rebuilds (an existing blade's slot position changed) -- tail appends / tail deletes / tail landings / tail-to-tail moves write ZERO order rows (Option B's "a write that changes no order writes nothing" honored as written; the complete-post-list-per-verb reading had fanned quadratically -- a 37-blade append-only chain occupied 703 rows).

Main-db tail legs go targeted (plain INSERT at pos=count for appends/landings, targeted DELETE for tail departures); the full rebuild stays for shifting ops.

`chain_split` / `chain_merge` bypass the blade table entirely (replay-side: split = full automatic rewrite, merge = full automatic append -- deterministic from the verb); split records its travel in `historical_split_travel` (M4, user ruling 2026-12-25 -- the as-is twin firing is retired; the travel list is the split's only non-derivable datum, the source's post-state re-derives on replay by re-firing the verb), but chain_merge is TWIN-EXEMPT (user ruling 2026-12-07: the append is intrinsic -- the replay unit is the verb itself, so the survivor's post-merge slot list carries nothing replay needs; supersedes the as-is did_ids-conditional survivor snapshot). Replay branches on `reordered`: 0 = naive execution safe, 1 = wipe the mid-rebuild targets and copy from that HID's twin rows (PENDING 7, recording side only here). (2026-12-26: the blade-order twin is DROPPED ENTIRELY -- a mid-chain insert's position rides `historical_blade_inserts`; `blade_delete` records nothing beyond its claimed row, its shift re-deriving on replay; `blade_move`'s landing rides `historical_blade_moves` -- the last writer gone, the shift gate survives as LIVE-side behavior.)

**Phase 2 visit 6** (ruled 2026-12-09; BUILT 2026-12-09): the `reblade` family's add / remove spin out into `historical_reblades` - the FLOOR shape for ALL reblades (the basic family first; rulings have extra rules attached but are fundamentally reblades -- their own shape is the ruling visit's business, ruled-at edges ignored this pass). One row per claiming history row (PK 1:1): the kind (the field, moved off the row) + dst_uuid_ordinal (the non-subject endpoint -- the subject = src rides the anchor; serves BOTH verbs: add = the born endpoint, remove = the dead endpoint, replay re-fires the delete by the (src, dst, kind) triple -- the edge has no single-uuid identity, so the family row is load-bearing) + the reclaimed note (the only reblade datum without a slot; add carries it as given, remove's note is NULL -- ruled 2026-12-09: replay doesn't care, and caching the live note onto an otherwise straightforward delete would make it care). An identical re-add claims nothing; CREATE-OR-UPDATE (ruled 2026-12-09): a re-add with a DIFFERENT note updates the live row -- the modified row claims ONE O1-style row (field=kind, old==new) + the family row carries the POST-IMAGE (the new note is in-hand on the write -- unlike remove, nothing is cached from the live); the note is presence-masked (omit = unchanged, explicit null clears -- open_item's shape). The cascades (delete/dissolve outgoing sweeps, merge retarget pairs) ride the verb. No history_refs mirror.

**Phase 2 visit 7** (ruled 2026-12-18; BUILT 2026-12-18, the ruling family — the last stop of the walk): the ruling put's CONTENT rows spin out into `historical_rulings` — the WIDE SNAPSHOT (the open_item precedent) of the ruling's content surface (ruling_name / state / ruling_body, the COMPLETE post-put image); fed by the `ruling / put` rows ONLY (field 'name' — the fresh mint + the O1 row-changing update + the host-side (chain_put / blade_insert / open_item put) ride-along fresh/O1 rows); id / created / updated excluded (the anchor row carries uuid + timestamp).

**F5 UNIFIED** (the recon's open question 9, RESOLVED at this visit): the ruled-at parentage payloads ride `historical_reblades` — the SAME floor-shape table, kind='ruled-at' as the discriminator, dst_uuid_ordinal = the PARENT endpoint, note NULL — with ONE exception: a `ruling / move` row's note carries the OLD parent's uuid (user ruling 2026-12-18: history is verb-aware, so the old edge's death is verb-inherent / unclaimed / re-derived on re-fire, and the note preserves the transfer's only datum unrecoverable from the live table after the fact) [SUPERSEDED for the ruling family by the 2026-12-20 redesign paragraph below].

**Subject model** (user ruling 2026-12-18): the history row's subject (subject_uuid_ordinal column + history_refs mirror) is ALWAYS THE RULING for every ruling-verb row — content and edge alike; the edge's own live subject is the parent (src; direction parent→ruling), so dst_uuid_ordinal on ruled-at family rows reads as "the endpoint that is not the HID subject" — deliberate, not an inversion.

Per-verb row sets: put fresh = 1 content row; O1 update = 1 row (the post-image travels in the family snapshot; the identity is derivable from the anchor row); move = ONE row (family: dst = the new parent + note = the old parent); detach = one row per popped parent (family: dst = the popped parent, note NULL); split clone = a `ruling / put` edge row (family dst = the new chain); split move = a `ruling / move` row (family dst = the new parent, note = the old parent); stay = zero; orphan rescue = the pen birth (intention family — already COMPLETE from the carrier build) + the rescue row (a `ruling / put` edge, family dst = the pen) + the detach rows; merge relink = disk-only, zero rows; delete = ZERO family rows (the visit-2 precedent — the forensic row carries op + uuid only; replay re-fires by uuid).

The `ruling_order` twin is LOCKED, unchanged (pointer-style; no history rows; no mirror) [SUPERSEDED 2026-12-20 — the twin carried TWO recording styles; see the redesign paragraph below; SUPERSEDED AGAIN 2026-12-26 — the twin is RETIRED AND DROPPED].

Stamp state (historical — the machinery is gone with the condensation; every family was confirmed before its flip): chain tokens confirmed 2026-12-06 / 2026-12-07 (the cascade functionally verified 15/15), blade tokens 2026-12-09, reblade tokens 2026-12-10, and the four ruling tokens (`ruling / put`, `ruling / move`, `ruling / detach`, `ruling / delete`) 2026-12-18 after the on-disk review of the emitted stable pair — THE FAMILY WALK IS COMPLETE: all seven families visited, every op token flipped to `[PHASE 2][COMPLETE]`.

**The ruling RECORDING REDESIGN (settled + BUILT 2026-12-20 — the authoritative spec: `scratch/RULING_RECORDING_SPEC.md`) SUPERSEDES the visit-7 F5-UNIFIED borrowing above:** the ruling family is RETIRED from `historical_reblades` (zero ruled-at rows mint there; the table stays reserved for the reblade family's own work). `ruling / put` = 1 history row + `historical_rulings` ONLY when the body (name/state/body) is involved (a fresh mint always; a parents-only put = 0 family rows) + ADMIN rows in `historical_ruling_admin` (one per GAINED parent, extra NULL — supplying an already-held parent records nothing, user ruling 2026-12-20 — anchored on the put's own row; the twin's placement face is RETIRED, user ruling 2026-12-26); never-neither holds (history=1 implies the family table or the admin rows carry rows).

`ruling / move` = 1 history row (BASE token, user ruling 2026-12-26) + ONE `historical_ruling_admin` row (`parent` = moved-from, `extra` = moved-to) and NOTHING else — the reorder face is RETIRED (the departed parent's gapless renumbering re-derives on replay).

`ruling / detach` = ONE history row (BASE token) (the per-parent fan-out moved OUT of the history rows) + N admin rows (parent = popped, extra NULL) and NOTHING else — the reorder face is RETIRED (user ruling 2026-12-26); the rescue = a PREEMPTIVE `ruling / put` onto the pen BEFORE any detach is processed (its own history row + an admin row for the pen's gain; the pen birth `intention / put` only on the first-ever orphanage) — the ruling is never parentless at any point.

Clone (the split disposition) = a put (an admin row for the new chain's gain); the split's `move_rulings` = a `ruling / move` (BASE token; an admin row: parent = the source chain, extra = the new chain; anchored on the move's OWN row — user ruling 2026-12-26, the uniform-shape fix; the source reorder set is RETIRED).

The twin `historical_ruling_order` is RETIRED AND DROPPED (user ruling 2026-12-26, pass 5): it carried TWO styles and both faces retired — the put PLACEMENT face rides `historical_ruling_admin` (pass 1), and the move/detach/delete reorder faces are RETIRED (passes 2-4 — the gapless renumbering re-derives on replay by re-firing the verb). `historical_ruling_admin` IS the complete parentage record; `ruling / delete` mints NO admin row.

`historical_ruling_admin`: the anchor is NOT unique (detach fans out), NO FKs (the history-car rule), append-only; the request's write anchor rides the anchor history row (the table's own `write_uuid_ordinal` column DROPPED -- user ruling 2026-12-27); the view `vHistorical_ruling_admin` renders the denormalized names.

The API surface is UNCHANGED (a historical-recording change, not an API change).

**The field sweep (2026-12-18)** — the user authorized a full sweep of every request field of every write verb: is it RECORDED (a history row / family table / order twin / genesis) or DERIVED from the verb's mechanics on replay; governing framing (user, verbatim): "we're recording what's needed for replay, not what's needed to reconstruct the database in a vacuum." The sweep (report: `scratch/HISTORY_FIELD_SWEEP.md`, gitignored) found exactly ONE fourth-bucket gap: `chain_merge.into` — the driver row's pre-stamp value slot carried it, the 2026-12-07 COMPLETE flip stamped it away, the merge mints no family rows and is blade-twin-exempt, and the ruling-order twin fires only conditionally, so a merge whose fold carried no position-changing rulings left the survivor unidentifiable on replay.

User ruling 2026-12-18 (option A): a one-payload family row per merge — `historical_chain_merges (into_uuid_ordinal)`; the controlled-fanning alternative (extra historical_blade_order rows for the appended positions) was REJECTED ("a bunch of extra rows/columns when there's only one actual target").

The row SET is unchanged; split is NO LONGER twin-dependent (M4, user ruling 2026-12-25: its new-chain uuid rides `historical_split_travel.new_chain_uuid_ordinal` — the twin-dependency noted here is resolved by the M4 family). Mechanism, per-verb row sets, retention, response shape: SPEC §3.17.

## Verb surface (22 tools)

**Armory**

The armory verb `vambrace` (multi-vambrace routing, above) hosts **12 actions**:

| action | key? | what it does |
| --- | --- | --- |
| `equip` | — | mint + optional `saga` (+ optional absolute `path` destination) |
| `acquire` | — | import a mythos snapshot as a NEW vambrace |
| `saga` | live or waylaid | the human-addressable name |
| `inventory` | — | reports all existing vambraces, including waylaid (registry-driven) |
| `status` | — | server-status window: `{version, armory_dir}`; read-only |
| `furnish` | live | one-shot: a live root's stack, or root `mythos` = whole-vambrace snapshot; read-only |
| `waylay` | live | stages an active vambrace for dismantling; **requires** an inline `mythos` snapshot before the registry row is flagged waylaid (flag-only — no file movement) |
| `recover` | waylaid | clears the waylaid flag, back into active use (flag-only — no file movement); resets the `dismantle` countdown |
| `dismantle` | waylaid | requests 1-2 warn, request 3 destroys (registry row always; the files only when the path is inside the armory folder) |
| `move` | live or waylaid | relocates the vambrace's files (main db + sidecar) and updates the registry row's path; `path` = the sentinel `armory` or an absolute destination |
| `register_autoexport` | live | register a live stack root for autoexport; kept current by every signature-changing write |
| `deregister_autoexport` | live | remove a registered autoexport; the exported file is left on disk |

- Armory-level invariants: the lifecycle state lives in the armory registry (live /
  waylaid flag / gone); the file never moves except via `move`. Actions mint no `history`
  rows (the armory registry, `armory.db`, + the
  responses are their record), except the birth frames:
  `equip` / `acquire` each mint the birth frame (the birth event + the genesis row, one
  `write_id`); `saga` set/change mints one row under the vambrace's own key;
  `register_autoexport` / `deregister_autoexport` mint NO timeline row
  (ruled 2026-12-04 — out of history tracking; the `autoexport_registers`
  row is the record)

**Chain writes**
- `chain_put` — upsert by UUID or name; presence-mask fields (`name`, `intentions`, …); fresh UUIDv7 if absent. Renames and refiling are just this. `intentions` merges membership add-only (supplied entries upserted by name; unlisted memberships preserved).
- `chain_delete`
- `chain_split` — move a named set of blades into a new chain; blade UUIDs (and their reblades) travel intact
- `chain_merge` — fold one chain into another; blades appended in order, intentions unioned; folded blades whose epithets collide in the survivor auto-dedupe (the response carries the mangled blade ids)

**Blade writes**
- `blade_insert` — into a chain at an index (or end); returns the new blade UUID; runs auto-linking on the text; optional `epithet` (key-like label, per-chain case-sensitive; collision auto-dedupes)
- `blade_edit` — replace text by UUID; reconciles that blade's `name-ref` reblades; an epithet change is a CONTENT change (blank/whitespace clears; omitted = unchanged — the presence-mask convention)
- `blade_move` — within or across chains; gapless `blade_order` re-established in the same transaction; a cross-chain travel's colliding epithet auto-dedupes
- `blade_delete`
- `batch` — a list of any of the above, one transaction, all-or-nothing; each op item carries its arguments under a per-verb DECLARED key (`args_<verb>` -- the MCP client's tool-call serialization drops object-valued fields inside array items unless the schema declares them; TWO-PLACE DISCIPLINE with the standalone schemas, user ruling 2026-12-10)
- **The blade EPITHET** (user ruling 2026-12-28) rides `blade_insert` / `blade_edit` /
  `blade_move` / `chain_merge`: an optional key-like working-reference label, unique
  per chain (CASE-SENSITIVE), absent == empty/whitespace (NULL ordinal). A per-chain
  collision auto-dedupes the stored epithet to `epithet::blade_id` and flags the
  response — `epithet_deduped: true` on insert/edit/move, a LIST of mangled blade ids
  on chain_merge; the flag is present ONLY when mangling occurred. RETURN SHAPE: a
  blade with NO epithet returns the body string (the common case); WITH one, the
  two-key object `{blade_epithet, blade_body}` — applied at the blade-body slot
  across the verb responses, `get` (blade record), `get(chain)` composites, and
  `list` include_blades. EXPORTS: the epithet rides every rendering alongside the body (Furnish
  above, per format) and the mythos round trip is LOSSLESS — `acquire` restores it. RECORDING:
  the `blade_epithet_ordinal` post-image rides the
  EXISTING `historical_blades` family rows — the footprint is UNCHANGED, NO new op
  token. (NOT summonable — Identity and addressing, above; search does not probe it either.)

**Reblade writes**
- `reblade_put` — explicit src/dst UUID + `kind` + optional note
- `reblade_delete`

**Intentions**
- `intention` — the write surface for the intention space: `action: "put" | "rename" | "detach" | "attach" | "move" | "delete"` (any other action fails `unsupported_action`; only `put` mints — except `move`, whose fresh `to_intention` NAME is minted via an `intention / put` ride-along).
  - `put` = presence-masked upsert by name (`intention_id` precedence, and it must agree with a supplied name; hard nameless guard — a nameless put with an unresolvable `intention_id` is `not_found` and can never mint; a name-addressed put is idempotent and carries the `created` marker on that path; `no_autolink` 0|1 default 0 on mint; a no-op mints its `write_id`, no `history` row).
  - `rename` = by `intention_id`/name + required `new_name`; case-insensitive collision with another intention is `duplicate_name` (self excluded); the membership rows and the `no_autolink` flag travel (keyed by intention id).
  - `detach` = required `chain` (id or name); deletes the membership row if present; idempotent (`detached: true|false`; a no-op still mints its `write_id` — no `history` row, no refs); unknown intention or unresolvable chain is `not_found`.
  - `attach` = required `chain` (id or name); adds the membership row if absent; idempotent (`attached: true|false` — the detach mirror; user ruling 2026-12-06: any recorded op needs a visible tool surface); unknown intention or unresolvable chain is `not_found`.
  - `move` = the membership-side mirror of `blade_move` (ruled 2026-12-06): `chain` (REQUIRED) is the mover — a single chain id-or-name OR an array of them (batch); `to_intention` is the destination by id or name; the SOURCE intention is addressed by `intention_id`/`name` (the membership being popped). One `intention / move` history row per moved chain UNDER THE SOURCE intention (subject = the source; the two non-subject endpoints ride `historical_intention_moves`); to == from is a TRUE no-op (`moved: 0`, nothing bumped); a chain NOT under the source deflects `not_found` ATOMICALLY (one bad chain fails the whole batched call, no partial success); a chain ALREADY under the destination is a non-blocking dedupe (the move row still mints); a `to_intention` NAME that does not resolve is MINTED (an `intention / put` ride-along, emitted BEFORE the move rows), an unresolvable ID is `not_found`.
  - `delete` = while member chains exist OR ruling parents exist, rejects `not_empty` (count + a few names) and deletes nothing (the ruling-parents gate checks second — user ruling 2026-12-18: intentions are valid ruling carriers; the cascade trigger set stays EXACTLY the three delete verbs).
- A `no_autolink=1` intention is excluded from the autolink alias registry entirely (exact-mint and candidate both silenced); a minted or renamed no_autolink=0 intention enters/aliases automatically (SPEC §3.21)

**Open items**
- `open_item` — the single `action`-driven verb for the open_item space. `action: "put"`:
  presence-masked create-or-update; `open_item_id` takes precedence over `name` (open_item_id +
  different name = rename; id-addressed puts never mint — a nameless put with an unresolvable
  open_item_id is `not_found`); name-addressed responses always carry the `created` marker;
  `state` is a field, defaulting to `open` on mint only. `action: "delete"`: by `open_item_id`
  or name; incoming reblades preserved and reported. Reads stay on the generic `get` / `list` / `search` verbs.

**Rulings**
- `ruling` — the 22nd tool, the write surface for the ruling space: `action: "put" | "move" | "detach" | "delete"` (any other action fails `unsupported_action`). A ruling sits under one or more **parents** (chains / blades / open items / intentions, addressed by UUID — blades have no name, so resolution is single; a ruling is never a valid parent; intentions became valid ruling carriers — user ruling 2026-12-18) via `ruled-at` edges (parent → ruling), ordered per parent in `ruling_order` — the **fourth ordering axis** (the `blade_order` machinery verbatim; its sidecar twin is DROPPED — user ruling 2026-12-26, SPEC §3.17). No state-machine logic: `state` is a plain value against the `ruling_states` register (default `active` on mint).
  - `put` = presence-masked upsert by name; `parents` (UUID array, deduped) is REQUIRED on a fresh mint (a free-floating ruling cannot exist), optional on an update (a found ruling already has a parent: supplied = upserts fresh edges, absent = no parentage change); mint = one primary row, a row-changing update (a content column OR a gained parent) = one O1 row, a no-op = zero; the parent edges are disk-only `ruled-at` reblades. Recording (redesign 2026-12-20): `historical_rulings` = 1 only when the body is involved (a parents-only put = 0 family rows); the twin carries ONE placement row per GAINED parent (re-supplying an already-held parent records nothing — 2026-12-20).
  - `move` = the 1:1 parentage transfer (EXACTLY one live parent; one row; a move onto the current parent is a true no-op; the cascade is never invoked — a transfer is not a death; the transfer records ONE `historical_ruling_admin` row and NOTHING else — the reorder face is RETIRED, user ruling 2026-12-26).
  - `detach` = pop the listed parents WITHOUT destroying the ruling (ONE history row — the per-parent fan-out moved out, 2026-12-20: N `historical_ruling_admin` rows and NOTHING else — the reorder face RETIRED, user ruling 2026-12-26); a detach that would leave zero live parents is ORPHAN-RESCUED in the same transaction into the server-constant intention `Orphaned Rulings` (the pen is NOT a seed — user ruling 2026-12-25 reversing the same day's join; it is born on the first-ever orphanage with `no_autolink=1`, its birth row on `intention / put`; a user intention bearing the name is adopted via the lookup; an empty pen stays deletable and self-heals on the next orphanage; the rescue row only on an actual parent-gain; the pen is the last word — a detach listing the pen AND the last other parent excludes the pen from the effective detach set); popping the pen as the SOLE live parent is refused `not_empty` and deflected — with exactly one parent, `delete` `force1` is the verb that finishes the job (the drain).
  - `delete` = default REJECTS `not_empty` returning ALL live parent UUIDs; `force1` succeeds iff EXACTLY one live parent — exactly one forensic row, the **sole death gate**; its twin face is RETIRED (user ruling 2026-12-26): a death claims NOTHING beyond the forensic row.
  - **The reblade closure:** `reblade_put` / `reblade_delete` with kind `ruled-at` are rejected `protected_kind` and deflected (ruling parentage lives in this family + the structural verbs, never the public reblade surface); the kind stays in the read enums.
  - **The cascade:** a ruling left with zero live parents dies inherent / unclaimed / re-derived — triggered by EXACTLY the three delete verbs (`chain_delete` incl. its blades, `blade_delete`, `open_item` delete), each response reporting the killed rulings (`killed_rulings`, uuid + name).
  - **Mixed-parentage immunity** (user ruling 2026-12-18): chain ops (split dispositions, merge relink, delete cascade) act on a ruling via its CHAIN parent edge only — an intention parent is never cloned / moved / relinked / killed by a chain op (a mixed ruling survives its chain's delete via the intention parent); and intention delete GATES on ruling parents, so a gated intention never dies by delete.
  - **Deflection:** a write-dispatch verb like every other — its guard refusals (`protected_kind`, `not_empty`, `validation_failed`) park in the deflected cache like every guard refusal (SPEC §3.20).
  - The host-side `rulings` array on `chain_put` / `blade_insert` / `open_item` put: entries by name, each fresh entry a `ruling / put` ride-along following the host's primary row; an existing entry's `state` / `body` change claims its one O1 row, and a FRESH host edge (a parent-gain) claims one too -- `ruling / put / parent`, mirroring the standalone (the uniform-shape fix, user ruling 2026-12-27) (SPEC §3.22).

**Deflected (Failed) writes**
- `deflected_write` — the eraser for the failed content-write cache: `action: "clear"` by
  `id` (one row) or `group_id` (a whole failed batch), exactly one required. Every failed
  content-write call (verb + canonical args) is parked per-vambrace in the `deflected_writes`
  table — read through `list` (space `deflected_write`), auto-cleared in-transaction by an
  identical successful write. Memory, not an execution queue: `replay` is rejected (SPEC §3.20).
  The row's storage column is `deflected_write_ordinal` (the dense digit-based id, Stage 2 naming
  pass, user ruling 2026-12-18); records render under the API's `id` key — that key stays by ruling (the deflected cache was ruled out of the API pass's scope until its own pass).

**Reads**
- `get` — any UUID; chains return composite (header + ordered blades + intention names), others bare
- `search` — multi-probe union across all entity spaces with context windows
- `list` — an entity space with filters (chains by intention, items by state, rulings by state, …)
- `reblades_of` — incoming/outgoing edges for a UUID, filterable by `kind`
- `follow` — multi-hop traversal with a `kind` filter
- `history` — identity-only timeline history for any UUID (SPEC §3.17): the sidecar's
  `history` event rows (each self-describing — `op` + `write_id` / `write_index` /
  `history_id` / `created` on the row; IDENTITY-ONLY since the Phase-3 condensation,
  2026-12-20 -- the value slots dropped) plus the full write trace (every request
  touching the uuid via `history_refs`, deepened with that request's identity rows)
- All six take the optional **read-surface keys** (the section after §3.17) — agent
  context protection: `count` returns a window-honest `{count, total}` instead of
  the record set (a result counted before it is fetched); `emit_path` +
  `emit_format` (`json` | `ndjson` only) spill the result set to a file instead
  of the agent's context (bare payload, no envelope; read-only against the
  armory; atomic temp + `os.replace`); `count` + `emit_path` together is rejected

**Surface decisions**

- **Delete policy** — deleting a chain or blade cascade-deletes its *outgoing* reblades and *reports* incoming ones (they may still be meaningful).
- **Merge retargeting** — `chain_merge` retargets reblades aimed at the dissolved chain's header onto the survivor AND re-sources the dissolved chain's outgoing reblades onto the survivor (user ruling 2026-12-07: "otherwise it's not actually a merge" — the incoming treatment mirrored outward, clash-dedupe both ways: a pair already present under the survivor keeps it, the remove half only); the dissolved header's UUID stops resolving. (Contrast the delete policy above: a DELETE cascade-deletes outgoing reblades — merge re-sources them.)
- **Auto-link strictness** — exact name match only mints reblades; near-matches are returned as candidates, never linked silently.
- **Deflected writes are memory, not an execution queue** — a failed content write parks in the per-vambrace `deflected_writes` cache (readable via `list`, erasable via `deflected_write`); an identical successful write auto-clears its rows in-transaction; `replay` is rejected — re-issuing is a deliberate act (SPEC §3.20)

## Concretization (spec pass, 2026-11-27)

- **`write_id`** — a UUIDv7 minted once per MCP-level request (a `batch` = one request); every event of the request shares it, with a 1-based `write_rank_ordinal` ordinal (renamed from `write_ordinal`, walk 2 op 1).
  - STORAGE (walk 2, user rulings 2026-12-19): the write uuid is registered per db and stored as `write_uuid_ordinal` — WITH FKs onto each db's own registry in `history` / `history_refs` (main `uuids` / sidecar `historical_uuids`); the family/log tables carry NO copy at all -- every family row is recorded in the same request as its anchor history row, so the write uuid is derivable off it (the column DROPPED from the family tables, user ruling 2026-12-27); the readers render the uuid string back.
  - (`history_ordinal`, the dense per-event integer, is the global emission order — the `history` PK, mirrored 1:1 in `history_refs`.)
  - Every sidecar table anchoring on a history row — the two order twins, the ten family tables, and `genesis` — carries that anchor as its `history_ordinal` column (user directive 2026-12-18, Stage 1b naming pass: columns that directly correspond share the exact name); the tool surface's response KEYS (`history_id` / `write_index` / `write_id` / `uuid`) are unchanged (SPEC §3.17, "Response keys vs storage columns").
- **Timestamps** — stored as Unix epoch **nanoseconds** (`INTEGER`); the tool surface renders and accepts ISO-8601 UTC. Precision outranks human readability of the raw value.
- **UUID storage** — canonical `TEXT(36)` for v1; the `BLOB(16)` conversion is DEFERRED until the features get properly fixed up (ruled 2026-12-02 — text verifies cleanly in a regular db viewer); storage-only, tool surface unchanged.
- **Name uniqueness** — `UNIQUE` per table (per space) on all alias fields; **cross-space collisions allowed** — a name may carry real meaning at multiple strata. Consequence: auto-linking exact matches mint `name-ref` to every entity bearing the name (≤ 1 per space), each enumerated in the response.
- **Implementation** — Python 3, stdlib `sqlite3`, single stdio MCP server process (the sole write surface).

## Open items

- `history` mechanism — settled, built: the history layer is SPEC §3.17 (per-vambrace sidecar `<key>.history.db`: the `history` event timeline — one row per row-modifying event, three-id model — + the `genesis` birth frames + the `historical_vambrace_ops` family table (Phase 2 visit 1: the spun-out vambrace ops) + the `historical_open_items` family table (Phase 2 visit 2: the open_item put's wide snapshot; the write_id double anchor retired -- the write anchor rides the anchor history row, user ruling 2026-12-27); the main db keeps the 1:1 `history_refs` event mirror).
  - The one-verb mint law (primary + ride-alongs only) is the row shape.
  - The companion read-surface keys (`count` / `emit_path` / `emit_format`) on the six Reads-group verbs are the section after it.
- UUID storage → `BLOB(16)` — DEFERRED (ruled 2026-12-02): stays TEXT until the features get properly fixed up; not a scheduled finalizing step.
- Seeding agent-specific intentions — RESOLVED, amended (2026-11-30): the `seed` parameter is REMOVED — stratum seeding is server DEFAULT behavior (a constant set minted at `equip`, each with `no_autolink=1`; SPEC 5 item 2). The constant-set minting is BUILT (user rulings 2026-12-24/25): the 9 seeded terms — the backbone terms (plain names; the tag was rejected: it erroneously reintroduced the Terms space) — each its own `intention / put` event at equip; `acquire` guarantees them through a seed pass. The pen is NOT a seed (user ruling 2026-12-25): born on the first-ever orphanage.
- Autoexport root clarification (docs): state explicitly that `register_autoexport` / `furnish` may be rooted at any part of the stack — a live intention, a chain within it, or a single blade — with the exported stack extending downward from the root (currently only implicit: SPEC 3.18 names the validation rule, the DESIGN autoexport intro just says "rooted at a live UUID").
- Autoexport use case example (docs): add a use case example to the Autoexport section — core worldbuilding information kept up to date via a register, immediately available for agent orientation.
- Make setup pip-able — RESOLVED (2026-12-23, packaging branch): root `pyproject.toml` (setuptools, flat layout, dynamic version, console script `qatena`); installed via pip from the branch.
- Make Qatena available to goose with a sensible default `QATENA_ARMORY` — RESOLVED (2026-12-23, packaging branch): the armory default is now stable/absolute (`%LOCALAPPDATA%\Qatena`, `./.qatena` fallback when `LOCALAPPDATA` is unset), `QATENA_ARMORY` is an optional override, and the goose extension config is decoupled (PYTHONPATH dropped; installed package on PATH).
- Epithet export rendering — RESOLVED (user ruling 2026-12-28): YES, exports render it. Shipped in 26691cf (the renderings — all four formats, the stack signature) + 3da69b6 (the mythos IMPORT restores it, closing the round trip). Documented in Furnish / Autoexport above and in the verb-surface epithet bullet; the frozen equip/acquire/saga surface got a NARROW unfreeze for the epithet-related updates only. Search still does NOT probe epithets (the not-summonable stance) — a separate deferred item, not this ruling.
- The batch `args_blade_edit` pattern "quirk" — RETRACTED (audited 2026-12-28, before the ruling): the batch and standalone schemas' `blade_id` patterns were BYTE-IDENTICAL generic; the divergence never existed. What the audit actually found was the AXIS-BASED SPLIT — the routing keys strict (the version nibble), the entity ids generic — resolved by the pattern conform (3da69b6): ALL uuid-shaped patterns are now UUIDv7-strict (Identity and addressing, above).
- Sensible filters: the notes-as-blades pattern (agent notes under a designated intention) has no time-window query today — chain-list filters are `intention`/`name_prefix` only. Settle which list/search filters make on-demand in-scope summoning practical (e.g. `since`/`until` over `created`).