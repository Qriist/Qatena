# History mint-map — manual review table

Source: `history-rearch` @ `a56e6b1`. Generated 2026-11-30 for the manual review of the
current history logging mechanics.

Notation: `(uuid, field, old→new)` — HISTORICAL: the `field`/`old`/`new` value slots were
DROPPED 2026-12-20 (Phase-3 condensation); the tuples keep that form as an intended-value
readability reference, and every `history` row is IDENTITY-ONLY; `∅` = NULL;
`op` = the row's `op` column. Review State is updated as each row is verified.

Update history:

- 2026-11-30 update: Ruling 1 (saga no-clear) and the `seed` removal (Finding 3b)
  implemented — rows 37/41/42 resolved. Second update: open_item rows 23–28 rewritten
  under the per-row ruling (one `history_ordinal` per modified row; the P3 per-field
  fan-out removed) — implemented + test-pinned. Third update: rows 23–28 reviewed live on
  `review-openitem` (2026-11-30): 23/24/26/27/28 OK; 25 NULL ISSUE (the explicit-null
  clear is unexercisable through the live tool — the interface null-collapse; PENDING
  investigation item).
- Fourth update (2026-12-06): the chain / blade / reblade rows re-pointed to the live
  shape (user worded: "you may update chain, blade, reblade and ruling rows as you see
  fit within that mint map since we haven't yet gotten to them") — the one-verb ruling
  (2026-12-02), the cascade-rides-verb ruling (2026-12-01 18:11), and the visit-4 stamps
  folded in; the ruling verb (built 2026-12-04, after this table) gains its own rows
  54–58, PENDING. NOTE on op tokens: since ruling 2026-12-03 the `op` column carries the
  `class / action` form (space-slash-space, e.g. `chain / put`); the table's
  Verb/Action column keeps verb names for readability.
- Fifth update (2026-12-06, same day, user words): the table reflects the old system's
  INTENDED values as the reference point (value slots die at the end of Phase 3 — stamps
  are interim, not this doc's concern); rows 1/2/5 absorb the deleted 51/53; the
  autoexport rows 43-46 are DELETED (out of scope); the intention family (rows 29-33,
  47-50) flipped to OK; findings 1/2/5 annotated with their resolutions.
- Sixth update (2026-12-06, same day, user words "break up the giant list"): the single
  table is split into per-family collapsible sections (walk order: chain → blade →
  reblade → ruling → intention → open_item → vambrace → misc); row CONTENTS unchanged
  except the intended-value consistency fixes on rows 8/9 and the stale row-51 pointer
  in row 56.
- Seventh update (2026-12-20): the Phase-3 condensation landed — the
  `field`/`old_val`/`new_val` value slots are DROPPED and the Phase-2 stamp machinery
  REMOVED (`history` is IDENTITY-ONLY); the ruling family's recording was REDESIGNED
  (authoritative spec `scratch/RULING_RECORDING_SPEC.md`) — the ruling section rewritten
  to the live shape, and the stamp / value-slot claims across the table reframed as
  historical.

## How the minting works

- Every write request mints **one `write_id`** (UUIDv7), even when it stores zero rows
  (returned, never recorded).
- Storage re-point (walk 2, user rulings 2026-12-19): the uuid is registered per db and
  stored as `write_uuid_ordinal` (the timeline tables carry FKs onto the `uuids` /
  `historical_uuids` registries; the family/twin anchor columns carry NO FK — the
  history-car rule); readers render the string back under the unchanged `write_id` key,
  and the request-internal ordinal column is now `write_rank_ordinal`.
- The walk-2 BATCH (user rulings 2026-12-19; commits `10b6329`..`974892b`) extended the
  same treatment:
  - every entity PK + entity-reference uuid column — `<thing>_uuid_ordinal` (FKs onto
    `uuids` / `historical_uuids` live; the sidecar family-car columns NO FK — the
    history-car rule);
  - `history.subject_uuid` / `history_refs.subject_uuid` — `subject_uuid_ordinal`
    (timeline FKs);
  - `history.op` — `op_id` (FK onto the seeded `historical_ops` register — 25 pairs; the
    rendered vocabulary stays the `class / action` token);
  - views + render boundaries keep the existing external keys rendering uuid STRINGS (the
    x_id ruling; the API surface UNCHANGED).
- Each row-modifying event mints **one `history_ordinal`** (dense global, +1 per event in the request), landing as a sidecar `history` row + its 1:1 `history_refs` mirror in the same spanning tx.
- A true no-op mints nothing. The old `_rev` `old == new` dedupe gate is GONE — with the
  value slots dropped, `_rev(tx, uuid, op=None)` appends `(op, uuid)` UNCONDITIONALLY;
  every call site guards its own change check, and a no-op request returns before any mint.
- **On value slots (DROPPED 2026-12-20):** the Phase-3 condensation landed — the
  `field`/`old_val`/`new_val` columns are OUT of `history`, which is IDENTITY-ONLY
  (`history_ordinal`, `write_uuid_ordinal`, `write_rank_ordinal`, `op_id`,
  `subject_uuid_ordinal`, `timestamp`), and the Phase-2 stamp machinery
  (`_PHASE2_STAMPS` / `_phase2_stamp`, the `[PHASE 2]` literals) is REMOVED entirely —
  every family reached COMPLETE before the slots went. The tuples below keep their
  `(uuid, field, old→new)` INTENDED-value form as a readability reference for the
  reconstruction review; no column stores them. The family tables carry the real payloads.

## Mint map

<details>
<summary><strong>chain</strong> — rows 1–11, 52, 59 · 1–6 + 52 OK (user-reviewed 2026-12-06; the delete cascade functionally verified 15/15); 7–11 OK (the split/merge increments confirmed 2026-12-06/07); 59 re-pointed 2026-12-18 (the pen MIGRATED to an intention carrier — ruled + built; the rulings visit built + confirmed the same day)</summary>

| # | Review State | Verb/Action | history_ordinal Mint Event |
|---|--------------|-------------|-----------------------|
| 1 | OK | `chain_put` | `(cid, name, ∅→name)` — the FRESH BIRTH (a first appearance is a change); the post-put name rides `historical_chains` (visit 4 spin-out). One of the `chain / put` sites (rows 1 / 2 — the third site, the pen birth at row 59, migrated to op `intention / put` 2026-12-18; the three-way split user worded 2026-12-06); a no-op put mints nothing |
| 2 | OK | `chain_put` | `(cid, name, old→new)` — the RENAME POST-IMAGE (an id-addressed put with a differing name); the post-image rides `historical_chains` (new-value-only — the old name stays derivable by walking prior snapshots). Second of the `chain / put` sites (the third site migrated out 2026-12-18) |
| 59 | RULING | `intention` put (pen birth) | `(oid, name, ∅→Orphaned Qatena Rulings)` — the ORPHAN-RESCUE PEN BIRTH: minted under RULING DETACH when a ruling would lose its last parent, but carrying op `intention / put` per the family-op ruling — the token IS the family — so it rides `historical_intentions` (seeded no_autolink=1, the backbone pattern); minted ONLY on the first-ever orphanage (the pen's existence is the state); the preemptive rescue put + the detach rows follow it (row 66). **MIGRATED from op `chain / put` / `historical_chain_headers` — user ruling 2026-12-18 + BUILT 2026-12-18 (intentions became valid ruling carriers; the pen is an intention now; lookup-then-birth — a user intention bearing the name is adopted; an empty pen stays deletable under the new ruling-parents gate and self-heals on the next orphanage). Uniform treatment intact — the token IS the family. The 2026-12-06 DEFERRED revisit happened; the rulings visit built + confirmed 2026-12-18 and the ruling family's RECORDING was redesigned 2026-12-20 (see the ruling section)** |
| 3 | OK | `chain_put` | `(sid, name, ∅→name)` — each freshly created intention in the call (the `intention / put` ride-along; the payload rides `historical_intentions`) |
| 4 | OK | `chain_put` | `(sid, intention, ∅→chain name)` — each intention newly mapped to the chain, UNDER THE INTENTION (the `intention / attach` ride-along, the hook 2026-12-06; the same shape as row 47); the chain endpoint (`chain_uuid_ordinal`) rides `historical_chain_intention_map`; an already-mapped membership mints nothing |
| 52 | OK | `chain_put` | **family rows** (not `history` rows) — one `historical_chains` row per put row, keyed on the claiming `history_ordinal` (PK + FK), carrying `write_uuid_ordinal` (the double anchor — walk 2 re-point; the view renders the uuid string) + the post-put `name` (NOT NULL — a chain always has a name: birth requires it, rename always sets it, no clear path); NO `history_refs` mirror (outside the full-bijection subject set) |
| 5 | OK | `chain_delete` | `(cid, name, name→∅)` — the header (forensic). ZERO family rows: replay walks the main `history` as the source of truth — the delete re-fired by uuid off the anchor, the name derivable from the last `historical_chains` snapshot; the cascade (row 6) mints nothing; incoming reblades preserved + reported |
| 6 | OK | `chain_delete` | **none** — cascades ride on the verb (ruling 2026-12-01 18:11 + one-verb 2026-12-02): the cascade-deleted blades, membership-map deaths, and the chain's outgoing reblades are modified-but-unclaimed — re-derived on replay by re-firing the verb; incoming reblades preserved + reported; killed rulings reported at the site (the pre-ruling `(bid, text, text→∅)` per-blade rows are gone) |
| 7 | OK | `chain_split` | `(sid, chain_split, ∅→new-uuid, op=chain_split)` — the DRIVER, minted after the ride-alongs with `tx.set_anchor()` (it anchors BOTH order snapshots); the DRIVER row IS the new chain's BIRTH (the new uuid rides its value slot) — the travels + the map rows are UNCLAIMED (one-verb ruling), and the new chain's NAME rides `historical_chains` anchored on the driver's history_ordinal (user ruling 2026-12-07, a standard header, no specialized table). The row itself is IDENTITY-ONLY — the driver's op-repeated placeholder `field` rides nothing (the value slots were DROPPED 2026-12-20; the driver's table-shape revisit RESOLVED 2026-12-07 — no specialized table, the name rides historical_chains); the pre-one-verb `(nid, name, ∅→name)` header row is gone |
| 8 | OK | `chain_split` | `(sid, name, ∅→name)` — each freshly created intention (the call's `intentions` param) — the `intention / put` ride-along (payload rides `historical_intentions`) |
| 9 | OK | `chain_split` | **none** — the split's intention attaches are INTRINSIC (user ruling 2026-12-06: the membership duplication (inherited source members + supplied additions) is verb-inherent, like `chain_merge`'s map union (row 11) — disk-only, NO attach rows, unclaimed, re-derived on replay by re-firing the verb; the J3 map semantics stand on disk) |
| 10 | OK | `chain_merge` | `(did, chain_merge, ∅→survivor-uuid, op=chain_merge)` — the DRIVER, the merge's ONLY row (one-verb ruling; empty-fold merge still exactly 1): the driver CLAIMS the dissolved header (no `name→∅` death row); the travels, the map union, the reblade moves (incoming retarget + outgoing re-source onto the survivor — user ruling 2026-12-07), the ruling relink are UNCLAIMED; TWIN-EXEMPT (user ruling 2026-12-07: the append is intrinsic — the replay unit is the verb itself, so the merge writes NO historical_blade_order rows; supersedes the as-is did_ids-conditional survivor snapshot). **2026-12-18 carrier note (field-sweep gap-fix, user ruling 2026-12-18):** the `into` parameter (the survivor's uuid) now rides a one-payload family row in `historical_chain_merges` (`into_uuid`) — the sweep found that with no value-slot carrier (TWIN-EXEMPT + the ruling-order twin fires only conditionally), replay still needs `into` to re-fire the verb; the ROW SET is unchanged (the driver remains the merge's ONLY history row; the tuple above is the intended-value reference only — the value slots are GONE, dropped 2026-12-20); the controlled-fanning alternative was rejected ("a bunch of extra rows/columns when there's only one actual target") |
| 11 | OK | `chain_merge` | **none** — the map union is disk-only under the one-verb ruling (no attach ride-alongs for merge; the membership moves are INTRINSIC -- settled by symmetry with the split's attaches in the user's five-point intent pass 2026-12-07 ("intentions get moved"); the pre-one-verb per-intention rows are gone) |

</details>

<details>
<summary><strong>blade</strong> — rows 12–18, 60–63 · all OK (the family walk completed; the blade family confirmed 2026-12-09)</summary>

| # | Review State | Verb/Action | history_ordinal Mint Event |
|---|--------------|-------------|-----------------------|
| 12 | OK | `blade_insert` | History row identity-only (family confirmed 2026-12-09) + family row in `historical_blades` (chain_uuid_ordinal, blade_uuid_ordinal, the new text, `reordered`). Twin: FIRES only for a mid-chain insert (the shift gate, ruled 2026-12-07) — a tail append writes ZERO order rows |
| 13 | OK | `blade_insert` | **none** — the autolinked name-ref mints are DISK-ONLY under the one-verb ruling (2026-12-02): replay re-fires the blade write and re-derives the refs; the blade's history row is the request's only row (the pre-ruling `(bid, name-ref, ∅→dst)` per-ref rows are gone) |
| 14 | OK | `blade_edit` | Family row in `historical_blades` (the post-text, `reordered` always 0 — no order axis in an edit) — a real text change; the history row is identity-only |
| 60 | OK | `blade_edit` | Family row in `historical_blades` (the post-text, `reordered` 0) — the O1 identity shape (intended old == new; the history row itself carries no value slots) for the state-changing identical-text edit (stale-ref reconciliation only): the row still claims its O1 (the reconciliation changed it), while the autolink deletions themselves are DISK-ONLY (row 16) |
| 61 | OK | `blade_edit` | **none** — the TRUE no-op (identical text, no stale refs): zero events, no `updated` bumps (the aac3ab3 audit gated every `updated` site — a successful write that changes no disk state records nothing); write_id minted-but-unrecorded |
| 15 | OK | `blade_edit` | **none** — autolinked name-ref mints are DISK-ONLY (the one-verb ruling; replay re-fires the blade write) |
| 16 | OK | `blade_edit` | **none** — stale-ref removals in reconciliation are DISK-ONLY (the one-verb ruling; the pre-ruling `(bid, name-ref, dst→∅)` rows are gone) |
| 17 | OK | `blade_move` | **cross-chain travel** + family row (the DESTINATION chain, the text, `reordered`) — the history row identity-only; the twin fires PER SIDE only on a genuine shift (source departure not from the source's tail, or a landing that is not the destination's tail) — a tail→tail move writes ZERO order rows (the shift gate, ruled 2026-12-07; the travel row is the anchor); the order rows live in `historical_blade_order` (Option B ruling) |
| 62 | OK | `blade_move` | **same-chain reposition** + family row (`reordered` always 1 post-J1) — the O1 identity shape (intended old == new); there is NO `_rev` dedup gate (dropped with the value slots 2026-12-20 — every call site guards its own change check; here the guard is the J1 positional test, so a verb that changes a chain's order always mints ≥1 row and the snapshot's anchor exists); the order snapshot lands only when the slot list actually changed (provably always post-J1) |
| 63 | OK | `blade_move` | **none** — the positionally-identical same-chain move (the J1 ruling 2026-12-01): TRUE no-op — the guard returns before any SQL: zero events, no order churn, no `updated` bumps; write_id minted-but-unrecorded |
| 18 | OK | `blade_delete` | Family row in `historical_blades` carrying the DYING text (minted specifically for the reorder flag; the lossless text copy stands in the blade's own insert/edit rows); the history row is identity-only — op + uuid (the forensic text rides no row slot); `reordered` = 1 iff the blade was NOT at its chain's tail — a tail delete writes ZERO order rows (the shift gate, ruled 2026-12-07) |

</details>

<details>
<summary><strong>reblade</strong> - rows 19-21 + 69 - all OK (visit 6 built 2026-12-09; CONFIRMED 2026-12-10; the rename to put/delete rides the confirmation)</summary>

| # | Review State | Verb/Action | history_ordinal Mint Event |
|---|--------------|-------------|-----------------------|
| 19 | OK | `reblade_put` | Visit 6 (ruled + built 2026-12-09; CONFIRMED 2026-12-10): the history row is identity-only (op + uuid = the src) + family row in `historical_reblades` (kind -- the field moved off the row; since Phase 3 normalization step 2, user ruling 2026-12-18, the payload IS `reblade_kind_ordinal` --, dst_uuid_ordinal, the reclaimed note -- the note TEXT rides `historical_freeform` as `note_ordinal` since content normalization walk 1, pass 1 (user rulings 2026-12-19; PK0 cleared=0 / absent=NULL; NO FK -- the history-car rule)). Idempotent duplicate add = ZERO rows (row 20). The protected `ruled-at` kind is rejected + deflected `protected_kind` (row 68) |
| 20 | OK | `reblade_put` | **zero-event** — a duplicate add returns early (idempotent; rowcount 0 claims nothing — the S27b shape) |
| 21 | OK | `reblade_delete` | Visit 6: the history row is identity-only + family row in `historical_reblades` (the kind ordinal -- `reblade_kind_ordinal` since normalization step 2, dst_uuid_ordinal = the dead endpoint -- replay re-fires by the (src, dst, kind) VALUE triple; note stays NULL (`note_ordinal` NULL since content normalization walk 1, pass 1), ruled 2026-12-09 -- replay doesn't care). Explicit removals mint; cascaded removals (delete/dissolve verbs, merge retarget) ride on the verb and mint nothing (row 6) |

</details>

<details>
<summary><strong>ruling</strong> — rows 54–58, 66–68 · all OK (the verb was built 2026-12-04, after this table; its own shape-establishing visit is last in the walk — visit 7 ruled + BUILT 2026-12-18, CONFIRMED by the user 2026-12-18 after the on-disk review of the emitted stable pair; the row CONTENT + the STATES flipped with the confirmation; normalization
pass 2 (user rulings 2026-12-19): the family snapshot's state slot is now
`ruling_state_ordinal` (FK onto the sidecar's seeded register
`historical_ruling_states`); content normalization walk 1, pass 6 (user
rulings 2026-12-19): the snapshot's name + body slots are now
`ruling_name_ordinal` / `ruling_body_ordinal` (they ride `historical_freeform`
as verb-aware ordinals, NO FK; `vHistorical_rulings` denormalizes both back).
<strong>RECORDING REDESIGN (2026-12-20; authoritative spec
`scratch/RULING_RECORDING_SPEC.md`): the rows below carry the LIVE shape</strong> —
`historical_reblades` is RETIRED for rulings (ZERO ruled-at rows — the F5-UNIFIED
borrowing superseded); parentage transfers record into the NEW
`historical_ruling_admin` table (move: 1 row, parent = moved-from, extra =
moved-to, reordered; detach: N rows, one per popped parent, extra NULL); the
twin `historical_ruling_order` carries TWO styles — put placements (ONE row per
GAINED parent) + move/detach reorder sets (reordered=1 only; single flag,
departing parent only); `ruling / delete` is shift-gated (tail death → no
reorder set). The Phase-2 stamps are gone with the value slots (row states stay
OK — the confirmation governs; the redesign + normalization are not
re-reviews)</summary>

| # | Review State | Verb/Action | history_ordinal Mint Event |
|---|--------------|-------------|-----------------------|
| 54 | OK | `ruling` put | `(rid, name, ∅→name)` — a fresh mint (one primary row, whatever body/state the entry carries); a row-changing update (a content column OR a gained parent) = ONE O1 row (intended shape `name`, old == new — the history row is identity-only); a no-op = zero; parent edges (`ruled-at`, disk-only) mint no edge rows on put — parents are UUIDs (entities — chain / blade / open item / intention since the carrier ruling 2026-12-18), the tool's `parents` param; rulings are NEVER autolink targets (the two UNION branches deleted from `load_aliases`). RECORDING (redesign 2026-12-20): the `historical_rulings` CONTENT row is minted ONLY when the body is involved (a fresh mint always; a content change) — a PARENTS-ONLY put's history row claims ZERO family rows; the twin face is ONE placement row in `historical_ruling_order` per GAINED parent (the ruling's placement under it, anchored on the put's own history row) — re-supplying an already-held parent records NOTHING (gained-only, user ruling 2026-12-20). The snapshot itself: name / state / body — the complete post-put image, the open_item precedent — keyed on the claiming history_ordinal; id / created / updated excluded (the anchor carries uuid + timestamp); no history_refs mirror. ANNOTATED (normalization
pass 2, user rulings 2026-12-19): the snapshot's state slot carries
`ruling_state_ordinal` (FK onto the sidecar's seeded register
`historical_ruling_states`) — the ordinal, not the value string. ANNOTATED
(content normalization walk 1, pass 6, user rulings 2026-12-19): the
snapshot's name + body slots carry `ruling_name_ordinal` /
`ruling_body_ordinal` — verb-aware `historical_freeform` ordinals, NO FK (the
history-car rule; captured at the fresh + O1 sites, shared by the host-side
ride-along helpers); `vHistorical_rulings` denormalizes both back |
| 55 | OK | `ruling` move | ONE history row per call — the 1:1 parentage transfer, EXACTLY one live parent required; a move onto the current parent is a true no-op (zero events). SUBJECT MODEL (user ruling 2026-12-18): the row's subject is ALWAYS the RULING for every ruling-verb row, content AND edge alike (the edge's own live subject is the PARENT — src; direction parent→ruling). RECORDING (redesign 2026-12-20): ONE `historical_ruling_admin` row — parent_uuid_ordinal = the MOVED-FROM parent, extra_uuid_ordinal = the MOVED-TO, reordered — + a twin reorder set in `historical_ruling_order` ONLY when reordered=1 (a mid-list departure shifts the remaining slots); ZERO `historical_reblades` rows (the old edge's death is verb-inherent / unclaimed / re-derived on re-fire; the F5-UNIFIED `historical_reblades` borrowing — which had carried dst = the NEW parent + note = the OLD parent's uuid via `note_ordinal` — is RETIRED) |
| 56 | OK | `ruling` detach | ONE history row per detach call (the per-parent fan-out moved OUT of the history rows — redesign 2026-12-20), subject = the ruling (subject model, row 55); a listed parent that is not live is a no-op pop (no row, no admin row, no error); the ruling row itself unmodified. RECORDING: ONE `historical_ruling_admin` row per popped parent, in param order (parent = the POPPED parent, extra NULL, reordered per the pre-detach list) + twin reorder sets for the reordered departures only; ZERO `historical_reblades` rows. Popping the pen as the SOLE live parent is refused `not_empty` (force1 is the verb that finishes the job); a detach listing the pen AND the last other parent excludes the pen from the effective detach set — the rescue is the last word |
| 66 | OK | `ruling` detach (orphan rescue) | the ORPHAN RESCUE: a detach that would leave ZERO live parents lands the ruling in the server-constant intention `Orphaned Qatena Rulings` (migrated from a chain header to an intention carrier — user ruling + built 2026-12-18) in the same spanning tx — the pen's birth rides as an `intention / put` row (row 59, uniform treatment — seeded no_autolink=1) minted ONLY on the first-ever orphanage. RECORDING (redesign 2026-12-20): the rescue is a PREEMPTIVE `ruling / put` onto the pen (a parent-gain, recorded AS a put) — its OWN history row + a pen PLACEMENT twin row in `historical_ruling_order` (gained-only) — minted ONLY on an actual parent-gain (a fresh pen, or an existing pen not already a live parent); the ruling is NEVER parentless at any point (the pen is gained BEFORE the old parents pop; the would-orphan condition is state-derivable at the boundary); ZERO `historical_reblades` rows. Emission order: pen birth (first orphanage only) → preemptive put → bulk detach rows + admin rows |
| 57 | OK | `ruling` delete | default REJECTS `not_empty` (returns ALL live parent UUIDs, mints nothing); `force1` succeeds iff EXACTLY one live parent → exactly one forensic row (identity-only — op + uuid; the forensic name rides no row slot; visit 7; CONFIRMED by the user 2026-12-18) and ZERO family rows (the visit-2 precedent: replay re-fires the delete by uuid off the anchor). The sole parent's twin reorder set is SHIFT-GATED (user ruling 2026-12-20, matching move/detach): it fires ONLY when the death gapped (the ruling sat mid-list, shifting the remaining slots) — a tail death writes ZERO reorder rows; a parent ending empty contributes zero rows either way — the sole death gate; a ruling's zero-live-parents death from a delete verb's cascade (chain_delete incl. its blades, blade_delete, open_item delete) is inherent / unclaimed / re-derived — killed rulings reported (uuid + name) at those three sites (rows 6/18/27) |
| 58 | OK | rulings riding on host verbs | **host-side `rulings` array** (chain_put / blade_insert / open_item put ONLY; entries by NAME = rulings created): each fresh entry = one `ruling / put` ride-along FOLLOWING the host's primary row (emission-order principle: a reference is never emitted before its referent exists) + a disk-only edge + slot + a twin PLACEMENT row (a fresh entry always GAINS its parent); its WIDE SNAPSHOT rides `historical_rulings` (visit 7 — the post-put image, the same table as a standalone put); an existing entry's `state` / `body` change claims its one O1 row + the post-image (the same table; its state slot carries the ordinal since normalization pass 2, user rulings 2026-12-19; its name + body slots carry the `historical_freeform` ordinals since walk 1, pass 6, user rulings 2026-12-19) |
| 67 | OK | rulings riding on `chain_split` | the split's ruling params (recording per the redesign 2026-12-20): clone (default) = a `ruling / put` in slot order — a twin PLACEMENT row for the new chain (ZERO `historical_reblades` rows); move = a `ruling / move` in param order — ONE `historical_ruling_admin` row (parent = the source chain, extra = the new chain) + a source reorder set ONLY when a ruling left mid-list (driver-anchored; row 55's semantics); stay = zero rows; the split's driver anchors BOTH order snapshots; a split NEVER cascade-kills a ruling |
| 68 | OK | `ruled-at` kind protection | the kind is PROTECTED on the public reblade surface: `reblade_put` / `reblade_delete` with kind `ruled-at` are rejected + deflected `protected_kind` (ruling parentage lives in the ruling verb family and the structural verbs); the kind drops from `reblade_put`'s enum but stays in `reblades_of` / `follow`. The F5-UNIFIED borrowing is RETIRED (recording redesign 2026-12-20): rulings mint ZERO `historical_reblades` rows — parentage records via `historical_ruling_admin` + the twin — so the protection stands unchanged (the public surface never mints ruled-at rows, and the family no longer would either) |
| 69 | OK | `reblade_put` (update) | Create-or-update (ruled + built 2026-12-09): a re-add on an existing triple with a DIFFERENT note updates the live row -> ONE O1-style claim (identity-only row — the intended field=kind, old==new shape) + the family row's POST-IMAGE (the kind ordinal -- `reblade_kind_ordinal` since normalization step 2 --, dst, the new note -- the new value is in-hand on the write, ruled 2026-12-09; since content normalization walk 1, pass 1 the post-image's note rides `historical_freeform` as `note_ordinal`). The note is presence-masked (omit = unchanged, explicit null clears -- open_item's shape); an identical re-add is a true no-op (zero rows, row 20's shape); an ABSENT note leaves the row untouched |

</details>

<details>
<summary><strong>intention</strong> — rows 29–33, 47–50 · all OK (the family is CONFIRMED 2026-12-06; visit 3 + the move extension)</summary>

| # | Review State | Verb/Action | history_ordinal Mint Event |
|---|--------------|-------------|-----------------------|
| 29 | OK | `intention` put | `(sid, name, ∅→name)` — a fresh mint |
| 30 | OK | `intention` put | **O1 on a refining-only update** — no_autolink is the refining variable: the UPDATE stands and the modified row claims exactly ONE event, O1 shape (name old==new, op `intention / put`) — the 2026-12-01 full-bijection ruling (the "none on update, no events" text was the pre-ruling shape; the step was re-aimed to a no_autolink 1→0 flip by the 2026-12-05 orientation excision) |
| 31 | OK | `intention` rename | `(sid, name, old→new)` — the post-image (new name + the traveling flag) rides `historical_intentions` |
| 32 | OK | `intention` detach | `(sid, intention, chain name→∅)` — under the *intention* (the subject-flip ruling 2026-12-06: "the intention is supposed to be the subject in the mapping" — the chain-subject shape was an overlooked artifact of the tool surface's later build; the chain endpoint rides `historical_chain_intention_map`, visit 3) |
| 47 | OK | `intention` attach | `(sid, intention, ∅→chain name)` — under the *intention* (the detach mirror, ruling 2026-12-06); the chain endpoint (`chain_uuid_ordinal`) rides `historical_chain_intention_map`; the idempotent no-op (already a member) mints nothing; the chain_put / chain_split ride-along mints this SAME shape (the hook, 2026-12-06) |
| 48 | OK | `intention` move | one row UNDER THE SOURCE intention, field `intention`, per moved chain (the subject — the membership being popped); the two NON-subject endpoints (`chain_uuid_ordinal` = the mover + `to_intention_uuid_ordinal` = the destination) ride `historical_intention_moves`; a batch of N chains = N rows under ONE `write_id`, `write_rank_ordinal` spanning them (the one-verb ruling's exception — discrete per-chain actions), atomic pass-or-fail; `to` == `from` is a TRUE no-op (`moved: 0`, zero events); a chain NOT under the source deflects `not_found` (one bad chain fails the whole batched call); a chain ALREADY under the destination is a non-blocking dedupe (the move row still mints, no marker) |
| 49 | OK | `intention` move | **family rows** (not `history` rows) — one `historical_intention_moves` row per move row, keyed on the claiming `history_ordinal` (PK + FK), carrying the two non-subject endpoints: `chain_uuid_ordinal` + `to_intention_uuid_ordinal`; the subject (source intention) is derived from the anchor — never repeated; NO `history_refs` mirror (outside the full-bijection subject set) |
| 50 | OK | `intention` move | `(did, name, ∅→name)` — a fresh-destination mint: when the `to_intention` NAME does not resolve, the destination is MINTED via an `intention / put` ride-along emitted BEFORE the move rows (payload rides `historical_intentions`); an unresolvable `to_intention` ID (uuid format) stays `not_found` |
| 33 | OK | `intention` delete | `(sid, name, name→∅)` — exactly ONE forensic row per deleted row (the J6 precedent; the 2026-12-01 full-bijection ruling closed the step-27 violator in this shape); the `not_empty` gate rejects while member chains exist — emptiness established by prior detaches, never asserted; the visit-3 spin-out mints NO family row (the visit-2 precedent — replay re-fires delete by uuid off the anchor) |

</details>

<details>
<summary><strong>open_item</strong> — rows 23–28 · reviewed live on `review-openitem` 2026-11-30 (5 OK, 1 NULL ISSUE) + visit-2 spin-out built 2026-12-05 · normalization pass 1 (user rulings 2026-12-19): the family snapshot's state slot is now `open_item_state_ordinal` (FK onto the sidecar's seeded register `historical_open_item_states`) — a new storage layer on the CONFIRMED family · content normalization walk 1, pass 5 (user rulings 2026-12-19): the family snapshot's nine content columns (EXCEPT state) are now `*_ordinal` riding `historical_freeform` as verb-aware ordinals (the STRICT+ANY register; NULL stays NULL, NO clear-tracking) — the complete-snapshot substance stands, only its storage changed; the view `vHistorical_open_items` denormalizes back; row states stay (the confirmation governs; the normalization is not a re-review)</summary>

| # | Review State | Verb/Action | history_ordinal Mint Event |
|---|--------------|-------------|-----------------------|
| 23 | OK | `open_item` put | `(oid, name, ∅→name)` — a mint: exactly ONE row event per minted row, whatever the optional fields carry (per-row ruling 2026-11-30; implemented + test-pinned `RowGrainPermutation`) — observed live on `review-openitem` (rows 3, 9) |
| 24 | OK | `open_item` put | `(oid, name, old→new)` — a rename (id-addressed put with a differing name); still exactly one row event — observed live on `review-openitem` (row 4) |
| 25 | NULL ISSUE | `open_item` put | `(oid, name, name→name)` — a non-rename update (any number of fields changing, incl. explicit-null clears): one row event (identity-only; the intended shape claimed the identity field, old == new — the value slots are gone); the row event itself observed live on `review-openitem` (rows 5–7). **NULL ISSUE (live review 2026-11-30):** the explicit-null-clear branch could not be exercised through the live tool — a JSON `null` sent for `text` arrived as the string `"null"`, which was STORED as the literal string (a value change), not cleared to NULL; the interface null-collapse, not Qatena — see the PENDING null-collapse investigation item (a `"NULL"` sentinel is the candidate accommodation) |
| 26 | OK | `open_item` put | **none** — a no-op put (all supplied values equal the stored values) is a zero-event write — observed live on `review-openitem` (two data points: the exact re-issue and the accidental string-equal re-issue; `updated` unbumped, write_id minted-but-unrecorded) |
| 28 | OK | `open_item` put | **aggregate** — per-row ruling: one `history_ordinal` per modified `open_items` row; the P3 per-field fan-out (state rows, per-supplied-column rows, decimal-string normalization) is REMOVED — per-field deltas are phase-2 side-table material; open_item is excluded from batching, so the combinatorial surface is finite: the full 2^10 optional-field permutation + a one-field-at-a-time walk are test-pinned (`tests/test_open_item.py::RowGrainPermutation`); phase-1 data loss accepted per ruling — the live walk on `review-openitem` (12 write requests: 7 row-modifying, 7 `history_id`s for the items, 2 no-ops, 3 deflected rejections) matches the grain exactly |
| 27 | OK | `open_item` delete | `(oid, name, name→∅)` — exactly ONE forensic event per deleted row — observed live on `review-openitem` (rows 8, 10: by id and by name); the absent-target re-delete minted nothing and was deflected |

</details>

<details>
<summary><strong>vambrace</strong> — rows 35–42, 64–65 (equip / acquire / saga) · all OK except row 37's PITFALL (reviewed live 2026-11-30; visit-1 spin-out built + confirmed 2026-12-05)</summary>

| # | Review State | Verb/Action | history_ordinal Mint Event |
|---|--------------|-------------|-----------------------|
| 35 | OK | `equip` | `(key, birth, ∅, ∅)` — event 1, `op` = `equip` — observed live on `01a22b5c` |
| 36 | OK | `equip` | `(key, saga, ∅→saga)` — if a saga was supplied; `op` = `saga` — observed live on `01a22b99` |
| 37 | PITFALL | `equip` | `(sid, name, ∅→name)` — per seeded stratum. The `seed` parameter is GONE (Finding 3b) — no stratum events in the current code; the tuple shape was confirmed live on `01a22b99` before the removal. **Pitfall for the future server-default stratum seeding: the op must be `intention`, not the request-level `equip`** — these rows are intention creations and each row carries its own event identity (the same principle under which the saga row keeps `op='saga'`) |
| 38 | OK | `equip` | **aggregate** — + a genesis row (`kind='equip'`, points at event 1); the genesis row is not a history row; `no_autolink=1` is stored but mints nothing — observed live on `01a22b99` |
| 39 | OK | `acquire` | `(key, birth, ∅, ∅)` — `op` = `acquire` — observed live on `01a22b7b` |
| 40 | OK | `acquire` | **aggregate** — + a genesis row (`kind='acquire'`, detail = the mythos source path); **no per-entity import rows** (the source's timeline is provenance, not truth) — observed live on `01a22b7b`; design rationale: Ruling 2 |
| 41 | OK | `saga` | `(key, saga, old→new)` — `op` = `saga`, when the label changes the stored value (∅→name on first set, name→name′ on change) — both shapes observed live on `01a22b5c`. **Ruling 1, implemented:** the `name→∅` clear event is out of the event map — a saga can never be cleared |
| 42 | OK | `saga` | **none — no write_id at all** — `label: ""` / `label: null` / non-string are rejected (`validation_failed`, standard error envelope) BEFORE the connection: no write, no deflection, no rows. **Ruling 1, implemented:** a saga, once set, can never be cleared to ∅ — the clear path is gone from the mechanism |
| 64 | OK | `saga` | **none** — set-identical (`label` == the current stored value): a checked ZERO-EVENT write — the write_id is minted-but-unrecorded and returned (J7); single-field check, no rejection (Ruling 1's settled shape) |
| 65 | OK | `saga` | **not a write at all** — `label` OMITTED: the read path (no write_id minted, no rows) — omission = no-change, contrasted with the explicit-null rejection above |

</details>

<details>
<summary><strong>misc</strong> — rows 22, 34 (the batch aggregate + the deflected-write clear)</summary>

| # | Review State | Verb/Action | history_ordinal Mint Event |
|---|--------------|-------------|-----------------------|
| 22 | PENDING | `batch` | **aggregate** — one `write_id` for the request; per op, the events of its verb with `op` = the op's verb; only the 10 chain/blade/reblade ops admitted (`_BATCH_OPS`) |
| 34 | PENDING | `deflected_write` clear | **none** — write_id minted-but-unrecorded; deflection sits off the axis |

</details>

## Row-numbering note (2026-12-06)

Rows are append-only identifiers — numbers are never reused; the per-family sections
above are presentation only, every row keeps its original number, and within each family
the physical rows are grouped by op (verb/action), ops in tool-enum order. Gaps: **43–46 DELETED**
(`register_autoexport` / `deregister_autoexport` — EMPTY writes, out of history tracking by
ruling 2026-12-04; out of scope for this table, user worded); **51 / 53 DELETED** — their
content folded into rows 1 / 2 / 5 (the visit-4 description belongs with the verb rows;
the stamp-emphasis framing dropped per the user's guidance that this doc reflects the
old system's intended values, not the interim stamps).

## Zero-event writes (write_id minted + returned, no rows)

*Current behavior:*

- positionally-identical same-chain `blade_move` (the J1 true no-op — cross-chain travel
  claims the `chain` row and a same-chain different-position move claims its O1,
  2026-12-01)
- duplicate `reblade_put`
- `ruling` move onto the current parent
- `ruling` detach of a non-live parent (a no-op pop — no row, no admin row, no error)
- `ruling` put re-supplying only already-held parents with no body change (gained-only
  placements; zero rows)
- no-op `open_item`/`chain_put`/`intention` put or identical-text `blade_edit` (a
  refining-only intention put claims its O1 row — the full-bijection ruling, 2026-12-01;
  only the true no-op lands here)
- `intention` move to == from (the J1 shape, response `moved: 0`)
- `saga` set-identical
- `register_autoexport` / `deregister_autoexport` (EMPTY writes — out of history tracking
  entirely by ruling 2026-12-04; any call, not merely same-path)
- `deflected_write` clear

Ruling 1, implemented: `saga` ∅-clear is out of the mechanism (rejected, not a write).
The general question — should *any* row-less write return a write_id at all? — is OPEN,
not ruled.

## No write_id, no rows

All reads (`get`, `list`, `search`, `reblades_of`, `follow`, `history`) · `inventory`,
`furnish`, `waylay`, `recover`, `dismantle` · internal sig-gated re-export · the
deflection-cache insert on a failed write.

## Rulings (2026-11-30 review)

1. **Saga can never be cleared.** A saga may start NULL and may be changed, but once set
   it can NEVER be cleared to an empty string or NULL. `label: ""` is not a member of
   the label vocabulary (omitted = no-change; non-empty name = set/change) and must be
   rejected (`validation_failed`). Design intent: a saga existing AT ALL implies a human
   in the loop who cared to set it — the saga exists to keep the file findable; clearing
   it would strand the file under a raw UUID. Consequences: the clear path is removed
   (`_call_saga` / `_saga_tx`); the `name→∅` saga event leaves the event map (row 41);
   saga timeline events are ∅→name (first set) and name→name′ (change) only. Observed
   live: the current build accepted `""` as a clear and, on an unset saga, returned a
   dangling write_id present in neither file. Resolved: (a) error = the standard tool
   error envelope, code `validation_failed` (as the other such rejections); (b)
   set-identical (`label` == the current stored value) = checked, no-op success
   (zero-event write — a single field to check, no rejection).
   NOTE: the intermediate generalization (no row → no write_id for ALL verbs) was
   over-read; it is RE-OPENED as a standing question, not a ruling.
   Implemented 2026-11-30: the clear branch and the `name→∅` event are gone
   (`_call_saga` / `_saga_tx`); `label: ""` / `null` / non-string reject with
   `validation_failed`; set-identical stays a checked no-op.

2. **An acquired lineage starts with only its birth row.** The export already exists and
   the import itself is a new timeline: nothing has changed in the acquired vambrace, so
   there is nothing to record — no per-entity rows, and no saga row even when a saga is
   set (contrast equip, where a supplied saga rides the birth write as a second event;
   the asymmetry is intended). Subsequent rows in the acquired lineage read their
   old_val from the imported state. (2026-11-30, live review of `01a22b7b`.)

## Findings worth an eye as we go

1. **Cascade reblade deletion mints no events** — `chain_delete`, `blade_delete`,
   `open_item` delete, merge dedupe, and merge *retarget* all remove/rewrite reblade rows
   silently, while explicit `reblade_put`/`remove`/autolink do mint. Asymmetric.
   **RESOLVED BY RULING (2026-12-01 18:11 + one-verb 2026-12-02): the asymmetry is by
   design** — cascades ride on the verb: verb-inherent consequences are
   modified-but-unclaimed and re-derived on replay by re-firing the verb (rewinds cut at
   write_id boundaries); only DISCRETE user-requestable actions mint (explicit
   reblade_put/remove; the deliberate detach/attach/move verbs). Rows 6/21/57.
2. **`intention` delete has no forensic row**, unlike `chain_delete` (name→∅),
   `blade_delete` (text→∅), `open_item` delete (all columns→∅).
   **RESOLVED (2026-12-01 fix; the step-27 violator of the full-bijection ruling):**
   intention delete now mints exactly ONE forensic row `(sid, name, name→∅)` — the J6
   precedent; row 33.
3. **Op mix within the birth write — RESOLVED by design (user, 2026-11-30).** The saga
   event keeping `op='saga'` inside an `equip` request is correct: each row carries its
   own event identity. The user's confirmation extended it: the seeded stratum rows are
   intention creations and must carry `op='intention'` — the `seed` parameter is now
   gone (Finding 3b), so the pitfall is recorded on row 37 for the future default
   seeding.

3. **Stratum seeding is server default behavior, not a request parameter.** The `seed`
   parameter on equip was a mangling: equip should prefill the intention layer with a
   handful of pre-defined common creative terms (e.g. "Locations", "Characters"), each
   `no_autolink=1` — so user content never auto-links to the backbone groupings; this is
   how the dedicated `terms` space was dropped developmentally. `seed` is REMOVED
   (implemented 2026-11-30: tool schema, `_seed_strata`, the seed events, and the tests);
   the constant default-set minting is the follow-up — row 37's pitfall stands (stratum
   rows carry `op='intention'`). Default term list, PROVISIONAL until then:
   "Locations", "Characters", "Plot", "Themes", "Notes".
4. **`acquire`'s imported entities appear on the timeline only via the birth row** (the P3
   per-entity map was superseded by the locked shape — confirming that's the intended
   reading).
5. **`open_item` event fields use storage column names** (`freeform_current`, …) with
   int→decimal-string normalization. **SUPERSEDED (visit 2, 2026-12-05):** the history
   row claims only `name` (the O1 identity shape); the ten content columns (under their
   storage names) ride `historical_open_items` as the complete post-put snapshot; the
   value slots themselves were DROPPED 2026-12-20 (Phase-3 condensation — the `history`
   row is identity-only; DONE, not pending). **ANNOTATED (normalization pass 1, user rulings 2026-12-19):** the state slot of the family tuple rides `open_item_state_ordinal` (FK onto the sidecar's own seeded register `historical_open_item_states`) — the ordinal, not the value string; the resolver is `_open_item_state_ordinal`.