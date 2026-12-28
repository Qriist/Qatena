# Qatena Operations — where every write lands

A reference walk of every operation the server performs, in two passes per operation:

1. **Live writes** — what lands in the database the caller can see: which file, which
   table, which columns, and on which paths (fresh mint vs update vs no-op vs refusal).
2. **History writes** — what the history layer records for the same operation: the
   identity row(s), their mirrors, and the payload rows in the sidecar's family tables.

Every entry cites real table and column names, so each one can be checked against the
schema (SPEC §2, §3.17) and against the behavior contract (SPEC §3.1–§3.22, DESIGN).

## The two files

Every vambrace is two SQLite files (in the armory dir by default; the `move` action
relocates the pair — the registry row's `path` is the record of location):

- **the main db** (`<key>.db`) — the live data: entities, links, ordering, registers,
  the autoexport register, the deflected-write cache, and `history_refs` (the timeline's
  join index).
- **the history sidecar** (`<key>.history.db`) — the timeline: the `history` event rows,
  the `genesis` birth frames, the `historical_*` family tables and order twins, the
  sidecar's own copies of the lookup registers, and the `historical_uuids` registry.

Both files are written in ONE transaction per request: a request's entity rows, its
`history` rows, and its `history_refs` mirrors land together or roll back together.

## Conventions every entry relies on

- **Uuid registration.** Every uuid (entity, request, vambrace key) is registered in a
  `uuids` registry (main db) or `historical_uuids` (sidecar) and stored as an ordinal
  (`<thing>_uuid_ordinal`). Entity rows and family rows reference ordinals; every reader
  renders the uuid string back.
- **The history row is identity-only.** A `history` row carries no payload: just the
  event's identity — `history_ordinal`, `write_uuid_ordinal`, `write_rank_ordinal`,
  `op_id`, `subject_uuid_ordinal`, `timestamp`. The payload lives in the family tables.
- **The one-verb law.** One user-requestable verb mints one history row per action it
  performs: the PRIMARY (the verb's own row) plus any RIDE-ALONGS (parameters that
  describe a discrete, separate action — a supplied `saga`, a supplied `intentions`
  entry, a host-side `rulings` entry). Everything inherent to the verb mints no row;
  replay re-fires the recorded verb and re-derives those consequences. See SPEC §3.17.
- **The mirror.** Every `history` row has a 1:1 `history_refs` row in the main db, same
  transaction, never out of sync.
- **Family tables.** Each op family's payload rides its own sidecar table
  (`historical_chains`, `historical_blades`, `historical_intentions`,
  `historical_open_items`, `historical_rulings`, `historical_reblades`,
  `historical_vambrace_ops`, ...), keyed 1:1 on the claiming history row. Text and
  names ride the shared `historical_freeform` register as ordinals.
- **Verb-assigned registers.** Most registers are SEEDED at equip (kinds, states,
  ops); the `epithets` register is not (user ruling 2026-12-28) — it starts EMPTY
  and grows at write time: a new distinct epithet text mints a new ordinal in the
  same write transaction. The sidecar twin `historical_epithets` follows the same
  growth (registered at recording time, same spanning tx). An `acquire` import grows the
  LIVE register from the snapshot's blades too (live-only — see `acquire` below).
- **Order twins — both DROPPED.** The BLADE-order twin
  (`historical_blade_order`) is RETIRED AND DROPPED (user ruling 2026-12-26):
  the blade ops' recordings are argument tables — `chain_split`'s travel rides
  `historical_split_travel` (ONE row per moved blade, travel_rank 1-based; M4,
  2026-12-25); a mid-chain `blade_insert`'s position rides
  `historical_blade_inserts` (ONE row, `insert_at_index` verbatim); `blade_delete`
  records NOTHING beyond its claimed row; a `blade_move`'s landing rides
  `historical_blade_moves` (ONE row per real move: dst chain + the resolved
  landing index). The shift gate survives as LIVE-side behavior. The RULING-order
  twin (`historical_ruling_order`) is ALSO RETIRED AND DROPPED (pass 5, user
  ruling 2026-12-26): the multi-pass ruling build retired its faces — put
  placement rides `historical_ruling_admin`; the move / detach / delete reorder
  faces re-derive on replay by re-firing the verb. The LIVE `ruling_order`
  axis is unaffected.
- **Zero cases are cases.** A no-op (nothing on disk changed) mints no history row; the
  request's `write_id` is still minted but unrecorded. A refusal writes nothing at all
  and parks the failed call in the `deflected_writes` cache (main db) — memory for the
  next session, never an execution queue.
- **Views.** Every normalized table has a `v<Table>` view that renders ordinals back as
  their register text / uuid strings — the surface to read when verifying any entry
  here in a db viewer.

## Reads

`get`, `search`, `list`, `reblades_of`, `follow`, and `history` are side-effect-free:
they mint no rows anywhere. `inventory` and `furnish` likewise (furnish writes an export
FILE, never a database row).

---

## `vambrace` — the armory verb

Twelve actions. The armory actions act on FILES and the registry (`<armory>/armory.db`), not on
vambrace contents — most mint no history rows at all.

### `equip` — create a vambrace

Mints a UUIDv7 key, creates the two db files, bootstraps both schemas (the live
registers seeded: `reblade_kinds`, `open_item_states`, `ruling_states` in the main db;
`historical_reblade_kinds`, `historical_open_item_states`, `historical_ruling_states`,
`historical_ops`, `historical_freeform`, `historical_uuids` in the sidecar), and
optionally names the vambrace.

**Live writes — the new files themselves**

| where | what lands | when |
|---|---|---|
| `<key>.db` | the file, bootstrapped: empty entity tables, seeded registers, empty `autoexport_registers` / `deflected_writes` | always |
| `<key>.history.db` | the sidecar, bootstrapped with its seeded registers | always |
| `<key>.db` `meta` | the `saga` row (key `saga`, the given name) | when a saga is supplied |
| `armory.db` | the registry row (inserted AFTER the birth tx; a failed registry insert deletes the fresh files — a failed saga MIRROR never fails the equip, the db is truth) | always |

**History writes**

| where | what lands |
|---|---|
| `history` | the BIRTH row — write 1 of the lineage: subject = the vambrace's own key, op `vambrace / equip` |
| `genesis` (sidecar) | the birth frame: kind `equip`, pointing at the birth event |
| `historical_vambrace_ops` | the family row for the birth: `source_uuid` = the vambrace's own key (the timeline is self-identifying) |
| `history` + `historical_vambrace_ops` | a saga ride-along: a second history row, op `vambrace / saga`, subject = the vambrace's key, with the saga value in the family row — when a saga is supplied |
| `history_refs` (main db) | the 1:1 mirrors of the rows above |

### `acquire` — import a snapshot as a new vambrace

Imports a mythos file (any of the four formats) as a NEW vambrace: a fresh UUIDv7 is
minted, the new db is bootstrapped, and all six entity spaces land verbatim — entity
uuids preserved, the reblade graph intact, the value registers extended by any imported
values. The source's own timeline is NOT imported: the mythos carries no history layer.

**Live writes**

| where | what lands | when |
|---|---|---|
| `<newkey>.db` | the new file, bootstrapped; then the imported entities: `chains`, `blades`, `blade_order`, `intentions`, `chain_intention_map`, `open_items`, `rulings`, `reblades` — every imported uuid registered in `uuids`. Ruling parentage arrives as its `ruled-at` reblade rows (the snapshot carries no `ruling_order` — the ordering axis rebuilds as the ruling verbs touch the imported rulings). An imported blade carrying an epithet lands `blade_epithet_ordinal` (user ruling 2026-12-28 — the export/import round trip is lossless); absent / empty == NULL | always |
| registers | `reblade_kinds` / `open_item_states` / `ruling_states` upserted from the imported rows (an import extends a register; it never fails on an unknown value). The `epithets` register GROWS on demand from the imported blades' epithets — a verb-assigned register, never seeded, live db only (`verbs._epithet_ordinal`) | per imported value |
| `meta` | the effective saga (supplied > file-carried > none) | when any |
| `armory.db` | the registry row (the DEFAULT path — acquire's `path` argument is the source file; inserted after the import tx) | always |

**History writes**

| where | what lands |
|---|---|
| `history` | the BIRTH row only — write 1 of the new lineage: subject = the new key, op `vambrace / acquire`. No per-entity import rows, and no saga row even when a saga is set: the import itself changed nothing in the acquired vambrace, so nothing beyond the birth is recorded. The epithet restoration is LIVE-ONLY in the same spirit — the `epithets` growth + the blade column ride the spanning tx, and NO `historical_*` row, buffer, or ride-along is minted |
| `genesis` | the birth frame: kind `acquire`, detail = the mythos source path |
| `historical_vambrace_ops` | the family row: `source_uuid` = the SOURCE vambrace's key (carried in the mythos payload — provenance) |
| `history_refs` | the mirrors |

### `saga` — name the vambrace

Omitted `label` = a READ (returns the current value; nothing is written). A set or
change writes; a saga can never be cleared (`null` / `""` are rejected).

**Live writes**

| where | what lands | when |
|---|---|---|
| `meta` | the `saga` row set / changed (case-insensitive conflict-checked against the other known sags first) | when the label is supplied and differs |
| `armory.db` | the registry mirror (the db is truth; a failed mirror warns, never fails) | on a set/change |

**History writes**

| where | what lands |
|---|---|
| `history` | ONE row: subject = the vambrace's own key, op `vambrace / saga` — on a set or a change. A label equal to the current value is a zero-event write (the `write_id` is minted but unrecorded) |
| `historical_vambrace_ops` | the family row carrying the saga value |
| `history_refs` | the mirror |

### `inventory` — list the armory

A read: registry-driven — reports live + waylaid vambraces from `<armory>/armory.db` (no
directory scan; strays are invisible). Mints nothing. (A missing/corrupt registry triggers a
fail-closed best-effort rebuild — the armory TOP LEVEL only: `<uuidv7>.db` files, each db's meta
saga, default paths; the waylay flags and dismantle counts strand on rebuild, accepted exposure —
and the response flags `registry_rebuilt`.)

### `status` — server-status window

A read: returns `{version, armory_dir}` — the running server's version and the resolved armory
dir. Mints nothing, touches no files.

### `furnish` — one-shot export

Renders a stack (or the whole vambrace, root `mythos`) to a file, opening the vambrace
read-only. No register row, no history row, no stored signature: nothing lands in
either db. The export FILE is the only output.

### `register_autoexport` — put a render on watch

Inserts (or replaces) a row in `autoexport_registers` (main db): the root, the emit
path, the format, the reblade fidelity, and the stored signature columns. Performs the
synchronous first export (the file lands immediately).

**History writes:** NONE — an EMPTY write. The `write_id` is minted but unrecorded (no
history row, no refs): the register row itself is the record of the registration.

### `deregister_autoexport` — stop the watch

Deletes the register row. The exported file is left on disk — the server never deletes
user files. EMPTY write, like registration: no history row.

### `waylay` / `recover` / `dismantle` — the lifecycle

These are FLAG-ONLY in the registry (`<armory>/armory.db`) — the file never moves.

| action | what happens | db rows |
|---|---|---|
| `waylay` | writes the required inline `mythos` snapshot to `emit_path` (verified non-empty), THEN flags the registry row waylaid (the dismantle count resets to 0 — a fresh suspension); NO file movement | none — the db is never written |
| `recover` | clears the registry row's waylaid flag; the dismantle count resets (NO file movement) | none |
| `dismantle` | requests 1–2 only WARN (nothing is destroyed; the count bumps); request 3 deletes the registry row ALWAYS, and the vambrace files (the main db + sidecar, each with its `-wal`/`-shm`) only when the row's path is inside the armory folder — a relocated vambrace keeps its files as intentional orphans. Registered export files on disk are orphaned, never deleted | none — the files die |

No history rows from any of the three: a vambrace's timeline ends with its file.

### `move` — relocate a vambrace

Key-bearing, acts on BOTH populations (live and waylaid — the lifecycle is flag-only, so
relocating disturbs no state). Moves the file pair (the main db + the sidecar; WAL files are
never hand-moved) to a new location and updates the registry row's `path`. `path` = the
sentinel `armory` (move back to the default) or an absolute destination (parent must exist,
destination must be free). The db is closed first (open-and-close forces the WAL checkpoint);
the move is REJECTED with `db_error` if any `-wal`/`-shm` survive the close (the db is open
elsewhere). If the registry row update fails after the files moved, the files are moved back
best-effort; a failed move-back surfaces as a `registry_warning` naming the STRANDED state.
Moving to the current path is a true no-op. No db rows, no history rows — the registry + the
file location are armory-level state, outside the history layer.

---

## Chain tools

### `chain_put` — create or update a chain

Upsert by chain id or name. A fresh call mints the chain; an existing call changes the
name and/or adds intention memberships (the `intentions` parameter merges membership
add-only — unlisted memberships are preserved). An optional `rulings` array rides the
write (see `ruling` §put for the ride-along's own shape).

**Live writes — main db**

| table | what lands | when |
|---|---|---|
| `uuids` | the new chain's uuid (and each fresh intention's) registered | on a fresh chain / fresh intention entry |
| `chains` | a new row: the chain's uuid ordinal, `chain_name`, `created` = `updated` = now | on a fresh chain |
| `chains` | `chain_name` changed, `updated` bumped | on a rename |
| `intentions` | a new row per supplied intention that doesn't exist yet: its uuid ordinal, `intention_name`, `no_autolink` | per fresh supplied entry |
| `chain_intention_map` | membership rows linking the chain to its supplied intentions | per membership not already mapped |
| `reblades` | SYNC name-refs (user ruling 2026-12-25): on a FRESH chain, the mint scans existing blade text for the chain's name and mints `name-ref` rows (blade → chain) per exact word-boundary match — disk-only, NO history rows; a fresh UNFLAGGED intention ride-along syncs the same way (a flagged one skips) | per matching pre-existing blade |

**History writes**

| where | what lands |
|---|---|
| `history` | the ride-alongs FIRST: one `intention / put` row per fresh supplied intention (subject = the intention). Then the PRIMARY: one `chain / put` row (subject = the chain) — on a fresh chain and on a rename. An update that changes nothing mints no primary row |
| `history` (ride-alongs, cont.) | one `intention / attach` row per NEWLY inserted membership (subject = the intention) — an already-mapped membership mints nothing |
| `historical_intentions` | the family row per `intention / put`: the name and `no_autolink` (the name via `historical_freeform`) |
| `historical_chains` | the family row for the primary: the chain's name (post-put image — a rename's old name stays derivable by walking prior rows) |
| `historical_chain_intention_map` | the family row per `intention / attach`: the chain |
| `history_refs` | the mirrors of every row above |

**Not recorded:** the membership map rows themselves — inherent to the put; replay
re-fires it.

**Zero cases:** a put that changes nothing (existing chain, same name, every supplied
intention already mapped, no name change) mints no history row — a zero-event write.

### `chain_delete` — delete a chain

Deletes the chain and everything hanging off it; incoming links are kept and reported.

**Live writes**

| table | what lands | when |
|---|---|---|
| `chains` | the chain's row DELETED | always |
| `blades`, `blade_order`, `chain_intention_map` | the chain's rows cascade-deleted (foreign keys) | always |
| `reblades` | the chain's OUTGOING reblades cascade-deleted; INCOMING reblades are preserved and reported in the response | always |
| `rulings` + `ruling_order` + `ruled-at` edges | any ruling left with zero live parents dies with it (its slot rows and edges go too); the response reports the killed rulings (`killed_rulings`, uuid + name) | per affected ruling |

**History writes**

| where | what lands |
|---|---|
| `history` | exactly ONE forensic row: subject = the deleted chain, op `chain / delete` |
| family tables | ZERO rows — replay re-fires the delete from the uuid; the cascades are inherent and re-derive |
| `history_refs` | the mirror |

**Not recorded:** every cascade (blades, order, map, outgoing reblades, ruling deaths) —
inherent to the verb, re-derived on replay.

### `chain_split` — carve blades into a new chain

Moves a named set of blades out of the source chain into a freshly named chain. The new
chain starts tied to every intention the source is tied to, plus any supplied additions.
Rulings on the moved blades are dispositioned: cloned (default), moved, or left.

**Live writes**

| table | what lands | when |
|---|---|---|
| `uuids` + `chains` | the NEW chain's row (fresh uuid, the given name) | always |
| `blades` | each moved blade's `chain_uuid_ordinal` retargeted to the new chain | per moved blade |
| `blade_order` | both chains' slot lists re-established gapless (the source closes its gaps; the new chain numbers the moved blades) | always |
| `chain_intention_map` | the new chain's memberships: inherited from the source plus supplied additions | always (the inherited ones are inherent) |
| `intentions` | rows for any supplied intention that doesn't exist yet | per fresh supplied entry |
| `reblades` | SYNC name-refs (user ruling 2026-12-25): the clone chain's mint scans existing blade text for the clone's name; fresh supplied intention mints sync likewise (unflagged only) — disk-only. The moved blades' name-refs to inherited strata already exist; the move itself mints no links | per matching pre-existing blade |
| `ruled-at` edges + `ruling_order` | the dispositioned rulings: a CLONE adds the new chain as a parent (edge + slot); a MOVE transfers the source edge to the new chain; a stay leaves the ruling under the source only | per dispositioned ruling |

**History writes**

| where | what lands |
|---|---|
| `history` | fresh-intention ride-alongs first (`intention / put`, subject = the intention), then the DRIVER: ONE row, subject = the SOURCE chain, op `chain / split` — the driver row IS the new chain's birth. Then the ruling disposition rows: one `ruling / put` per cloned ruling, one `ruling / move` per moved ruling |
| `historical_intentions` | the family row per fresh supplied intention |
| `historical_chains` | the family row on the driver: the NEW chain's name |
| `historical_split_travel` | ONE row per moved blade (travel_rank 1-based in the blades[] order), anchored on the driver — the M4 split recording (user ruling 2026-12-25), the only record of which blades traveled; the split fires NO `historical_blade_order` rows |
| `historical_ruling_admin` | a clone: an admin row for the new chain's gain (gained parent, extra NULL), anchored on the clone's own `ruling / put` row; a move: an admin row (the source as moved-from, the new chain as moved-to), anchored on the move's own row (user ruling 2026-12-26 -- the uniform-shape fix); the source reorder set is RETIRED |
| `history_refs` | the mirrors |

**Not recorded:** the map rows (inherited + supplied — inherent), the blade travels,
any name-ref changes. Replay re-fires the split.

### `chain_merge` — fold one chain into another

Dissolves the fold: its blades append to the survivor (in order), its intention
memberships union in, links aimed at it retarget, and its rulings relink.

**Live writes**

| table | what lands | when |
|---|---|---|
| `blades` + `blade_order` | the fold's blades appended to the survivor's list, in order | always |
| `blades` (+ `epithets`) | a folded blade whose epithet collides in the survivor is re-labelled `epithet::blade_id` (the dedupe retry; the mangled form registers in `epithets`); the response carries `epithet_deduped` — the LIST of mangled blade ids | per collision (user ruling 2026-12-28) |
| `chain_intention_map` | the fold's memberships unioned into the survivor (duplicates collapse); the fold's map rows die with the chain | always |
| `reblades` | reblades aimed at the fold's header retarget onto the survivor (both directions: incoming retargeted, outgoing re-sourced); a pair already present under the survivor keeps its place | per affected link |
| `ruled-at` edges + `ruling_order` | the fold's rulings relink onto the survivor (duplicate slots keep the survivor's position) | per affected ruling |
| `chains` | the fold's row DELETED (its blades / order / map cascade with it) | always |

**History writes**

| where | what lands |
|---|---|
| `history` | EXACTLY ONE row — the driver: subject = the DISSOLVED chain, op `chain / merge` |
| `historical_chain_merges` | the family row on the driver: the survivor's uuid (`into_uuid_ordinal`) — the one datum the row set can't otherwise yield |
| `history_refs` | the mirror |

**Not recorded:** the travels, the map union, the retarget pairs, the ruling relinks,
the epithet dedupe manglings — all inherent, re-derived on replay.

---

## Blade tools

### `blade_insert` — insert a blade

Insert a blade into a chain at an index (default: the end); runs auto-linking on the
text. An optional `rulings` array rides the write (host-side ride-alongs). An optional
`epithet` gives the blade its key-like working-reference label (user ruling
2026-12-28): unique per chain, case-sensitive; empty/whitespace == absent.

**Live writes — main db**

| table | what lands | when |
|---|---|---|
| `uuids` | the new blade's UUIDv7 is registered, gaining its `uuid_ordinal` | always — the registry seats the uuid before the blade row references it |
| `epithets` | a new ordinal for the supplied epithet (first use — the register is verb-assigned, not seeded); a per-chain collision retries once with the epithet mangled to `epithet::blade_id` and the response carries `epithet_deduped: true` | when an epithet is supplied |
| `blades` | a new row: the blade's uuid ordinal, its chain, the body text, `created` and `updated` both set to now — plus the `blade_epithet_ordinal` (NULL = absent) when supplied | always |
| `blade_order` | the new blade takes the chain's last position — a plain insert, nothing else moves | when the index is omitted or points past the last existing blade; a tail append changes no order, so no rebuild happens |
| `blade_order` | the chain's whole slot list is rebuilt gapless, because existing blades shifted down | when the index lands mid-chain |
| `chains` | the owning chain's `updated` timestamp bumps (its content changed) | always |
| `reblades` | `name-ref` rows from the new blade to every existing entity whose name the text mentions exactly; near-misses come back as candidates and are never linked | per match found by auto-linking |

**History writes**

| where | what lands |
|---|---|
| `history` | exactly one row: the subject is the new blade, the op is `blade / insert` — the verb's primary row (the one-verb law, SPEC §3.17) |
| `history_refs` | the mirror |
| `historical_blades` | the family row for this blade: its chain, its uuid ordinal, the body text (via `historical_freeform`), and — when supplied — the `blade_epithet_ordinal` post-image (NULL = absent; registered in `historical_epithets` in the same tx; the RECORDING FOOTPRINT is unchanged — no new op token) — the shift-gate aggregate rides the op token (`simple` / `reordered`), not a flag column |
| `historical_blade_inserts` | ONE row when the insert landed mid-chain (`reordered`): `insert_at_index` — the index argument verbatim (0-based), anchored on the blade's own history row; the chain/blade endpoints JOIN off the family row. A tail append writes no recording rows (the twin is retired for the insert — user ruling 2026-12-26) |

**Not recorded:** the auto-link `name-ref` rows — a consequence of writing the blade;
replay re-fires the insert and the links re-derive.

**Zero cases:** none for a successful insert. A bad index (`invalid_index`) fails before
any write; the refusal parks in the deflected-write cache.

### `blade_edit` — replace a blade's text

Replaces the text by blade id and reconciles the blade's `name-ref` links against the
new text. An optional `epithet` renames the blade's label: a CONTENT change;
blank/whitespace clears it; omitted = unchanged (the presence-mask convention).

**Live writes**

| table | what lands | when |
|---|---|---|
| `blades` | `blade_body` replaced, `updated` bumped; an epithet change (or clear) retargets `blade_epithet_ordinal` — on a per-chain collision the epithet retries as `epithet::blade_id` and the response carries `epithet_deduped: true` | on any text change, or an epithet change (user ruling 2026-12-28) |
| `epithets` | the (possibly new, possibly mangled) epithet text registers its ordinal | when an epithet is supplied |
| `reblades` | the blade's stale `name-ref` rows (names the new text no longer mentions) deleted; new exact matches minted; near-misses returned as candidates | per reconciliation outcome |
| `chains` | the owning chain's `updated` bumps | only when the blade's text actually changed |

**History writes**

| where | what lands |
|---|---|
| `history` | one row: subject = the blade, op `blade / edit` — including a state-changing edit with identical text (the reconciliation alone changed the links) — and an epithet change (a content change, user ruling 2026-12-28) |
| `historical_blades` | the family row: the POST-edit text (an edit has no order axis) + the `blade_epithet_ordinal` post-image (NULL = absent; registered in `historical_epithets` in the same tx — footprint unchanged, no new token) |

**Not recorded:** the stale-ref deletions and new name-ref mints — inherent.

**Zero cases:** an edit with identical text, no stale refs, and no epithet change
changes nothing on disk and mints nothing (an epithet SUPPLY that changes the label
is a content change and claims its row; an unchanged epithet — omitted or
identical — changes nothing).

### `blade_move` — reposition a blade

Moves a blade within its chain or across chains.

**Live writes**

| table | what lands | when |
|---|---|---|
| `blades` | `chain_uuid_ordinal` retargeted | on a cross-chain move |
| `blades` (+ `epithets`) | a cross-chain travel whose epithet collides in the destination is re-labelled `epithet::blade_id` (the dedupe retry; the mangled form registers in `epithets`); the response carries `epithet_deduped: true` | per collision (user ruling 2026-12-28) |
| `blade_order` | the source chain's list closes its gaps | when the blade leaves somewhere other than the source's tail |
| `blade_order` | the destination chain's list re-established with the blade at its landing position | when the landing shifts existing blades (a tail landing doesn't) |
| `chains` | both chains' `updated` bump (one on a same-chain move) | when the move is real |

**History writes**

| where | what lands |
|---|---|
| `history` | one row: subject = the blade, op `blade / move` (the BASE token — user ruling 2026-12-26: every move writes the SAME footprint) |
| `historical_blade_moves` | ONE row: the DESTINATION chain (`dst_chain_uuid_ordinal`) + the RESOLVED landing index (`move_at_index`; omitted index = tail) — the blade rides the anchor's subject; the source chain re-derives from the live data at replay |

**Not recorded:** the family row and the twin are RETIRED for move (user ruling
2026-12-26): the text stands in the blade's own insert/edit rows (move doesn't
change text); the blade-order twin is dropped entirely. The epithet dedupe
mangling is likewise unclaimed — a consequence of the collision state; replay
re-fires the move and re-derives (user ruling 2026-12-28).

**Zero cases:** a same-chain move to the blade's current position is a true no-op —
zero rows, no timestamp bumps. A tail-to-tail cross-chain move claims its history
row + its moves row (the blade changed chains; the landing index = the tail).

### `blade_delete` — delete a blade

Deletes the blade; incoming links are preserved and reported, outgoing links die with
it.

**Live writes**

| table | what lands | when |
|---|---|---|
| `blades` | the blade's row DELETED | always |
| `blade_order` | the chain's list closes its gaps | when the blade was not at the chain's tail |
| `reblades` | the blade's OUTGOING reblades cascade-delete; INCOMING are preserved and reported | always |
| `chains` | the owning chain's `updated` bumps | always |

**History writes**

| where | what lands |
|---|---|
| `history` | exactly ONE row: subject = the deleted blade, op `blade / delete` (the BASE token — user ruling 2026-12-26: the claimed row is delete's ENTIRE recording) |

**Not recorded:** everything else — the family row and the twin are RETIRED for
delete (user ruling 2026-12-26): the replay contract is fully carried by the
identity row (subject = the blade) + the verb's mechanics (the chain resolves
from the blade, the gapless shift re-derives); the dying text stands in the
blade's own insert/edit rows; the cascade deletions are inherent.

---

## Reblade tools

### `reblade_put` — create or update a link

An explicit typed link between two entities (any uuids in the tracked space), with an
optional note. Re-adding an existing link with a different note UPDATES the note;
re-adding it identically changes nothing. The `ruled-at` kind is protected here —
ruling parentage lives in the `ruling` tool, and a public attempt is refused.

**Live writes**

| table | what lands | when |
|---|---|---|
| `uuids` | both endpoints registered if not already | per unregistered endpoint |
| `reblades` | a new row: the two endpoint ordinals, the kind's register ordinal, the note | on a fresh link |
| `reblades` | the note replaced (presence-masked: omitted leaves it, an explicit null clears it) | on a re-add with a different note |

**History writes**

| where | what lands |
|---|---|
| `history` | one row: subject = the SOURCE endpoint, op `reblade / put` — on a fresh link and on a note update |
| `historical_reblades` | the family row: the kind ordinal, the DESTINATION endpoint (the non-subject endpoint rides the family row — an edge has no uuid of its own), and the note (via `historical_freeform`) — the post-image in both cases |
| `history_refs` | the mirror |

**Zero cases:** an identical re-add (same link, note unchanged or absent) claims
nothing — the existing edge is returned untouched. A `ruled-at` kind is refused
(`protected_kind`) and the refusal deflects.

### `reblade_delete` — remove a link

Deletes one link by its endpoint + kind triple.

**Live writes**

| table | what lands | when |
|---|---|---|
| `reblades` | the row DELETED | always (an absent link is a `not_found`, nothing lands) |

**History writes**

| where | what lands |
|---|---|
| `history` | one row: subject = the SOURCE endpoint, op `reblade / delete` |
| `historical_reblades` | the family row: the kind ordinal and the dead destination — the row is load-bearing, because the triple is the link's identity and the history row alone doesn't carry it. The note is NOT recorded (replay doesn't need it) |

**Not recorded:** links killed by cascades (a delete/dissolve sweeping outgoing reblades,
a merge's retarget pairs) — those ride their verbs and mint nothing of their own.

---

## `intention` — the intention verb

Six actions on the view-layer categories. Memberships are chain-only.

### `put` — create or refine an intention

Presence-masked upsert by name (or by `intention_id`, which must agree with any supplied
name). Fields: `no_autolink` (0/1 — excluding the intention from the auto-link registry).

**Live writes**

| table | what lands | when |
|---|---|---|
| `uuids` + `intentions` | a new row: the intention's uuid ordinal, `intention_name`, `no_autolink` | on a fresh mint |
| `intentions` | `intention_name` or `no_autolink` changed | on a refining update |
| `reblades` | SYNC name-refs (user ruling 2026-12-25): on a fresh UNFLAGGED mint, existing blade text mentioning the name gets `name-ref` rows (blade → intention) — disk-only, NO history rows; a flagged mint skips | per matching pre-existing blade |

**History writes**

| where | what lands |
|---|---|
| `history` | one row: subject = the intention, op `intention / put` — on a fresh mint and on any refining change |
| `historical_intentions` | the family row: the name (via `historical_freeform`) and `no_autolink` — the post-image |

**Zero cases:** a put that changes nothing mints nothing.

### `rename` — rename an intention

**Live writes:** `intentions.intention_name` changed (a case-insensitive collision with
another intention is refused, `duplicate_name`).

**History writes:** one row, op `intention / rename` (subject = the intention) + the
family row carrying the new name. The membership rows and the `no_autolink` flag travel
untouched. A rename onto the intention's own name is a no-op.

### `attach` — file a chain under an intention

**Live writes:** a `chain_intention_map` row (absent-case only; idempotent).

**History writes:** one row, op `intention / attach`, subject = the INTENTION (the
chain rides the family row) + `historical_chain_intention_map`. An already-mapped
membership mints nothing.

### `detach` — unfile a chain

**Live writes:** the `chain_intention_map` row deleted (absent-case: idempotent no-op).

**History writes:** one row, op `intention / detach`, subject = the INTENTION (the
non-subject chain rides the family row) + `historical_chain_intention_map`. The
intention's own row is untouched.

### `move` — relocate chain membership(s)

The membership-side mirror of `blade_move`: pops chain membership(s) from the source
intention onto a destination (by id or name; a destination NAME that doesn't exist is
minted).

**Live writes**

| table | what lands | when |
|---|---|---|
| `intentions` + `uuids` | the destination intention, if addressed by name and not yet existing | per fresh destination |
| `chain_intention_map` | the membership row(s) deleted from the source, inserted under the destination | per moved chain (a chain already under the destination: the delete leg runs, the insert collapses) |
| `reblades` | SYNC name-refs (user ruling 2026-12-25): the fresh destination's mint scans existing blade text for the destination name — disk-only | per matching pre-existing blade |

**History writes**

| where | what lands |
|---|---|
| `history` | a fresh destination's `intention / put` ride-along FIRST, then ONE `intention / move` row per moved chain — subject = the SOURCE intention; the two non-subject endpoints (the chain, the destination) ride the family row |
| `historical_intention_moves` | the family rows: the mover chain + the destination |

**Zero cases:** destination == source is a true no-op (`moved: 0`). A chain not under
the source fails the WHOLE call atomically (`not_found` — one bad chain fails the
batch).

### `delete` — delete an intention

Gated: refused `not_empty` while member chains OR ruling parents exist.

**Live writes:** the `intentions` row DELETED (passes the gate only when empty of both).

**History writes:** exactly ONE forensic row, op `intention / delete`; ZERO family rows.

---

## `open_item` — the tracking-item verb

Two actions. The space is human-driven: the agent is a caretaker, one item per call.

### `put` — create or update an item

Presence-masked create-or-update by `open_item_id` or `name`. Fields: `state` (against
the `open_item_states` register), the body, and the seven freeform tracking fields
(quantity, key position, due, priority — untyped, stored as given).

**Live writes**

| table | what lands | when |
|---|---|---|
| `uuids` + `open_items` | a new row: the item's uuid ordinal, name, state ordinal, body, the freeform fields | on a fresh mint (name-addressed) |
| `open_items` | the supplied fields replaced (an explicit null clears a stored field) | on an update |
| `reblades` | SYNC name-refs (user ruling 2026-12-25): on a fresh mint, existing blade text mentioning the name gets `name-ref` rows (blade → item) — disk-only, NO history rows | per matching pre-existing blade |

**History writes**

| where | what lands |
|---|---|
| `history` | ONE row per MODIFIED item row: subject = the item, op `open_item / put` |
| `historical_open_items` | the family row: the complete post-put snapshot — all nine content columns (name, body, the seven freeform fields) as `historical_freeform` ordinals plus the state ordinal. A cleared field records NULL; there is no clear-tracking |

**Zero cases:** a put where every supplied value equals what's stored mints nothing.

### `delete` — delete an item

**Live writes**

| table | what lands | when |
|---|---|---|
| `open_items` | the item's row DELETED | always |
| `reblades` | incoming reblades preserved and reported; outgoing die with the row | always |
| `rulings` | any ruling left with zero live parents dies with it, reported as `killed_rulings` | per affected ruling |

**History writes:** exactly ONE forensic row, op `open_item / delete`; ZERO family rows
(replay re-fires the delete from the uuid).

---

## `ruling` — the settled-judgment verb

Four actions. A ruling sits under one or more PARENTS (chains, blades, open items,
intentions — addressed by uuid) via `ruled-at` edges, ordered per parent in
`ruling_order` (the fourth ordering axis). A ruling cannot exist without parents, and
the parentage edges are disk-only: they never ride the history's reblade family table —
the ruling family records through its own tables (`historical_rulings` and
`historical_ruling_admin`; the `historical_ruling_order` twin is DROPPED — user
ruling 2026-12-26).

### `put` — create or update a ruling

Presence-masked upsert by name. `parents` (a deduped uuid array) is REQUIRED on a fresh
mint and optional on an update (supplying parents adds fresh edges; omitting them leaves
parentage unchanged). Fields: `state`, `body`.

**Live writes**

| table | what lands | when |
|---|---|---|
| `uuids` + `rulings` | a new row: the ruling's uuid ordinal, `ruling_name`, `ruling_state` ordinal, `ruling_body` | on a fresh mint |
| `rulings` | `ruling_name` / state / body replaced | on a content update |
| `ruled-at` edges (`reblades`) | parent → ruling edges for each freshly supplied parent | per gained parent |
| `ruling_order` | a slot appended under each freshly gained parent | per gained parent |

**History writes**

| where | what lands |
|---|---|
| `history` | one row: subject = the ruling, op `ruling / put` — on a fresh mint, on a content change, and on a parents-only change alike |
| `historical_rulings` | the family row — but ONLY when the body is involved (name / state / body): the fresh mint always carries it; a parents-only put claims ZERO family rows (the post-put image: name, state, body) |
| `historical_ruling_admin` | one row per GAINED parent (gained parent, extra NULL), anchored on the put's own row. Re-supplying an already-held parent records nothing (user ruling 2026-12-26 — the twin's placement face is retired; the slot pos is dead, tail-only seating is derivable) |
| `history_refs` | the mirror |

**Never neither:** a put's history row always comes with either a `historical_rulings`
row or admin rows (a fresh mint always has parents, so it always has gained-parent rows).

**Zero cases:** a put that changes nothing (same values, no fresh parents) mints nothing.

### `move` — transfer a ruling to a new parent

The 1:1 parentage transfer: requires EXACTLY one live parent (a multi-parented ruling
is refused — the batch remove-then-add footgun doesn't exist on the public surface).

**Live writes**

| table | what lands | when |
|---|---|---|
| `ruled-at` edges | the old parent's edge replaced by the new parent's | always (a real move) |
| `ruling_order` | the slot dropped under the old parent (its list closes gaps) and appended under the new one (a tail append) | always (a real move) |

**History writes**

| where | what lands |
|---|---|
| `history` | one row: subject = the ruling, op `ruling / move` (the BASE token — every move writes the same footprint, user ruling 2026-12-26) |
| `historical_ruling_admin` | ONE transfer row: the moved-from parent + the moved-to parent — and NOTHING else. The reorder face is RETIRED (user ruling 2026-12-26): the moved-from parent's gapless renumbering re-derives on replay by re-firing the verb; the moved-to parent is always a tail append |

**Zero cases:** a move onto the current parent is a true no-op. The ruling row itself
is never modified (no `updated` bump) — parentage is not content.

### `detach` — pop parents off a ruling

Removes the listed parents WITHOUT destroying the ruling. If the detach would leave the
ruling with zero live parents, the ORPHAN RESCUE fires in the same transaction: the
ruling is landed under the server-constant holding intention `Orphaned Rulings`
before anything is popped — the ruling is never parentless at any point. (The pen is
born on the first-ever orphanage; an empty pen stays deletable and is re-minted on the
next orphanage.)

**Live writes**

| table | what lands | when |
|---|---|---|
| `ruled-at` edges + `ruling_order` | the listed parents' edges and slots dropped (their lists close gaps); a listed parent that isn't live is a no-op pop | per real pop |
| `intentions` | the pen intention, if it doesn't exist yet (seeded `no_autolink`) | on the first-ever rescue |
| `ruled-at` edge + `ruling_order` slot | the pen as the ruling's new parent | on a real rescue |

**History writes**

| where | what lands |
|---|---|
| `history` | the rescue FIRST (a preemptive `ruling / put` — the pen gaining the ruling as parent; plus, on the first-ever orphanage, the pen's own `intention / put` birth row), then ONE `ruling / detach` row for the call — subject = the ruling. The per-parent fan-out lives in the admin rows, not in history rows |
| `historical_ruling_admin` | one row per popped parent (the popped parent recorded; extra NULL) + the rescue put's pen-gain row (gained parent = the pen, extra NULL -- user ruling 2026-12-26) — and NOTHING else; the reorder face is RETIRED (each popped parent's gapless renumbering re-derives on replay) |
| `historical_intentions` | the pen's birth family row — first-ever orphanage only |

**Refusals:** popping the pen as the ruling's SOLE live parent is refused `not_empty`
(with exactly one parent left, `delete` with `force1` is the verb that finishes the
job). A detach listing the pen AND the last other parent excludes the pen from the
effective pops — the rescue has the last word.

### `delete` — end a ruling

The default refuses (`not_empty`, returning all live parent uuids). `force1` succeeds
if and only if EXACTLY one live parent remains — the sole death gate (detach can
structurally never reach the zero-parent state, because the rescue inserts first).

**Live writes**

| table | what lands | when |
|---|---|---|
| `rulings` + `ruled-at` edges + `ruling_order` | the ruling, its last edge, and its slot rows all die | under `force1` with exactly one parent |

**History writes:** exactly ONE forensic row, op `ruling / delete` (the BASE token;
subject = the ruling); ZERO family rows, ZERO admin rows — the death claims NOTHING
beyond the forensic row. The reorder face is RETIRED (user ruling 2026-12-26): the
sole parent's gapless renumbering re-derives on replay by re-firing the delete.

**Not recorded:** a ruling killed by a cascade (a chain / blade / open-item delete
leaving it parentless) — inherent to that verb, reported in its response
(`killed_rulings`) but minting no ruling-family rows of its own.

---

## `deflected_write` — the cache eraser

### `clear` — erase parked failures

Erases from the `deflected_writes` cache (main db) by exactly one of `id` (a single
row) or `group_id` (a whole failed batch). Idempotent on already-cleared rows;
`not_found` when nothing matches.

**Live writes**

| table | what lands | when |
|---|---|---|
| `deflected_writes` | the matching pending rows flipped to cleared (with `cleared_at`) | on a real clear |

**History writes:** NONE — the cache sits outside the timeline; its own space is the
record. The `write_id` is minted but unrecorded.

**The cache itself:** every FAILED content-write call parks a row here automatically
(verb + canonical args + error; a failed batch parks all its ops under one group id).
That parking happens outside the transaction — a failed write rolls back to nothing,
then the failure itself is recorded. Successful writes never park, and an identical
successful write auto-clears the matching parked rows in its own transaction.

---

## `batch` — a composition, not an operation

`batch` executes a list of write ops in ONE transaction, all-or-nothing, in order. It
has no writes of its own: each op's entry above applies verbatim, and the whole batch
shares ONE `write_id` (the request), with each op's rows taking the next
`write_rank_ordinal` in sequence. A failure anywhere rolls the whole batch back — and
parks every op in the deflected-write cache under one group id.

---

## Verifying an entry

Every claim here is checkable two ways:

- **In a db viewer:** read the `v<Table>` views — they render ordinals back as uuid
  strings and register text, so a family row, a placement row, or a `history` row can
  be eyeballed against the entry that describes it.
- **In the code:** the handlers live in `qatena/verbs.py` (one `_h_*` function per
  op), the schemas in `qatena/schema.py`, and the contracts in SPEC §3.1–§3.22.