# Qatena Design

SQLite-based note storage for local AI agents, tailored to complex personal creative projects.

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
| **armory** | the storage dir for vambraces (env `QATENA_ARMORY`, default `./.qatena`): live `<key>.db` files at the top, the `<armory>/waylay/` subdir for waylaid ones, and `armory.json` - the sagas + waylays ledger (a rebuildable display cache; conflict checks never consult it); the `vambrace` tool is "the armory verb" - its 10 actions govern the dir |
| **deflected write** | a failed content-write call parked in the per-vambrace `deflected_writes` cache (verb + canonical args + error): memory for the next session, not an execution queue - `replay` is rejected; an identical successful write auto-clears its rows in-transaction; read via `list` (space `deflected_write`), erased by the `deflected_write` tool |
| **equip** | the key-less `vambrace` action that births a vambrace: mints a UUIDv7, instantiates `<key>.db` in the armory dir, bootstraps the schema, and returns the key; optional `saga` names it at birth |
| **furnish** | the one-shot export action: renders an export to a file immediately (one call, one file, no bookkeeping), opening the vambrace **read-only** - no register row, no `history` row, no stored signature; `root` selects the scope (a live stack root, or the literal `mythos`) |
| **mythos** | a whole-vambrace snapshot: all six entity spaces + meta (saga when set), in the furnish/acquire codec (md/csv/json/ndjson); the special `furnish` root and the only shape `acquire` imports; deliberately excludes deflected_writes (memory, not truth), autoexport_registers (machine-local config), and the history layer (the timeline is provenance of its file, not snapshot data) |
| **saga** | the human-facing name of a vambrace; stored in the database itself (the meta `saga` row) — the source of truth, travels with the file; mirrored in the armory ledger as a display cache; conflict-checked case-insensitively across live + waylaid |
| **stack** | the downward closure of a live root over intention → chain → blade - the unit `furnish` exports and `register_autoexport` watches; its **endpoint set** `E` = the root UUID + every chain UUID + every blade UUID in the stack, the filter set for the reblade layer |
| **waylaid** | a vambrace suspended in the server-controlled `<armory>/waylay/` dir: not routable by routed verbs, exports inert; the file location IS the lifecycle state — live (armory top) / waylaid / gone (dismantle request 3) |

Themed after a chain weapon system in the project that prompted this design. The relational model (overlapping intentions, first-class blades, UUID reblades) intentionally goes beyond what the old markdown/filesystem system could express.

## Identity and addressing

- Immutable **UUIDv7 key IDs** are the identity for all tracked entities: chains, blades, intentions, open items, rulings. The sidecar timeline's dense integer `history_ordinal` (per event) and internal lookup registers are the exceptions; the timeline's `write_id` is a UUIDv7 minted per request (§3.17). Storage columns carry the '<thing>_id' monikers -- entity-PK stage, user ruling 2026-12-18, under the naming convention ("ids that are uuid-based can retain the '<thing>_id' moniker"): `chains.chain_id`, `intentions.intention_id`, `blades.blade_id`, `open_items.open_item_id`, `rulings.ruling_id`; the API still renders the `id` key until the deferred API pass renames the keys to the actual types. The `<thing>_name` family landed the same way (user rulings 2026-12-18, checkpoints e1eada9 / 6fcdac4 / 74e7a36 / 674b73c): `chains.chain_name` / `intentions.intention_name` / `open_items.open_item_name` / `rulings.ruling_name`, plus the state registers' PKs `open_item_states.open_item_state` / `ruling_states.ruling_state` (FK clauses retargeted) -- under the STANDING RULE "unless explicitly mentioned for whatever reason, the column renames apply to their live AND historical tables" (the four twins renamed with their live tables); the API still renders the `name` key until the deferred API pass. The `<thing>_body` family landed the same way (user rulings 2026-12-18, checkpoints 3d5cab1 / 51de42c / 6e21b22): `blades.blade_body` / `open_items.open_item_body` / `rulings.ruling_body` -- with the twins `historical_blades.blade_body` (the former `blade_text`, an early disambiguation the user resolved after verifying it mirrors `blades.text`) / `historical_open_items.open_item_body` / `historical_rulings.ruling_body`; the API still renders the `text` / `body` keys until the deferred API pass.
- UUIDv7 gives creation-time ordering and global uniqueness without a central counter.
- **Names are aliases, not identity**: every named entity carries a human-facing name that is queryable and renameable. Nothing structural references a name.
- Reblades reference immutable UUIDs only, so renames, splits, merges, and blade rewrites are **reference-neutral**.

## Interface layer

A **stdio MCP server** (goose extension). The tool surface is **verb-level**: a small number of well-shaped, composite, batch-capable operations — one logical operation is one call, not raw data access. Rationale: LLM round-trips dominate cost; tool count has recurring context cost (goose performs best under ~25 enabled tools); a resident server keeps DB state warm across calls. Where an entity's operations naturally form a set, they consolidate into **one verb with an `action` parameter** rather than separate verbs — armory control does this today (`vambrace`), and so do the `open_item` write surface (SPEC §3.19), the `ruling` write surface (SPEC §3.22), and the `deflected_write` cache eraser (SPEC §3.20).

## Multi-vambrace routing

One server process, many vambraces: each project gets its own Qatena database file. The armory verb,
`vambrace` (`action: "equip"`), mints a UUIDv7, instantiates `<key>.db` in the armory dir
(env `QATENA_ARMORY`, default `./.qatena`), bootstraps its schema, and returns that UUIDv7 as the
vambrace's **key** — every other verb call carries that key in a required `vambrace`
argument, and the server routes the call to the right file. `action: "acquire"` is the
second creation path: it imports a mythos snapshot (a whole-vambrace snapshot file) as a NEW
vambrace — the minted key is the armory's; the file's carried key is provenance.

Routing state is the files themselves — an existence check in the armory dir — so there is no
registry to persist and routing survives server restarts. There are two locations, and the
location IS the state: the armory top level (LIVE, routable) and the `<armory>/waylay/` subdir
(WAYLAID: suspended — not routable by routed verbs, exports inert), managed by `waylay` /
`recover` / `dismantle`; no state column anywhere. The key rules:

- **Strict vambrace-or-nothing** — every call is routed by an explicit key.
- **No default vambrace, ever** — a default would let an un-oriented agent land in the wrong
  project's data.
- **Fail closed** — missing key → `missing_vambrace`; malformed key → `malformed_vambrace`;
  well-formed key with no file → `unknown_vambrace`. The server never silently creates or
  falls back.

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

**The reblade layer.** An optional `reblade_fidelity` (`none` | `in` | `out` | `both`,
default `out`) selects which reblade rows the file carries, against the stack's **endpoint
set** `E` = the root UUID + every chain UUID + every blade UUID in the stack. Rows are
carried as **dead identifiers** — `{src, dst, kind}` + `note` when present — fetched in one
query over `reblades` (the kind VALUE rendered via the `reblade_kinds` register JOIN — normalization step 2); endpoints are never resolved or traversed, so no mode can pull
referenced content into the export: every export is bounded and non-recursive by
construction.

- `none` — no reblade rows
- `out` — rows with `src` in E (the stack's outbound references) — the default
- `in` — rows with `dst` in E (backlinks: outside → inside)
- `both` — rows with either endpoint in E

Each row appears exactly once, sorted by `(src, dst, kind, note)`. Per format: `json` gains
top-level `reblade_fidelity` + `reblades`; `ndjson` appends `{"space": "reblade", "src",
"dst", "kind"(, "note")}` lines after the entity lines; `csv` is
`space,uuid,name,src,dst,kind,pos,text,note` (reblade rows leave `uuid`/`name` blank); `md`
renders outgoing rows as `<!-- kind -> dst -->` comment lines under the owning entity (plus
`<!-- note: ... -->`), and `in` / `both` add a trailing `## Inbound` block of
`- src [kind] -> dst` rows — in `both`, a row with both endpoints inside the stack renders
exactly once (under its `src` owner), never duplicated into the block. Liveness caveat: the
file carries reblade identifiers, not endpoint liveness — a deleted external endpoint leaves
its UUID in the file until the reblade row itself changes.

**The mythos root.** `root` may instead be the literal `mythos`: the whole-vambrace
snapshot, payload `{exported_at, key, saga?, spaces: {chains, blades, reblades, intentions,
open_items, rulings}}` — all six entity spaces in the bare-record vocabulary
(NULLs omitted), plus the meta: the `key` is the source vambrace's key (provenance, not
identity — `acquire` mints a new one) and the `saga` from meta (omitted when unset).
Excluded by design: `deflected_writes` (declared memory, not truth) and
`autoexport_registers` (machine-local config; an acquired vambrace starts with none). One
codec, two directions: the same `md` / `csv` / `json` / `ndjson` render serves `furnish`
(root = `'mythos'`) out and `acquire` in; a mythos round-trip is identical in all four
formats except `exported_at`, the new key, and the acquired db's birth (write 1 + its genesis row).
`reblade_fidelity` is inapplicable to mythos (the whole db is the scope) and is rejected if
supplied.

Autoexport (below) is this same render, kept current by the server.

## Autoexport

Autoexport builds on furnish: a **register** names the same furnish export — a stack root,
a destination file, a format, a reblade layer — plus a stored signature, and the server
keeps the file current instead of rendering once.

After every committed write (one post-commit check in the server's routed write path;
`batch` = one check for the whole transaction; read verbs and the register / deregister
actions themselves are excluded), each active register's **stack signature** is compared
against its stored `last_sig`. The signature is a stable content-only hash over the ordered
stack and the register's reblade layer: `(root uuid, root space, root name, fidelity mode)`
+ per chain `(uuid, name, sorted intention names, [(blade uuid, text)] in pos order)` + the
sorted reblade rows (SPEC 3.18). On change, a detached child process
(`python -m qatena.autoexport <vambrace> <root> <path> <format>`) re-reads committed truth
and re-lands the file with the exact furnish render — so the file is always the current
truth while the tool return stays fast: change identification stays in the server process,
file writing in the side process.

**Why signature-diff** (rather than extending the per-write transaction footprint): the
footprint would need every write handler to record every structurally-relevant UUID —
membership changes, blade re-parenting, membership unions in merges — fragile by
construction. A bounded read of the stack is *provably* correct for "did the stack change,
in any way" and costs nothing measurable at this scale. Timestamps, `history` rows are excluded, so no-op upserts don't re-export — but a chain refiled into / out
of a registered intention does (membership is content), and the chain's own register
re-exports too (its intention list is in its signature). A blade root's stack is
`(uuid, text)` only, so moving a registered blade between chains does not re-export it (a
move changes no reblade row).

**The fidelity mode is signed.** Changing the register's `reblade_fidelity` re-exports, and
a reblade write re-exports exactly the registers whose mode includes the row's direction —
an outside → inside write never re-exports an `out` register; an inside → outside write
never re-exports an `in` one. Renaming an external endpoint re-exports nothing (no endpoint
name is carried).

Registration does a **synchronous first export** (the response reports the initial write);
a failed first export keeps the register with `last_sig` NULL, so the next write to the
vambrace re-exports. The child process opens the vambrace **read-only** (re-reading its own
register row first — absent, i.e. deregistered in flight, is a clean no-op: no file write,
no `history` row), then does exactly one small read-write transaction (store `last_sig` /
`last_emitted` — no `history` row: the register's row records the event; re-exports are sig-gated) — the one sanctioned exception
to the server-as-sole-write-surface rule. A failed export leaves the signature stale, so the
next changed write re-triggers: self-healing with no queue or retry bookkeeping.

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
| `chains` | chain_id (UUIDv7), chain_name, created, updated | Headers may be **stubs** (zero blades) |
| `intentions` | intention_id (UUIDv7), intention_name, no_autolink flag | 1 = excluded from the autolink alias registry entirely |
| `chain_intention_map` | chain_id, intention_id | M2M — independent and **overlapping** groups |
| `blades` | blade_id (UUIDv7), chain_id, blade_body | |
| `blade_order` | chain_id, blade_id, blade_pos | One total order per chain (gapless 0..n−1) |
| `ruling_order` | parent_id, ruling_id, ruling_pos | The fourth ordering axis: a ruling's per-parent slot list, essentially identical to `blade_order` (gapless 0..n−1 per parent); no FK — the parent is polymorphic (chain / blade / open item / intention), the three delete verbs sweep a dying parent's slots explicitly (intention delete GATES on ruling parents — user ruling 2026-12-18 — so it never sweeps) |
| `reblades` | src_uuid, dst_uuid, reblade_kind_ordinal, note?, created | No UUID of its own — the `(src, dst, kind)` VALUE triple is the identity (the PK, stored as `(src_uuid, dst_uuid, reblade_kind_ordinal)` — Phase 3 normalization step 2, user ruling 2026-12-18: the edge carries the `reblade_kinds` register's ORDINAL, not the value string); polymorphic over the whole UUID space |
| `reblade_kinds` | reblade_kind_ordinal (dense value-ordinal INTEGER PK — Phase 3 normalization step 1, 2026-12-18), reblade_kind (NOT NULL UNIQUE — renamed from `kind`, step 2) | The seeded kinds register (the 8 kinds); the sidecar carries its OWN twin `historical_reblade_kinds` — the self-contained-lookup pattern, step 2; the CHECK/REVIEW surface reads the `v<Table>` views `vReblades` / `vHistorical_reblades` — denormalizing the ordinal back to its register TEXT, exposed under the register's disambiguated column name `reblade_kind` AS-IS — NO stripping aliases (pass 0, user ruling 2026-12-19; user correction 2026-12-19; production rendering keeps the JOINs) |

**Invariants**

- `blade_order` indices are **gapless per chain**, maintained in the same transaction as any blade insert/delete/move: a full gapless rebuild when an existing blade's slot shifts, a targeted append/removal for tail-only legs (visit 5 shift gate, ruled 2026-12-07 — the gapless invariant holds either way). Storage columns disambiguated per table (user ruling 2026-12-18): `blade_pos` / `ruling_pos` (main + twins); the API response keys stay `pos` via the blade-side render-boundary aliases until the API pass.
- `ruling_order` slots are **gapless per parent**, re-established in the same transaction as the ruling verb that changes them; a parent that ends a verb empty contributes no ordering rows; the sidecar `historical_ruling_order` keeps the complete post-verb slot lists anchored by the verb's first own minted row (append-only, no `history_refs` mirror — the `historical_blade_order` parity invariants, SPEC §3.17).
- `reblades` endpoints are any UUID in the tracked-entity space (chains, blades, intentions, open items, rulings); endpoint *type* is implicit in the UUID, never stored as a column.
- Intention membership is **chain-only** — intentions are the view layer of the note space; operational entities are not filed into intentions. Membership is unconstrained in degree: a chain can belong to any number of intentions (including zero), and an intention can contain any number of chains — groups are independent and overlapping by design.

### Non-core tables (creative-project tracking)

| Table | Columns (rough) | Notes |
|---|---|---|
| `history` (sidecar) | history_ordinal (per-event dense integer, global emission order), write_id (the request's UUIDv7), write_ordinal (1-based ordinal within the request), op, subject_uuid (the subject), field, old_val?, new_val?, timestamp | The append-only event timeline: one row per row-modifying event (the verb's primary + its ride-alongs; verb-inherent consequences mint nothing, §3.17); the former main-db `logs` table is retired (no title, no raw JSON body); the sidecar file also holds the `genesis` birth frames, the `historical_blade_order` / `historical_ruling_order` snapshot logs, the `historical_vambrace_ops` family table (Phase 2 visit 1), and the `historical_open_items` family table (Phase 2 visit 2: the open_item put's wide snapshot, the write_id double anchor; pass 1, user rulings 2026-12-19: the state slot is `open_item_state_ordinal`, FK onto the sidecar's own seeded register `historical_open_item_states`) and the `historical_intentions` family table (Phase 2 visit 3: the intention put's wide snapshot -- intention_name + no_autolink, the subject derived from the anchor; the orphan-rescue pen birth rides it since user ruling 2026-12-18 -- op `intention / put`, seeded no_autolink=1) and the `historical_chain_intention_map` family table (Phase 2 visit 3: the detach's AND attach's chain endpoint -- the non-subject endpoint, the subject being the intention) and the `historical_intention_moves` family table (Phase 2 visit-3 extension: the move's TWO non-subject endpoints -- chain_id (the mover) + to_intention_id (the destination), the subject being the SOURCE intention, never repeated) and the `historical_chains` family table (Phase 2 visit 4: the chain put's wide snapshot — the post-put name, covering the fresh birth + the rename's post-image (the orphan-rescue pen birth MOVED OUT — user ruling 2026-12-18: the pen is an intention now, riding `historical_intentions`); `chain / delete` mints zero family rows; the `chain / split` driver carries its new chain's name on the driver's history_ordinal — user ruling 2026-12-07, a standard header, no specialized table) and the `historical_blades` family table (Phase 2 visit 5: the live blades value-address mirror — chain_id + blade_id + blade_body + the `reordered` flag; EVERY claiming blade op's row gets exactly one family row; split / merge bypass it); and the `historical_reblades` family table (Phase 2 visit 6: the reblade family floor -- the basic family first, rulings ignored this pass -- kind + dst_uuid + the reclaimed note; the remove row's note NULL, ruled 2026-12-09; every claiming reblade op's row gets exactly one family row -- birth or the note-update's post-image; Phase 3 normalization step 2, user ruling 2026-12-18: the kind payload IS `reblade_kind_ordinal`, FK onto the sidecar's OWN seeded register `historical_reblade_kinds` -- the self-contained-lookup pattern, seeded at equip/bootstrap with the same 8 seeds / ordinals, the pattern extrapolating to any future lookup table; the capture feeds the ordinal it wrote live); visit 7, ruled 2026-12-18, F5 UNIFIED: the ruled-at parentage payloads ride the SAME table -- kind='ruled-at', dst_uuid = the parent endpoint, the column reading as "the endpoint that is not the HID subject" since the subject of every ruling-verb row is ALWAYS the ruling (user ruling 2026-12-18), note NULL except a `ruling / move` row whose note carries the OLD parent's uuid -- the transfer's only unrecoverable datum); and the `historical_rulings` family table (Phase 2 visit 7: the ruling put's wide snapshot — ruling_name / ruling_state_ordinal / ruling_body, the state slot
the ordinal since normalization pass 2 (user rulings 2026-12-19; FK onto the sidecar's
own seeded register `historical_ruling_states`), fed by the `ruling / put` CONTENT rows only — the fresh mint + the O1 update + the host-side ride-along fresh/O1 rows; id / created / updated excluded; the pen birth rides `historical_intentions`); and the `historical_chain_merges` family table (2026-12-18 field-sweep gap-fix, user ruling 2026-12-18: one row per merge, `into_uuid` = the survivor's uuid — the driver's `into` parameter, whose pre-stamp value-slot carrier died with the 2026-12-07 COMPLETE flip; the row set is unchanged — the driver remains the merge's only history row); the `historical_blade_order` twin is SHIFT-GATED as of visit 5 — it fires only on genuine rebuilds (an existing blade's slot position changed); tail appends / tail deletes / tail landings write zero order rows (Option B honored as written; the complete-post-list-per-verb reading had fanned quadratically); chain_merge is TWIN-EXEMPT (user ruling 2026-12-07: the append is intrinsic — the replay unit is the verb itself); never a reblade endpoint |
| `open_items` | open_item_id (UUIDv7), open_item_name, open_item_state_ordinal, open_item_body, created, updated | open_item_state_ordinal → `open_item_states(open_item_state_ordinal)` -- the indexed-value reference (normalization pass 1, user rulings 2026-12-19); the API boundary keeps the `state` value vocabulary; the CHECK/REVIEW surface reads the view `vOpen_items` (denormalizing back to the register TEXT, `open_item_state` exposed AS-IS -- NO stripping aliases); production rendering keeps the JOIN |
| `open_item_states` | open_item_state_ordinal (dense value-ordinal INTEGER PK — Phase 3 normalization step 1, 2026-12-18), open_item_state (NOT NULL UNIQUE) | e.g. open / shelved / resolved; the sidecar carries its OWN twin `historical_open_item_states` -- the self-contained-lookup pattern extended, pass 1 (user rulings 2026-12-19; same 3 seeds / ordinals, seeded at bootstrap); the CHECK/REVIEW surface reads `vOpen_items` / `vHistorical_open_items` (the pass-0 convention; `open_item_state` AS-IS) |
| `rulings` | ruling_id (UUIDv7), ruling_name, ruling_state_ordinal, ruling_body?, created, updated | ruling_state_ordinal → `ruling_states(ruling_state_ordinal)` — the indexed-value reference (normalization
pass 2, user rulings 2026-12-19); the API boundary keeps the `state` value vocabulary; the
CHECK/REVIEW surface reads the view `vRulings` (denormalizing back to the register TEXT,
`ruling_state` exposed AS-IS — NO stripping aliases); parentage is `ruled-at` reblades (no column — the fourth ordering axis, `ruling_order`), ordered per parent |
| `ruling_states` | ruling_state_ordinal (dense value-ordinal INTEGER PK — Phase 3 normalization step 1, 2026-12-18), ruling_state (NOT NULL UNIQUE) | load-bearing markers (active / retracted / corrected / final) are **state values, not prose**; the sidecar carries its OWN twin
`historical_ruling_states` — the self-contained-lookup pattern extended, pass 2
(user rulings 2026-12-19; same 4 seeds / ordinals, seeded at bootstrap); the CHECK/REVIEW
surface reads `vRulings` / `vHistorical_rulings` (the pass-0 convention; `ruling_state` AS-IS) |
| `history_refs` | history_ordinal, write_id (UUIDv7), write_ordinal, subject_uuid | The 1:1 event mirror of the sidecar `history` — the same `history_ordinal` set, landed in the same spanning transaction (never out of sync); `subject_uuid` = the SUBJECT entity. The main db's join index to the sidecar timeline (§3.17) — append-only, permanent, outlives every entity it names |

The unified UUID/reblade space dissolves the source system's `ruling_tags` and `open_items.refs` prose-reference columns: those relationships become ordinary reblade rows. Likewise `history_refs` replaces any free-text "affected items" list: writes are queryable by UUID, and the rows mirror the sidecar's events 1:1 in the same spanning transaction, so they cannot drift.

**Value-register normalization (Phase 3, step 1 — user ruling 2026-12-18).** The three registers (`open_item_states` / `ruling_states` above, `reblade_kinds` with the core tables) carry dense value-ordinal INTEGER PKs (`<thing>_ordinal` — the rowid alias, "like `history`"; the seeds carry explicit dense ordinals, new values auto-assign max+1 via the alias). **Step 2 (same day, user rulings 2026-12-18 — the indexed-value reference, the reblade family first):** "change: reblades.kind = reblade_kind_ordinal / reblade_kinds.kind = reblade_kinds.reblade_kind / Then, go through everywhere relevant to update the SQL statements to reflect normalized references." The KIND leg is now indexed — `reblades.reblade_kind_ordinal` FKs `reblade_kinds(reblade_kind_ordinal)` (the value column renamed `kind` → `reblade_kind`), and the sidecar carries its OWN kinds register `historical_reblade_kinds` (ordinal PK + value, seeded at equip/bootstrap with the same 8 seeds / ordinals) for `historical_reblades` to reference. Governing principle (user, verbatim): "We want lookup tables to be self-contained within each db per whatever is actually getting looked up" — extrapolated to any future lookup table (a live register + a seeded historical twin, seeded directly alongside its live counterpart; same seeds, same ordinals). Write direction: a per-VAMBRACE-cached helper (`_kind_ordinal(conn, value)` in verbs.py; `{main-db path: {value: ordinal}}` — the register grows only at acquire, frozen per vambrace thereafter; a future register-write path MUST invalidate; a miss raises fail-closed); `mint_name_refs` gained the `kind_ordinal` parameter (callers pass the resolved ordinal — autolink cannot import verbs' helper, circular). Read direction: no cache — render sites JOIN the register and alias the value back (API / response vocabulary stays `kind` on values; the API rendering layer is explicitly out of scope beyond parsing data in / out). The protected-kind guard stays VALUE-level (2 Python checks at the public reblade handlers — caller-boundary enforcement; SQLite has no caller identity); the ruling machinery's edge ops are trusted by construction; `RULED_AT` stays as vocabulary. **Pass 1 (user rulings 2026-12-19): the open_item state leg landed** — `open_items.open_item_state_ordinal` FKs `open_item_states(open_item_state_ordinal)` (the value column keeps `open_item_state` — the naming pass disambiguated it), the sidecar carries its OWN register `historical_open_item_states` (ordinal PK + value, seeded 1 open / 2 shelved / 3 resolved directly at bootstrap — the self-contained-lookup pattern extended) and `historical_open_items`' state slot is the ordinal (FK onto the sidecar register — the family snapshot carries the ordinal); resolver `_open_item_state_ordinal(conn, value)` — register-specific, per-vambrace cache (no generic funnel); read direction: production rendering JOINs and renders the VALUE under the API's `state` key (the get override + the list select JOIN-alias; `_oi_render` resolves the slot via a direct register read) — the API boundary unchanged (the response key `state`, the tool param `state=` on values, the mint default `open`, the not-clearable guard — value-level); the CHECK surfaces read `vOpen_items` / `vHistorical_open_items`, exposing `open_item_state` AS-IS (the NO-stripping rule travels). **Pass 2 (user rulings 2026-12-19): the ruling state leg landed — THE SEQUENCE IS
COMPLETE (all three legs: reblades pass 0, open_item pass 1, ruling pass 2)** —
`rulings.ruling_state_ordinal` FKs `ruling_states(ruling_state_ordinal)` (the value column
keeps `ruling_state`), the sidecar carries its OWN register `historical_ruling_states`
(ordinal PK + value, seeded 1 active / 2 retracted / 3 corrected / 4 final directly at
bootstrap — the self-contained-lookup pattern) and `historical_rulings`' state slot
is the ordinal (FK onto the sidecar register); resolver `_ruling_state_ordinal(conn, value)`
 — register-specific, per-vambrace cache (no generic funnel); read direction:
production rendering JOINs and renders the VALUE under the API's `state` key (the get
override + the list select JOIN-alias; `_ruling_response` + the put/delete response
comprehensions resolve the ordinal slot via a direct register read) — the API
boundary unchanged (the response key `state`, the tool param `state=` on values, the mint
default `active`, the plain-value/no-state-machine guards — value-level); the CHECK
surfaces read `vRulings` / `vHistorical_rulings`, exposing `ruling_state` AS-IS (the
NO-stripping rule travels); `deflected_writes` off-limits. No migration machinery — re-emit policy. **Pass 0 (user rulings 2026-12-19): the `v<Table>` VIEW layer** — the convention (user, verbatim): "As a general convention, I prefer vOpen_items/vHistorical_open_items/etc. It helps disambiguate in my db viewer." A view denormalizes an ordinal reference back to its register's TEXT value — "we almost never want to check against ordinals because that doesn't tell us if we're storing correctly" — so the CHECK/REVIEW surfaces (the battery, the stress snapshot, the test helpers' value reads) read the VIEWS while production rendering (responses / mythos / autoexport) KEEPS the register JOINs. **NO stripping aliases** (user correction 2026-12-19, verbatim: "Don't strip away the type label in the view. That completely defeats the renames we did" — the original `AS kind` aliases are GONE; a view exposes the register's DISAMBIGUATED column name as-is: `reblade_kind`, never `kind`. The rule generalizes to the future passes' state views — `open_item_state` / `ruling_state`, never bare `state`). Built: `vReblades` (main) + `vHistorical_reblades` (sidecar), the reblade tables already ordinal-normalized in step 2; register-specific resolvers only — no generic ordinal funnel (user ruling: "We'll have more ordinals later as we normalize content"). Sequence: pass 0 (the reblade views) → pass 1 (`open_item_states`) → pass 2 (`ruling_states`), each checkpointed — ALL THREE COMPLETE as of pass 2 (user rulings 2026-12-19) — "Don't mix'n'match when normalizing as that will make it harder to identify bugs as they arise."

`open_items` carries seven NULL-defaulted freeform tracking columns — `freeform_current` / `freeform_pending` / `freeform_total` (INTEGER) and `freeform_next` / `freeform_last` / `freeform_due` / `freeform_priority` (TEXT) — for quantity / key-position / due / priority tracking. The future open_item contract exposes them as seven OPTIONAL fields without the `freeform_` prefix (see SPEC open_items note).

**The terms entity is dropped (SPEC 5 item 4, RESOLVED).** Provenance: agent-inherited from the reference's `terms` table (a 71-row sectioned glossary), never ratified — no recorded decision. The user's rationale for concepts-as-chains: this is not a dictionary — every concept is a messy multi-fact closure, and the agent needs the full closure or it invents from statistically likely priors. A chain carries that shape (facet per blade, relations as reblades, `follow` is the closure traversal, name-ref autolink targets the chain by name); a term record can only hold an undifferentiated blob. Replacement, three layers: chains crystallise one idea; intentions are context views — seeded permanent strata (server-seeded at equip) plus ad-hoc working sets minted on first filing, the many-to-many membership with chains *being* the strata mechanism; reblades connect. A name with no body of its own is an entryless chain (`chain_put` with a name only) — registered name and reblade endpoint; the shallow registry view is `list(space="chain", filter={"intention": <stratum>})`. Names are globally unique (one string = one referent); the autolink alias union is flat and wide (three tables — chain / intention / open item names; rulings are never autolink targets), exact matches mint automatically, candidates are never linked, every non-name-ref kind (other than `ruled-at`) is an explicit `reblade_put`; cross-stratum homonyms are the recorded boundary (stratum-scoped matching is the future option, not built). A `no_autolink` flag excludes an intention from the alias registry entirely; the 21st tool `intention` toggles it on an existing intention, and stratum seeding is server-default behavior (the original `seed` parameter is removed — SPEC 5 item 2).

## Reblade semantics

`kind` expresses the reblade's **semantic relationship** — never the endpoint type.

Seeded kinds: `name-ref` (mentions by name; the kind auto-linking mints at write time) · `supersedes` · `part-of` · `source` (provenance) · `see` (loose relatedness) · `conflict` (the endpoints contradict) · `depends-on` (one gates the other) → `ruled-at` (ruling parentage, direction parent → ruling — the fourth ordering axis's edge kind; PROTECTED on the public reblade surface: `reblade_put` / `reblade_delete` with it are rejected `protected_kind` and deflected — the closed account is the `ruling` verb family plus the structural verbs, SPEC §3.22; the kind stays in the read enums). The set is extensible as needs surface. The `reblade_kinds` register carries a dense `reblade_kind_ordinal` INTEGER PK under the same normalization (step 1, 2026-12-18); step 2 (same day) renamed its value column `kind` → `reblade_kind` and made `reblades` reference the ORDINAL (`reblade_kind_ordinal`) — the value vocabulary stays at the API / prose level via the register JOINs. Pass 0 (user ruling 2026-12-19) layers the `v<Table>` VIEW convention on top: `vReblades` / `vHistorical_reblades` denormalize the ordinal back to its register TEXT value — under the register's disambiguated column name `reblade_kind`, exposed as-is with NO stripping alias (user correction 2026-12-19) — for the CHECK/REVIEW surfaces (production rendering keeps the JOINs).

**Auto-linking:** when text is written (blade insert/edit, chain put), exact name matches mint `name-ref` reblades; anything less than exact returns *candidates* in the response — the server never links silently. Rulings are never autolink targets: the alias registry is the chain / intention / open item name columns only (rulings attach via the `ruled-at` edge family, never word-boundary matching).

## Revision tracking

Settled, built this pass: the history layer owns the timeline. The sidecar `<key>.history.db` holds the **`history` table** — one row per row-modifying event (`history_ordinal`, `write_id` (the request's UUIDv7), `write_ordinal`, `op` (the verb's `class / action` recorded token), `subject_uuid` (the subject), `field`, `old_val` → `new_val`, `timestamp`), all-scalar, no JSON, no body (the former main-db `logs` table is retired: no title, no raw JSON) — plus the **`genesis`** birth-frame index (one row per lineage birth: `equip` / `acquire`; `regenesis` when the deferred rewind lands). The main db keeps the live projection plus **`history_refs`** — the 1:1 mirror of the sidecar's event keys (`history_ordinal`, `write_id`, `write_ordinal`, `subject_uuid` = the subject), landed in the same spanning transaction: the same `history_ordinal` set in both files, never out of sync; append-only and permanent. **One user-requestable verb = one `history_ordinal`:** a write's rows are the PRIMARY (the verb's own row) + the RIDE-ALONGS (parameters that independently describe a discrete action — `saga` on `equip`, `intentions` on `chain_put` / `chain_split`); everything verb-inherent mints nothing (replay re-fires the recorded verb and re-derives it). `chain_split` / `chain_merge` claim their one anchored driver row, which anchors the **`historical_blade_order`** / **`historical_ruling_order`** snapshot logs (the post-verb slot lists of every chain / parent whose order the verb changes); a true no-op mints nothing. `history` returns the entity's event rows with its full write trace (every request touching it via `history_refs`, each deepened with that request's rows), so field-level old→new and the coarse per-request trace arrive in one response. Per-verb row sets (the mint map, SPEC §3.17): the primary + ride-alongs only — `chain_put` header + intention-entity ride-alongs + attach ride-alongs; `chain_split` driver + fresh-intention ride-alongs + the ruling clone / move rows (the split's intention attaches are INTRINSIC — ruled 2026-12-06 — NO attach rows; a split never cascade-kills); `chain_merge` the driver alone (the ruling relink is disk-only); blade writes the blade row (autolinks disk-only); explicit reblades first-class (an idempotent duplicate add mints nothing; `ruled-at` is refused on this surface — `protected_kind`); deletes one forensic subject row; the `ruling` verb mints its per-action rows — `put` primary / O1, `move` the transfer row, `detach` one row per detached parent + the orphan rescue's pen birth row and rescue row, `delete` the forensic row under `force1` (the sole death gate) — with the host-side `rulings` array on `chain_put` / `blade_insert` / `open_item` put riding as `ruling / put` ride-alongs (SPEC §3.22). `equip` / `acquire` mint the birth frame (acquire: the birth event ONLY — no per-entity import rows, no saga row); `saga` set/change mints its one row; `register_autoexport` / `deregister_autoexport` mint NO timeline row (ruled 2026-12-04 — out of history tracking; the `autoexport_registers` row is the record). Machine columns, the live `blade_order` table, reblade notes, deflected writes, and no-op writes mint nothing. Rows and refs never cascade with the entity — a dissolved header stays recoverable via history. **Phase 2 visit 1** (ruled 2026-12-05; built + confirmed by the user 2026-12-05): the vambrace op family (the `equip` / `acquire` births + the `saga` rows) is spun out into the sidecar's **`historical_vambrace_ops`** — one row per claiming `history` row (PK = that row's `history_ordinal`, FK onto the sidecar's `history`), WIDE new-value-only columns (the op tells replay which column to read: `source_uuid` = the own key on equip, the SOURCE vambrace's key on acquire; `saga` = the value on the saga rows); the claiming rows' value slots carry the spin-out stamp `--->[PHASE 2]` INSTEAD of the payload (the `history` columns are never dropped as spin-outs land; the stamp flips to `[PHASE 2][COMPLETE]` when the user confirms the table). **Phase 2 visit 2** (ruled 2026-12-05; built `aadda0b`; CONFIRMED by the user 2026-12-05 - the stamp flip landed in the confirmation pass): the `open_item` family is spun out into the sidecar's **`historical_open_items`** - one row per claiming `history` row (PK = that row's `history_ordinal`, FK onto the sidecar's `history`; the request's `write_id` rides as a regular column - the double anchor, "the pair catches a whole payload"), the WIDE SNAPSHOT shape: the complete post-put image of the item's ten content columns (the recorded datum is the state after the verb, not the delta; a clear records NULL) - replay re-fires the put with all ten columns supplied (NULL where the snapshot is NULL) and the live verb's presence-masked diffing reproduces exactly the change, clears included; `open_item / delete` mints NO family row (replay walks the main `history` as the source of truth) and its single row carries the family stamp (ruled 2026-12-05: a family's delete token joins the stamping lifecycle - `--->[PHASE 2]` during the shape work, `[PHASE 2][COMPLETE]` after confirmation; the open_item family is confirmed, so the put's and the delete's rows both carry `[PHASE 2][COMPLETE]`); the host-side `rulings` ride-alongs carry no family payload (rulings get their own shape-establishing visit). The PK0 value-index form (NULL = index 0 in the value register, "even if it wasn't actually seeded" - the user's stated method to prevent errant NULL writes during replay) is the Phase 3 normalization direction for indexed value forms, not the Phase 2 raw wide shape. **Phase 2 visit 3** (ruled 2026-12-06; BUILT 2026-12-06, put + delete + rename + detach + attach; move joined as the visit-3 extension; CONFIRMED by the user 2026-12-06 — the stamp flip landed in the confirmation pass, all six tokens' rows carrying `[PHASE 2][COMPLETE]`): the `intention` family's put AND rename spin out into `historical_intentions` - the wide snapshot of the entity's ENTIRE content surface (intention_name + no_autolink); the subject uuid rides the anchor (the family tables never repeat it - "derived on the JOIN walk"), so the table carries no intention_id; the chain_put / chain_split ride-along mints land there too, the family op; the rename's post-image (the new name + the traveling flag) rides the SAME table. The detach's AND the attach's chain endpoints ride `historical_chain_intention_map` (the non-subject endpoint - the subject is the intention, ruling 2026-12-06). The move's TWO non-subject endpoints ride `historical_intention_moves` (chain_id = the mover + to_intention_id = the destination - the subject being the SOURCE intention, never repeated): one `intention / move` row per moved chain, stamped, subject = the source; a batch of N chains = N rows under ONE write_id with write_ordinal spanning them; a fresh `to_intention` NAME spawns an `intention / put` ride-along emitted BEFORE the move rows; to == from is a true no-op (moved: 0); a chain NOT under the source deflects not_found ATOMICALLY (one bad chain fails the whole batched call); a chain ALREADY under the destination is a non-blocking dedupe (the move row still mints). The core principle: a deliberate, discrete entity-relationship action mints its own row; an inherent consequence of an aggregate operation doesn't - `chain_merge`'s intention moves mint NOTHING (the union is preservation, not relocation). `intention / attach` is a new standalone surface action (user ruling 2026-12-06: any recorded op needs a visible tool surface); the chain_put ride-along attach mint IS NOW BUILT (each newly inserted membership mints the attach ride-along under the intention); the chain_split's attaches are INTRINSIC (user ruling 2026-12-06: the membership duplication is verb-inherent, like chain_merge's map union -- disk-only, NO rows). `intention / delete` mints NO family row (the visit-2 precedent) and its row carries the stamp. **Phase 2 visit 4** (ruled 2026-12-06; BUILT 2026-12-06, the chain family's put + delete increment; PUT + DELETE CONFIRMED by the user 2026-12-06 -- put's earlier hold (the per-token stamp vs the same-token DEFERRED pen-birth site) resolved: the pen birth's ruling behavior is recorded and mint-map row 66 stands as the reminder; the pen later migrated to an intention carrier - user ruling + built 2026-12-18, row 59 re-pointed): the `chain` family's put spins out into `historical_chains` - one row per claiming `history` row (PK = that row's `history_ordinal`, FK onto the sidecar's `history`), the WIDE SNAPSHOT shape: the complete post-put name, covering the `chain / put` row sites (the fresh birth, the rename's post-image - the old name stays derivable by walking the prior snapshots, the visit-1 new-value-only ruling) (the orphan-rescue pen birth moved OUT - user ruling 2026-12-18: the pen is an intention now, minted under ruling detach but op `intention / put`, riding `historical_intentions`, seeded no_autolink=1; uniform treatment intact - the token IS the family); `name` is NOT NULL (a chain always has a name: birth requires it, rename always sets it, no clear path); `chain / delete` mints ZERO family rows (the visit-2 #5 precedent) and its stamped forensic row carries op + uuid only (the name no longer rides the row; replay re-fires the delete by uuid, the name derivable from the last snapshot); the `chain_split` drivers carry `[PHASE 2][COMPLETE]` (CONFIRMED by the user 2026-12-06 after the on-disk verification of the attach-is-intrinsic build -- the driver's placeholder field + the new chain's uuid still do not ride the row's value slots; the Phase 2 revisit of the driver's table shape RESOLVED 2026-12-07: no specialized table -- the `chain / split` driver row IS the new chain's birth (the new uuid rides its value slot) and its NAME rides `historical_chains` on the driver's history_ordinal (a standard header)); the `chain_merge` driver rows carry `[PHASE 2][COMPLETE]` (CONFIRMED by the user 2026-12-07 -- the visit's intent pass settled the row set + the outgoing re-source ruling; the placeholder field + the fold->survivor value still do not ride the row meanwhile). **Phase 2 visit 5** (ruled 2026-12-07; BUILT 2026-12-07, the blade family): the `blade` family's insert / edit / move / delete spin out into `historical_blades` -- the live `blades` VALUE ADDRESS mirror ("just like in the live db") + the `reordered` flag; EVERY claiming blade op's history row gets exactly one family row (PK 1:1): insert (the new text + reordered=1 iff mid-chain), edit (the post-text, reordered=0 -- both minting paths), move (the destination chain + the text + per-side shift), delete (the DYING text -- the row is minted for the reorder flag; the lossless copy stands in the blade's own insert/edit rows). The twin (`historical_blade_order`) is SHIFT-GATED as of this visit: it fires ONLY for genuine rebuilds (an existing blade's slot position changed) -- tail appends / tail deletes / tail landings / tail-to-tail moves write ZERO order rows (Option B's "a write that changes no order writes nothing" honored as written; the complete-post-list-per-verb reading had fanned quadratically -- a 37-blade append-only chain occupied 703 rows). Main-db tail legs go targeted (plain INSERT at pos=count for appends/landings, targeted DELETE for tail departures); the full rebuild stays for shifting ops. `chain_split` / `chain_merge` bypass the blade table entirely (replay-side: split = full automatic rewrite, merge = full automatic append -- deterministic from the verb); split keeps its as-is twin firing (its twin is the ONLY record of which blades traveled), but chain_merge is TWIN-EXEMPT (user ruling 2026-12-07: the append is intrinsic -- the replay unit is the verb itself, so the survivor's post-merge slot list carries nothing replay needs; supersedes the as-is did_ids-conditional survivor snapshot). Replay branches on `reordered`: 0 = naive execution safe, 1 = wipe the mid-rebuild targets and copy from that HID's twin rows (PENDING 7, recording side only here). **Phase 2 visit 6** (ruled 2026-12-09; BUILT 2026-12-09): the `reblade` family's add / remove spin out into `historical_reblades` - the FLOOR shape for ALL reblades (the basic family first; rulings have extra rules attached but are fundamentally reblades -- their own shape is the ruling visit's business, ruled-at edges ignored this pass). One row per claiming history row (PK 1:1): the kind (the field, moved off the row) + dst_uuid (the non-subject endpoint -- the subject = src rides the anchor; serves BOTH verbs: add = the born endpoint, remove = the dead endpoint, replay re-fires the delete by the (src, dst, kind) triple -- the edge has no single-uuid identity, so the family row is load-bearing) + the reclaimed note (the only reblade datum without a slot; add carries it as given, remove's note is NULL -- ruled 2026-12-09: replay doesn't care, and caching the live note onto an otherwise straightforward delete would make it care). An identical re-add claims nothing; CREATE-OR-UPDATE (ruled 2026-12-09): a re-add with a DIFFERENT note updates the live row -- the modified row claims ONE O1-style row (field=kind, old==new) + the family row carries the POST-IMAGE (the new note is in-hand on the write -- unlike remove, nothing is cached from the live); the note is presence-masked (omit = unchanged, explicit null clears -- open_item's shape). The cascades (delete/dissolve outgoing sweeps, merge retarget pairs) ride the verb. No history_refs mirror. **Phase 2 visit 7** (ruled 2026-12-18; BUILT 2026-12-18, the ruling family — the last stop of the walk): the ruling put's CONTENT rows spin out into `historical_rulings` — the WIDE SNAPSHOT (the open_item precedent) of the ruling's content surface (ruling_name / state / ruling_body, the COMPLETE post-put image); fed by the `ruling / put` rows ONLY (field 'name' — the fresh mint + the O1 row-changing update + the host-side (chain_put / blade_insert / open_item put) ride-along fresh/O1 rows); id / created / updated excluded (the anchor row carries uuid + timestamp). **F5 UNIFIED** (the recon's open question 9, RESOLVED at this visit): the ruled-at parentage payloads ride `historical_reblades` — the SAME floor-shape table, kind='ruled-at' as the discriminator, dst_uuid = the PARENT endpoint, note NULL — with ONE exception: a `ruling / move` row's note carries the OLD parent's uuid (user ruling 2026-12-18: history is verb-aware, so the old edge's death is verb-inherent / unclaimed / re-derived on re-fire, and the note preserves the transfer's only datum unrecoverable from the live table after the fact). **Subject model** (user ruling 2026-12-18): the history row's subject (subject_uuid column + history_refs mirror) is ALWAYS THE RULING for every ruling-verb row — content and edge alike; the edge's own live subject is the parent (src; direction parent→ruling), so dst_uuid on ruled-at family rows reads as "the endpoint that is not the HID subject" — deliberate, not an inversion. Per-verb row sets: put fresh = 1 content row; O1 update = 1 row (the post-image travels in the family snapshot; the identity is derivable from the stamped row); move = ONE row (family: dst = the new parent + note = the old parent); detach = one row per popped parent (family: dst = the popped parent, note NULL); split clone = a `ruling / put` edge row (family dst = the new chain); split move = a `ruling / move` row (family dst = the new parent, note = the old parent); stay = zero; orphan rescue = the pen birth (intention family — already COMPLETE from the carrier build) + the rescue row (a `ruling / put` edge, family dst = the pen) + the detach rows; merge relink = disk-only, zero rows; delete = ZERO family rows (the visit-2 precedent — the stamped forensic row carries op + uuid only; replay re-fires by uuid). The `ruling_order` twin is LOCKED, unchanged (pointer-style; no history rows; no mirror). Stamp state: `chain / put` + `chain / delete` + `chain / split` + `chain / merge` rows carry `[PHASE 2][COMPLETE]` (confirmed 2026-12-06 / 2026-12-07; the cascade functionally verified 15/15); the four blade tokens carry `[PHASE 2][COMPLETE]` (BUILT 2026-12-07, CONFIRMED by the user 2026-12-09). the two reblade tokens carry `[PHASE 2][COMPLETE]` (BUILT 2026-12-09, CONFIRMED by the user 2026-12-10). The four ruling tokens (`ruling / put`, `ruling / move`, `ruling / detach`, `ruling / delete`) carry `[PHASE 2][COMPLETE]` (BUILT 2026-12-18, CONFIRMED by the user 2026-12-18 after the on-disk review of the emitted stable pair — THE FAMILY WALK IS COMPLETE: all seven families visited, every op token COMPLETE). **The field sweep (2026-12-18)** — the user authorized a full sweep of every request field of every write verb: is it RECORDED (a history row / family table / order twin / genesis) or DERIVED from the verb's mechanics on replay; governing framing (user, verbatim): "we're recording what's needed for replay, not what's needed to reconstruct the database in a vacuum." The sweep (report: `scratch/HISTORY_FIELD_SWEEP.md`, gitignored) found exactly ONE fourth-bucket gap: `chain_merge.into` — the driver row's pre-stamp value slot carried it, the 2026-12-07 COMPLETE flip stamped it away, the merge mints no family rows and is blade-twin-exempt, and the ruling-order twin fires only conditionally, so a merge whose fold carried no position-changing rulings left the survivor unidentifiable on replay. User ruling 2026-12-18 (option A): a one-payload family row per merge — `historical_chain_merges (into_uuid)`; the controlled-fanning alternative (extra historical_blade_order rows for the appended positions) was REJECTED ("a bunch of extra rows/columns when there's only one actual target"). The row SET is unchanged; split stays twin-DEPENDENT (its new-chain uuid rides the as-is twin firing — unconditional because blades[] is required; noted, not changed). Mechanism, mint map, retention, response shape: SPEC §3.17.

## Verb surface (22 tools)

**Armory**

The armory verb `vambrace` (multi-vambrace routing, above) hosts **10 actions**:

| action | key? | what it does |
| --- | --- | --- |
| `equip` | — | mint + optional `saga` |
| `acquire` | — | import a mythos snapshot as a NEW vambrace |
| `saga` | live or waylaid | the human-addressable name |
| `inventory` | — | reports all existing vambraces, including waylaid |
| `furnish` | live | one-shot: a live root's stack, or root `mythos` = whole-vambrace snapshot; read-only |
| `waylay` | live | stages an active vambrace for dismantling; **requires** an inline `mythos` snapshot before the move happens |
| `recover` | waylaid | moves a waylaid vambrace back into active use; resets the `dismantle` countdown |
| `dismantle` | waylaid | requests 1-2 warn, request 3 destroys |
| `register_autoexport` | live | register a live stack root for autoexport; kept current by every signature-changing write |
| `deregister_autoexport` | live | remove a registered autoexport; the exported file is left on disk |

- Armory-level invariants: the file location IS the lifecycle state (live at the armory top /
  waylaid / gone). Actions mint no `history` rows (the armory ledger, `armory.json`, + the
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
- `chain_merge` — fold one chain into another; blades appended in order, intentions unioned

**Blade writes**
- `blade_insert` — into a chain at an index (or end); returns the new blade UUID; runs auto-linking on the text
- `blade_edit` — replace text by UUID; reconciles that blade's `name-ref` reblades
- `blade_move` — within or across chains; gapless `blade_order` re-established in the same transaction
- `blade_delete`
- `batch` — a list of any of the above, one transaction, all-or-nothing; each op item carries its arguments under a per-verb DECLARED key (`args_<verb>` -- the MCP client's tool-call serialization drops object-valued fields inside array items unless the schema declares them; TWO-PLACE DISCIPLINE with the standalone schemas, user ruling 2026-12-10)

**Reblade writes**
- `reblade_put` — explicit src/dst UUID + `kind` + optional note
- `reblade_delete`

**Intentions**
- `intention` — the write surface for the intention space: `action: "put" | "rename" | "detach" | "attach" | "move" | "delete"` (any other action fails `unsupported_action`; only `put` mints — except `move`, whose fresh `to_intention` NAME is minted via an `intention / put` ride-along). `put` = presence-masked upsert by name (id precedence; hard nameless guard — a nameless put with an unresolvable id is `not_found` and can never mint; a name-addressed put is idempotent and carries the `created` marker on that path; `no_autolink` 0|1 default 0 on mint; a no-op mints its `write_id`, no `history` row). `rename` = by id/name + required `new_name`; case-insensitive collision with another intention is `duplicate_name` (self excluded); the membership rows and the `no_autolink` flag travel (keyed by intention id). `detach` = required `chain` (id or name); deletes the membership row if present; idempotent (`detached: true|false`; a no-op still mints its `write_id` — no `history` row, no refs); unknown intention or unresolvable chain is `not_found`. `attach` = required `chain` (id or name); adds the membership row if absent; idempotent (`attached: true|false` — the detach mirror; user ruling 2026-12-06: any recorded op needs a visible tool surface); unknown intention or unresolvable chain is `not_found`. `move` = the membership-side mirror of `blade_move` (ruled 2026-12-06): `chain` (REQUIRED) is the mover — a single chain id-or-name OR an array of them (batch); `to_intention` is the destination by id or name; the SOURCE intention is addressed by `id`/`name` (the membership being popped). One `intention / move` history row per moved chain UNDER THE SOURCE intention (subject = the source; the two non-subject endpoints ride `historical_intention_moves`); to == from is a TRUE no-op (`moved: 0`, nothing bumped); a chain NOT under the source deflects `not_found` ATOMICALLY (one bad chain fails the whole batched call, no partial success); a chain ALREADY under the destination is a non-blocking dedupe (the move row still mints); a `to_intention` NAME that does not resolve is MINTED (an `intention / put` ride-along, emitted BEFORE the move rows), an unresolvable ID is `not_found`. `delete` = while member chains exist OR ruling parents exist, rejects `not_empty` (count + a few names) and deletes nothing (the ruling-parents gate checks second — user ruling 2026-12-18: intentions are valid ruling carriers; the cascade trigger set stays EXACTLY the three delete verbs). A `no_autolink=1` intention is excluded from the autolink alias registry entirely (exact-mint and candidate both silenced); a minted or renamed no_autolink=0 intention enters/aliases automatically (SPEC §3.21)

**Open items**
- `open_item` — the single `action`-driven verb for the open_item space. `action: "put"`:
  presence-masked create-or-update; `id` takes precedence over `name` (id + different name =
  rename; id-addressed puts never mint — a nameless put with an unresolvable id is `not_found`);
  name-addressed responses always carry the `created` marker; `state` is a field, defaulting to
  `open` on mint only. `action: "delete"`: by id or name; incoming reblades preserved and
  reported. Reads stay on the generic `get` / `list` / `search` verbs.

**Rulings**
- `ruling` — the 22nd tool, the write surface for the ruling space: `action: "put" | "move" | "detach" | "delete"` (any other action fails `unsupported_action`). A ruling sits under one or more **parents** (chains / blades / open items / intentions, addressed by UUID — blades have no name, so resolution is single; a ruling is never a valid parent; intentions became valid ruling carriers — user ruling 2026-12-18) via `ruled-at` edges (parent → ruling), ordered per parent in `ruling_order` — the **fourth ordering axis** (the `blade_order` machinery verbatim; the sidecar `historical_ruling_order` twin, SPEC §3.17). No state-machine logic: `state` is a plain value against the `ruling_states` register (default `active` on mint). `put` = presence-masked upsert by name; `parents` (UUID array, deduped) is REQUIRED on a fresh mint (a free-floating ruling cannot exist), optional on an update (a found ruling already has a parent: supplied = upserts fresh edges, absent = no parentage change); mint = one primary row, a row-changing update (a content column OR a gained parent) = one O1 row, a no-op = zero; the parent edges are disk-only `ruled-at` reblades. `move` = the 1:1 parentage transfer (EXACTLY one live parent; one row; a move onto the current parent is a true no-op; the cascade is never invoked — a transfer is not a death). `detach` = pop the listed parents WITHOUT destroying the ruling (one row per detached parent, param order); a detach that would leave zero live parents is ORPHAN-RESCUED in the same transaction into the server-constant intention `Orphaned Qatena Rulings` (the pen migrated to an intention carrier — user ruling 2026-12-18; its birth row rides `intention / put`, seeded no_autolink=1, only on the first-ever orphanage; a user intention bearing the name is adopted via the lookup; an empty pen stays deletable and self-heals on the next orphanage; the rescue row only on an actual parent-gain; the pen is the last word — a detach listing the pen AND the last other parent excludes the pen from the effective detach set); popping the pen as the SOLE live parent is refused `not_empty` and deflected — with exactly one parent, `delete` `force1` is the verb that finishes the job (the drain). `delete` = default REJECTS `not_empty` returning ALL live parent UUIDs; `force1` succeeds iff EXACTLY one live parent — exactly one forensic row, the **sole death gate**. **The reblade closure:** `reblade_put` / `reblade_delete` with kind `ruled-at` are rejected `protected_kind` and deflected (ruling parentage lives in this family + the structural verbs, never the public reblade surface); the kind stays in the read enums. **The cascade:** a ruling left with zero live parents dies inherent / unclaimed / re-derived — triggered by EXACTLY the three delete verbs (`chain_delete` incl. its blades, `blade_delete`, `open_item` delete), each response reporting the killed rulings (`killed_rulings`, uuid + name). **Mixed-parentage immunity** (user ruling 2026-12-18): chain ops (split dispositions, merge relink, delete cascade) act on a ruling via its CHAIN parent edge only — an intention parent is never cloned / moved / relinked / killed by a chain op (a mixed ruling survives its chain's delete via the intention parent); and intention delete GATES on ruling parents, so a gated intention never dies by delete. **Deflection:** a write-dispatch verb like every other — its guard refusals (`protected_kind`, `not_empty`, `validation_failed`) park in the deflected cache like every guard refusal (SPEC §3.20). The host-side `rulings` array on `chain_put` / `blade_insert` / `open_item` put: entries by name, each fresh entry a `ruling / put` ride-along following the host's primary row; an existing entry's `state` / `body` change claims its one O1 row (SPEC §3.22).

**Deflected (Failed) writes**
- `deflected_write` — the eraser for the failed content-write cache: `action: "clear"` by
  `id` (one row) or `group_id` (a whole failed batch), exactly one required. Every failed
  content-write call (verb + canonical args) is parked per-vambrace in the `deflected_writes`
  table — read through `list` (space `deflected_write`), auto-cleared in-transaction by an
  identical successful write. Memory, not an execution queue: `replay` is rejected (SPEC §3.20).
  The row's storage column is `deflected_write_ordinal` (the dense digit-based id, Stage 2 naming
  pass, user ruling 2026-12-18); records render under the API's `id` key — the API pass is deferred.

**Reads**
- `get` — any UUID; chains return composite (header + ordered blades + intention names), others bare
- `search` — multi-probe union across all entity spaces with context windows
- `list` — an entity space with filters (chains by intention, items by state, rulings by state, …)
- `reblades_of` — incoming/outgoing edges for a UUID, filterable by `kind`
- `follow` — multi-hop traversal with a `kind` filter
- `history` — field-level old→new history for any UUID: the sidecar's `history` event rows (each self-describing —
  `field` / `old` / `new` / `op` + `write_id` / `write_index` / `history_id` on the row) plus the full write trace
  (every request touching the uuid via `history_refs`, deepened with that request's rows)
  (SPEC §3.17)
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

- **`write_id`** — a UUIDv7 minted once per MCP-level request (a `batch` = one request); every event of the request shares it, with a 1-based `write_ordinal` ordinal. (`history_ordinal`, the dense per-event integer, is the global emission order — the `history` PK, mirrored 1:1 in `history_refs`.) Every sidecar table anchoring on a history row — the two order twins, the ten family tables, and `genesis` — carries that anchor as its `history_ordinal` column (user directive 2026-12-18, Stage 1b naming pass: columns that directly correspond share the exact name); the tool surface's response KEYS (`history_id` / `write_index` / `uuid`) are unchanged (SPEC §3.17, "Response keys vs storage columns").
- **Timestamps** — stored as Unix epoch **nanoseconds** (`INTEGER`); the tool surface renders and accepts ISO-8601 UTC. Precision outranks human readability of the raw value.
- **UUID storage** — canonical `TEXT(36)` for v1; the `BLOB(16)` conversion is DEFERRED until the features get properly fixed up (ruled 2026-12-02 — text verifies cleanly in a regular db viewer); storage-only, tool surface unchanged.
- **Name uniqueness** — `UNIQUE` per table (per space) on all alias fields; **cross-space collisions allowed** — a name may carry real meaning at multiple strata. Consequence: auto-linking exact matches mint `name-ref` to every entity bearing the name (≤ 1 per space), each enumerated in the response.
- **Implementation** — Python 3, stdlib `sqlite3`, single stdio MCP server process (the sole write surface).

## Open items

- `history` mechanism — settled, built: the history layer is SPEC §3.17 (per-vambrace sidecar `<key>.history.db`: the `history` event timeline — one row per row-modifying event, three-id model — + the `genesis` birth frames + the `historical_blade_order` / `historical_ruling_order` snapshot logs + the `historical_vambrace_ops` family table (Phase 2 visit 1: the spun-out vambrace ops, stamped value slots) + the `historical_open_items` family table (Phase 2 visit 2: the open_item put's wide snapshot, the write_id double anchor); the main db keeps the 1:1 `history_refs` event mirror); the one-verb mint law (primary + ride-alongs only) is the row shape; the companion read-surface keys (`count` / `emit_path` / `emit_format`) on the six Reads-group verbs are the section after it.
- UUID storage → `BLOB(16)` — DEFERRED (ruled 2026-12-02): stays TEXT until the features get properly fixed up; not a scheduled finalizing step.
- Seeding agent-specific intentions — RESOLVED, amended (2026-11-30): the `seed` parameter is REMOVED — stratum seeding is server DEFAULT behavior (a constant set minted at `equip`, each with `no_autolink=1`; SPEC 5 item 2). The constant-set minting is the open follow-up; `equip` currently mints no stratum rows.
- Autoexport root clarification (docs): state explicitly that `register_autoexport` / `furnish` may be rooted at any part of the stack — a live intention, a chain within it, or a single blade — with the exported stack extending downward from the root (currently only implicit: SPEC 3.18 names the validation rule, the DESIGN autoexport intro just says "rooted at a live UUID").
- Autoexport use case example (docs): add a use case example to the Autoexport section — core worldbuilding information kept up to date via a register, immediately available for agent orientation.
- Make setup pip-able: package Qatena so it installs via pip (no `setup.py`/`pyproject.toml` yet — it currently runs as `python -m qatena` from the repo checkout).
- Make Qatena available to goose with a sensible default `QATENA_ARMORY` (same pass as make setup pip-able): a goose extension setup where Qatena works out of the box — with no env set, `qatena/__main__.py` falls back to CWD-relative `./.qatena`, so the default must be stable/absolute. (PYTHONPATH probably stops mattering once pip-able.)
- Sensible filters: the notes-as-blades pattern (agent notes under a designated intention) has no time-window query today — chain-list filters are `intention`/`name_prefix` only. Settle which list/search filters make on-demand in-scope summoning practical (e.g. `since`/`until` over `created`).