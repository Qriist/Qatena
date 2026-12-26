"""The ruling verb's full surface (ruled 2026-12-03).

put = upsert by name (parents = a non-empty UUID array resolving to a
chain / blade / open item / INTENTION -- user ruling 2026-12-18 --,
deduped silently); fresh = ONE primary row; a row-changing update (a
content column OR a gained parent) = ONE O1 row (name old == new); a
no-op = ZERO rows; the parent edges are DISK-ONLY ruled-at reblades
(unclaimed: replay re-fires the put). move = the 1:1 parentage transfer
(EXACTLY one live parent; ONE row; a move onto the current parent is a
true no-op). detach = pops the listed parents WITHOUT destruction (ONE
history row per detach call -- the 2026-12-20 recording redesign moved
the per-parent fan-out into the historical_ruling_admin rows; a non-
live listed parent is a no-op pop); the ORPHAN RESCUE (server constant `Orphaned Qatena
Rulings` -- the pen is an INTENTION row seeded no_autolink=1, user
ruling 2026-12-18, born only on the first-ever orphanage; the rescue
row mints ONLY on an actual parent-gain -- an already-live pen keeps
its edge + slot; the pen is the last word: a detach listing the pen
while the rescue fires excludes the pen from the effective detach set);
popping the pen as the SOLE live parent is REFUSED (not_empty,
deflected).
delete = DEFAULT REJECTS not_empty returning ALL live parent UUIDs;
force1 succeeds iff EXACTLY one (ONE forensic row - the sole death gate).

The fourth ordering axis: ruling_order (main) + historical_ruling_order
(sidecar) per the 2026-12-20 recording redesign
(scratch/RULING_RECORDING_SPEC.md): the twin carries TWO styles --
(a) put PLACEMENT rows (one per SUPPLIED parent: the ruling's slot
under it, anchored on the put's own row) and (b) move/detach REORDER
SETS (the departing parent's new full gapless list, ONLY for a
reordered departure -- the shift gate: a tail departure changes no
remaining positions; phase 4: the verb-level aggregate rides the op
token -- `simple` / `reordered`). The transfers themselves log into historical_ruling_admin
(move = 1 row: parent=moved-from, extra=moved-to; detach = N rows, one
per popped parent, extra NULL). The cascade
trigger set is EXACTLY the three delete verbs (chain_delete /
blade_delete / open_item delete), reporting killed_rulings (uuid + name)
at all three response sites. The reblade closure rejects kind ruled-at
on the public reblade surface (protected_kind, deflected; a batch rolls
back + deflections). The host-side `rulings` array lives on chain_put /
blade_insert / open_item put (ride-alongs FOLLOW the host's primary).

Phase 3 condensation: the sidecar history rows are IDENTITY-ONLY
(op + subject; the value-slot stamps are gone). The RECORDING REDESIGN (ruled 2026-12-20,
scratch/RULING_RECORDING_SPEC.md) supersedes the visit-7 F5-UNIFIED
borrowing of historical_reblades -- the ruling family mints ZERO
rows there now: `ruling / put` rides the wide-snapshot
`historical_rulings` (ruling_name / state / ruling_body -- the
open_item precedent) ONLY when the body is involved (a fresh mint
always; a content change); a parents-only put sets NO family row (its
face rides the twin placement rows). `ruling / move|reordered`
+ `ruling / detach / simple|reordered` mint ZERO family rows -- the
transfers log into
`historical_ruling_admin` + the twin reorder sets. `ruling / delete /
simple|reordered` mints ZERO family rows (the visit-2 precedent).
"""
import os

from qatena import db, schema, server
from qatena.verbs import ORPHAN_PEN
from qatena.uuid7 import new_uuid7
from helpers import QatenaTestCase, UUID7_RE


def _rows_for_wid(testcase, wid):
    """A request's sidecar rows as (op, subject_uuid) in emission
    order -- history is IDENTITY-ONLY (Phase 3 condensation)."""
    return [tuple(r[3:5]) for r in testcase.sidecar_history_rows()
            if r[1] == wid]


def _anchor(testcase, pre, uuid, op):
    """The history_ordinal of the FIRST row of (subject_uuid, op)
    minted after the pre-call capture ``pre`` (ruled 2026-12-05:
    row-level sidecar lookups anchor on the event ordinal, never
    write_id -- the dense sequence makes the pre-call max the lower
    bound). The anchor is a per-call row: a subject can carry the same
    op row in several calls."""
    for r in testcase.sidecar_history_rows():
        if r[0] > pre and r[4] == uuid and r[3] == op:
            return r[0]
    testcase.fail(f"no ({op}) row for {uuid} after "
                  f"history_ordinal {pre}")


def _hids_for_op(testcase, wid, op):
    """The history_ordinal(s) of a request's row(s) carrying the given
    op token, in emission order -- the anchors for the family-row
    lookups (the row-level anchor discipline, ruled 2026-12-05: family
    rows are read via their claiming row's ordinal)."""
    return [r[0] for r in testcase.sidecar_history_rows()
            if r[1] == wid and r[3] == op]


def _ruling_family(testcase, hids):
    """The historical_rulings family rows anchored on the given
    history_ordinals (visit 7 wide snapshot): [(hid, name, state, body)]
    per anchor, in the hids' order."""
    rows = []
    for hid in hids:
        fam = testcase.ruling_family_rows(hid)
        assert len(fam) == 1, f"expected one family row on {hid}, got {fam}"
        rows.append(fam[0])
    return rows


class RulingPut(QatenaTestCase):
    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def _chain(self, name):
        return self.verb("chain_put", name=name)["chain_id"]

    def test_mint_fresh_two_parents(self):
        c1, c2 = self._chain("Alpha"), self._chain("Beta")
        before = self.log_count()
        pre = self.max_history_id()
        res = self.verb("ruling", action="put", name="First Rule",
                        state="retracted", body="the body",
                        parents=[c1, c2])
        rid = res["ruling_id"]
        self.assertTrue(UUID7_RE.match(rid))
        self.assertIs(res["created"], True)  # name-addressed marker
        self.assertEqual(res["state"], "retracted")
        self.assertEqual(res["body"], "the body")
        self.assertEqual(res["parents"], [c1, c2])
        # ONE primary row -- a first appearance is a change; stamped
        # (visit 7): the content payload rides historical_rulings
        self.assertEqual(self.log_count(), before + 1)
        self.assertEqual(
            self.sidecar_rev_rows(rid),
            [("ruling / put / full", rid)])
        wid = res["write_id"]
        anchor = _anchor(self, pre, rid, "ruling / put / full")
        self.assertEqual(
            self.history_ref_rows(wid),
            [(anchor, wid, 1, rid)])
        # the wide snapshot (the open_item precedent): the COMPLETE
        # POST-PUT image, double-anchored on the write_id
        self.assertEqual(
            self.ruling_family_rows(anchor),
            [(anchor, "First Rule", "retracted", "the body")])
        self.assertEqual(self.ruling_family_write_ids(anchor), [wid])
        # the parent slots + the disk-only edges
        self.assertEqual(self.ruling_slots(c1), [rid])
        self.assertEqual(self.ruling_slots(c2), [rid])
        self.assertEqual(
            self.pkeys(src_uuid=c1, dst_uuid=rid, kind="ruled-at"),
            {(c1, rid, "ruled-at")})
        # the parentage face (user ruling 2026-12-26): ONE admin row per
        # GAINED parent (extra NULL), anchored on the put's own row
        self.assertEqual(
            self.ruling_admin_rows(write_id=wid),
            [(anchor, wid, c1, None), (anchor, wid, c2, None)])

    def test_mint_defaults(self):
        c1 = self._chain("Alpha")
        res = self.verb("ruling", action="put", name="Rule", parents=[c1])
        self.assertEqual(res["state"], "active")  # default on mint only
        self.assertIs(res.get("body"), None)     # _bare renders all columns

    def test_id_addressed_update_no_created_marker(self):
        c1 = self._chain("Alpha")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        # parents is REQUIRED on every put (a free-floating ruling cannot
        # exist) -- re-list the unchanged parentage
        res = self.verb("ruling", action="put", ruling_id=rid, body="x",
                        parents=[c1])
        # no `created` MARKER on the id path: the record's created column
        # renders as an ISO timestamp (the bool marker is name-path only)
        self.assertIsInstance(res["created"], str)
        self.assertEqual(res["body"], "x")
        self.assertEqual(res["parents"], [c1])

    def test_id_name_mismatch_rejected(self):
        c1 = self._chain("Alpha")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        self.expect_error("validation_failed", "ruling", action="put",
                          ruling_id=rid, name="Different", parents=[c1])

    def test_update_state_mints_one_o1_row(self):
        c1 = self._chain("Alpha")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        before = self.log_count()
        self.verb("ruling", action="put", name="Rule", state="final",
                  parents=[c1])
        self.assertEqual(self.log_count(), before + 1)
        # stamped (visit 7); the family row carries the POST-IMAGE
        # (the new-value-only convention: state 'final' rides the row)
        self.assertEqual(
            self.sidecar_rev_rows(rid)[-1],
            ("ruling / put / body", rid))
        anchor = self.sidecar_history_rows(rid)[-1][0]
        self.assertEqual(
            self.ruling_family_rows(anchor),
            [(anchor, "Rule", "final", None)])

    def test_noop_put_zero_rows(self):
        c1 = self._chain("Alpha")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        before = self.log_count()
        res = self.verb("ruling", action="put", name="Rule",
                        state="active", parents=[c1])
        self.assertEqual(self.log_count(), before)  # deduped parent: no gain
        self.assertEqual(res["parents"], [c1])
        self.assertFalse(self.ruling_admin_rows(
            write_id=res["write_id"]))

    def test_gained_parent_mints_one_o1_row(self):
        c1, c2 = self._chain("Alpha"), self._chain("Beta")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        before = self.log_count()
        pre = self.max_history_id()
        res = self.verb("ruling", action="put", name="Rule",
                        parents=[c1, c2])
        # parentage IS a row change: the O1 row (stamped, visit 7).
        # The redesign (2026-12-20): a parents-only O1 sets NO
        # historical_rulings row (the body is untouched) -- the
        # parentage face rides the ADMIN log (user ruling 2026-12-26):
        # ONE row per GAINED parent (c2 only -- c1 already held)
        self.assertEqual(self.log_count(), before + 1)
        self.assertEqual(
            self.sidecar_rev_rows(rid)[-1],
            ("ruling / put / parent", rid))
        self.assertEqual(res["parents"], [c1, c2])
        self.assertEqual(self.ruling_slots(c2), [rid])
        anchor = _anchor(self, pre, rid, "ruling / put / parent")
        self.assertEqual(self.ruling_family_rows(anchor), [])
        self.assertEqual(self.ruling_family_write_ids(anchor), [])
        self.assertEqual(
            self.ruling_admin_rows(write_id=res["write_id"]),
            [(anchor, res["write_id"], c2, None)])

    def test_call_shape_matrix_qualified_tokens(self):
        # op-qualifier phase 1 (ruled 2026-12-24; mapping restated by
        # the user's SHAPE ruling the same day): every ruling/put call
        # shape records exactly one qualified token -- the token IS the
        # recording footprint: FULL = content + parentage (history +
        # family + admin: a fresh mint -- parents REQUIRED -- AND a
        # BOTH call); BODY = content only; PARENT = parentage-gain
        # only. Family presence follows the content: the content
        # shapes claim ONE historical_rulings row; a parents-only put
        # claims NONE (its face rides the admin log -- user ruling
        # 2026-12-26).
        c1, c2 = self._chain("Alpha"), self._chain("Beta")
        # (1) fresh mint -> full + the family row
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        self.assertEqual(self.sidecar_rev_rows(rid)[-1],
                         ("ruling / put / full", rid))
        hid = self.sidecar_history_rows(rid)[-1][0]
        self.assertEqual(self.ruling_family_rows(hid),
                         [(hid, "Rule", "active", None)])
        # (2) content change -> body + the family row
        self.verb("ruling", action="put", name="Rule", body="b",
                  parents=[c1])
        self.assertEqual(self.sidecar_rev_rows(rid)[-1],
                         ("ruling / put / body", rid))
        hid = self.sidecar_history_rows(rid)[-1][0]
        self.assertEqual(self.ruling_family_rows(hid),
                         [(hid, "Rule", "active", "b")])
        # (3) parents-only gain -> parent + NO family row
        self.verb("ruling", action="put", name="Rule", parents=[c1, c2])
        self.assertEqual(self.sidecar_rev_rows(rid)[-1],
                         ("ruling / put / parent", rid))
        hid = self.sidecar_history_rows(rid)[-1][0]
        self.assertEqual(self.ruling_family_rows(hid), [])
        # (4) BOTH (content + parent-gain) -> FULL + the family row
        # (footprint = history + family + admin -- the same shape as
        # the fresh mint; the shape rule maps identical footprints to
        # one token)
        c3 = self._chain("Gamma")
        self.verb("ruling", action="put", name="Rule", body="b2",
                  parents=[c1, c2, c3])
        self.assertEqual(self.sidecar_rev_rows(rid)[-1],
                         ("ruling / put / full", rid))
        hid = self.sidecar_history_rows(rid)[-1][0]
        self.assertEqual(self.ruling_family_rows(hid),
                         [(hid, "Rule", "active", "b2")])
        # the parentage face rides the admin log regardless: c3's
        # gained-parent row anchors on the BOTH call's own row
        self.assertEqual(
            self.ruling_admin_rows(history_id=hid),
            [(hid, self.ruling_family_write_ids(hid)[0], c3, None)])

    def test_parents_missing_rejected(self):
        self.expect_error("validation_failed", "ruling", action="put",
                          name="Rule")
        self.expect_error("validation_failed", "ruling", action="put",
                          name="Rule", parents=[])

    def test_update_without_parents_allowed(self):
        # ruled 2026-12-04: parents is fresh-only blocked -- a found
        # ruling already has at least one parent established
        c1 = self._chain("Alpha")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        before = self.log_count()
        res = self.verb("ruling", action="put", ruling_id=rid, state="final")
        # content-only update: one O1 row, parentage untouched
        self.assertEqual(self.log_count(), before + 1)
        self.assertEqual(res["parents"], [c1])
        # unchanged, no parents: a pure no-op (zero rows)
        before = self.log_count()
        res = self.verb("ruling", action="put", ruling_id=rid, state="final")
        self.assertEqual(self.log_count(), before)
        self.assertEqual(res["parents"], [c1])

    def test_parents_non_uuid_rejected(self):
        self.expect_error("validation_failed", "ruling", action="put",
                          name="Rule", parents=["not-a-uuid"])

    def test_parents_unresolvable_not_found(self):
        self.expect_error("not_found", "ruling", action="put",
                          name="Rule", parents=[new_uuid7()])

    def test_ruling_is_not_a_valid_parent(self):
        c1 = self._chain("Alpha")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        self.expect_error("not_found", "ruling", action="put",
                          name="Nested", parents=[rid])

    def test_parents_dedupe_silently(self):
        c1, c2 = self._chain("Alpha"), self._chain("Beta")
        res = self.verb("ruling", action="put", name="Rule",
                        parents=[c1, c1, c2])
        self.assertEqual(res["parents"], [c1, c2])

    def test_state_unknown_rejected(self):
        c1 = self._chain("Alpha")
        self.expect_error("validation_failed", "ruling", action="put",
                          name="Rule", state="not_a_state", parents=[c1])

    def test_neither_id_nor_name_rejected(self):
        self.expect_error("validation_failed", "ruling", action="put",
                          parents=[self._chain("Alpha")])


class RulingMove(QatenaTestCase):
    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def _chain(self, name):
        return self.verb("chain_put", name=name)["chain_id"]

    def test_move_1to1(self):
        c1, c2 = self._chain("Alpha"), self._chain("Beta")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        pre_updated = self.conn.execute(
            "SELECT updated FROM rulings WHERE ruling_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (rid,)).fetchone()["updated"]
        before = self.log_count()
        pre = self.max_history_id()
        res = self.verb("ruling", action="move", ruling_id=rid, to_parent=c2)
        self.assertEqual(self.log_count(), before + 1)
        # stamped (visit 7); the transfer logs ONE admin row (the
        # 2026-12-20 redesign): parent = the moved-from, extra = the
        # moved-to. Phase 4: a SOLE parent's list is the ruling alone
        # -> tail departure -> the token is `ruling / move`
        # and the admin row carries no flag (per-parent variance lives
        # in the reorder-set presence)
        self.assertEqual(
            self.sidecar_rev_rows(rid)[-1],
            ("ruling / move", rid))
        self.assertEqual(res["parents"], [c2])
        self.assertEqual(self.ruling_parents(rid), [c2])
        wid = res["write_id"]
        anchor = _anchor(self, pre, rid, "ruling / move")
        self.assertEqual(
            self.ruling_admin_rows(history_id=anchor),
            [(anchor, wid, c1, c2)])
        # the twin: a tail departure gaps nothing (no reorder set) and
        # the moved-to parent is always a tail append (never reorders)
        # -- ZERO twin rows for this move
        self.assertEqual(
            self.ruling_order_snapshot_rows(write_id=wid), [])
        # the rulings row is UNMODIFIED (parentage is not content)
        post_updated = self.conn.execute(
            "SELECT updated FROM rulings WHERE ruling_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (rid,)).fetchone()["updated"]
        self.assertEqual(pre_updated, post_updated)

    def test_move_by_name(self):
        c1, c2 = self._chain("Alpha"), self._chain("Beta")
        self.verb("ruling", action="put", name="Rule", parents=[c1])
        res = self.verb("ruling", action="move", name="Rule", to_parent=c2)
        self.assertEqual(res["parents"], [c2])

    def test_move_multi_parent_refused(self):
        c1, c2, c3 = (self._chain(n) for n in ("A", "B", "C"))
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1, c2])["ruling_id"]
        e = self.expect_error("validation_failed", "ruling",
                              action="move", ruling_id=rid, to_parent=c3)
        self.assertIn("exactly one", e.message)
        self.assertEqual(self.ruling_parents(rid), [c1, c2])

    def test_move_same_parent_true_noop(self):
        c1 = self._chain("Alpha")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        before = self.log_count()
        res = self.verb("ruling", action="move", ruling_id=rid, to_parent=c1)
        self.assertEqual(self.log_count(), before)  # zero rows
        self.assertEqual(res["parents"], [c1])
        self.assertFalse(self.ruling_order_snapshot_rows(
            write_id=res["write_id"]))

    def test_move_unresolvable_to_parent_not_found(self):
        c1 = self._chain("Alpha")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        self.expect_error("not_found", "ruling", action="move",
                          ruling_id=rid, to_parent=new_uuid7())

    def test_missing_to_parent_rejected(self):
        c1 = self._chain("Alpha")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        self.expect_error("validation_failed", "ruling",
                          action="move", ruling_id=rid)


class RulingDetach(QatenaTestCase):
    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def _chain(self, name):
        return self.verb("chain_put", name=name)["chain_id"]

    def test_bulk_param_order(self):
        c1, c2, c3, c5 = (self._chain(n) for n in ("A", "B", "C", "D"))
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1, c2, c3])["ruling_id"]
        # c5 is listed but not a live parent: a no-op pop (no row)
        res = self.verb("ruling", action="detach", ruling_id=rid,
                        parents=[c1, c5, c2])
        # the 2026-12-20 redesign: ONE history row per detach CALL (the
        # per-parent fan-out lives in the admin rows, not the history
        # rows) -- c5's no-op pop contributes nothing
        self.assertEqual(len(_rows_for_wid(self, res["write_id"])), 1)
        rows = [r for r in self.sidecar_history_rows(rid)
                if r[3] == "ruling / detach / simple"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[-1][3:5],
                         ("ruling / detach / simple", rid))
        # the admin rows carry the fan-out: ONE per popped parent,
        # PARAM order (c1 precedes c2), extra NULL. Phase 4: each
        # parent's list is the ruling alone -> tail departures -> the
        # token is `simple` and the rows carry no flag
        self.assertEqual(
            self.ruling_admin_rows(write_id=res["write_id"]),
            [(rows[-1][0], res["write_id"], c1, None),
             (rows[-1][0], res["write_id"], c2, None)])
        # no reorder sets: tail departures gap nothing
        self.assertEqual(
            self.ruling_order_snapshot_rows(write_id=res["write_id"]), [])
        self.assertEqual(res["parents"], [c3])
        self.assertNotIn("orphaned", res)
        self.assertEqual(self.ruling_slots(c1), [])
        self.assertEqual(self.ruling_slots(c2), [])

    def test_noop_all_nonlive(self):
        c1, c5 = self._chain("A"), self._chain("D")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        before = self.log_count()
        res = self.verb("ruling", action="detach", ruling_id=rid, parents=[c5])
        self.assertEqual(self.log_count(), before)  # true no-op
        self.assertEqual(res["parents"], [c1])
        self.assertNotIn("orphaned", res)

    def test_detach_leaving_parents_no_rescue(self):
        c1, c2 = self._chain("A"), self._chain("B")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1, c2])["ruling_id"]
        before = self.log_count()
        res = self.verb("ruling", action="detach", ruling_id=rid, parents=[c1])
        self.assertEqual(self.log_count(), before + 1)
        self.assertEqual(res["parents"], [c2])
        self.assertNotIn("orphaned", res)
        self.assertEqual(
            self.intention_ids(ORPHAN_PEN), [])  # the pen was never born

    def test_orphan_rescue_fresh_pen(self):
        c1 = self._chain("A")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        pre = self.max_history_id()
        res = self.verb("ruling", action="detach", ruling_id=rid, parents=[c1])
        # THREE rows: the pen's birth (first-ever orphanage), the rescue
        # row (the clone row's exact shape), the detach row
        wid = res["write_id"]
        rows = _rows_for_wid(self, wid)
        self.assertEqual(len(rows), 3)
        pen = self.intention_ids(ORPHAN_PEN)
        self.assertEqual(len(pen), 1)
        pen = pen[0]
        # the pen birth rides the INTENTION family (user ruling
        # 2026-12-18: the pen is a intentions row, not a chain):
        # op intention / put -- a COMPLETE-stamped token (the intention
        # family is confirmed); its name + no_autolink ride
        # historical_intentions, NOT the chain-header family
        self.assertEqual(rows, [
            ("intention / put", pen),
            ("ruling / put / parent", rid),
            ("ruling / detach / simple", rid)])
        # the redesign (2026-12-20, revised by user ruling 2026-12-26):
        # the rescue is a PREEMPTIVE put -- its parentage face is the
        # pen GAINED-PARENT admin row anchored on the put's OWN row;
        # the detach logs ONE admin row (parent = the popped parent,
        # extra NULL; c1's list is the ruling alone -> tail -> the
        # token is `simple`, no flag on the row). ZERO
        # historical_reblades rows (the family is
        # retired from the unified table)
        rescue_hid = _hids_for_op(self, wid, "ruling / put / parent")[0]
        detach_hid = _hids_for_op(self, wid, "ruling / detach / simple")[0]
        self.assertEqual(
            self.ruling_admin_rows(history_id=rescue_hid),
            [(rescue_hid, wid, pen, None)])
        self.assertEqual(
            self.ruling_admin_rows(history_id=detach_hid),
            [(detach_hid, wid, c1, None)])
        self.assertEqual(self.reblade_family_rows(rescue_hid), [])
        self.assertEqual(self.reblade_family_rows(detach_hid), [])
        # the family payload: (name, no_autolink=1) anchored on the
        # birth row's history_ordinal, double-anchored on the write_id (the
        # row's value slots carry the stamp -- the anchor matches on it)
        anchor = _anchor(self, pre, pen, "intention / put")
        self.assertEqual(
            self.intention_family_rows(anchor), [(anchor, ORPHAN_PEN, 1)])
        self.assertEqual(self.intention_family_write_ids(anchor), [wid])
        # NO chain-side trace anywhere: no chains row, no
        # historical_chains row
        self.assertEqual(self.chain_ids(ORPHAN_PEN), [])
        self.assertNotIn(ORPHAN_PEN,
                         [r[1] for r in self.chain_header_family_rows()])
        # the pen row itself: seeded no_autolink=1 (the backbone pattern)
        self.assertEqual(self.section_no_autolink(ORPHAN_PEN), 1)
        self.assertEqual(res["parents"], [pen])
        self.assertEqual(res["orphaned"], ORPHAN_PEN)
        # the pen's slot; the emptied parent is a tail departure (no
        # reorder set); the write's admin rows: the PREEMPTIVE PUT's
        # gained-parent row (on its own anchor) + the detach's
        # popped-parent row (put mints first -- rowid order)
        self.assertEqual(self.ruling_slots(pen), [rid])
        self.assertEqual(self.ruling_slots(c1), [])
        self.assertEqual(
            self.ruling_admin_rows(write_id=wid),
            [(rescue_hid, wid, pen, None),
             (detach_hid, wid, c1, None)])

    def test_orphan_rescue_existing_pen(self):
        c1, c2 = self._chain("A"), self._chain("B")
        r1 = self.verb("ruling", action="put", name="One",
                       parents=[c1])["ruling_id"]
        self.verb("ruling", action="detach", ruling_id=r1, parents=[c1])
        pen = self.intention_ids(ORPHAN_PEN)[0]
        r2 = self.verb("ruling", action="put", name="Two",
                       parents=[c2])["ruling_id"]
        pre = self.max_history_id()
        res = self.verb("ruling", action="detach", ruling_id=r2, parents=[c2])
        # TWO rows: the rescue row + the detach row (the pen is NOT
        # reborn: a true no-op on the pen's intention row; r2's live
        # parentage was [c2] only, so the pen gains r2 -> the row mints)
        rows = _rows_for_wid(self, res["write_id"])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows, [
            ("ruling / put / parent", r2),
            ("ruling / detach / simple", r2)])
        # the redesign (2026-12-20, revised by user ruling 2026-12-26):
        # the preemptive put's parentage face is the pen GAINED-PARENT
        # admin row on the put's own anchor; the detach logs ONE admin
        # row (c2's list is the ruling alone -> tail -> the token is
        # `simple`, no flag, no reorder set)
        rescue_hid = _hids_for_op(self, res["write_id"], "ruling / put / parent")[0]
        detach_hid = _hids_for_op(self, res["write_id"], "ruling / detach / simple")[0]
        self.assertEqual(
            self.ruling_admin_rows(history_id=rescue_hid),
            [(rescue_hid, res["write_id"], pen, None)])
        self.assertEqual(
            self.ruling_admin_rows(history_id=detach_hid),
            [(detach_hid, res["write_id"], c2, None)])
        self.assertEqual(res["parents"], [pen])
        self.assertEqual(res["orphaned"], ORPHAN_PEN)
        # the pen now holds both orphaned rulings, gapless (live)
        self.assertEqual(self.ruling_slots(pen), [r1, r2])
        # no reorder set for the pen (r2 TAIL-appended) and none for
        # the emptied c2: the write's admin rows are the rescue's
        # gained-parent row + the detach's popped-parent row (put
        # mints first -- rowid order)
        self.assertEqual(
            self.ruling_admin_rows(write_id=res["write_id"]),
            [(rescue_hid, res["write_id"], pen, None),
             (detach_hid, res["write_id"], c2, None)])

    def test_sole_pen_refusal(self):
        c1 = self._chain("A")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        self.verb("ruling", action="detach", ruling_id=rid, parents=[c1])
        pen = self.intention_ids(ORPHAN_PEN)[0]
        before = self.log_count()
        e = self.expect_error("not_empty", "ruling", action="detach",
                              ruling_id=rid, parents=[pen])
        self.assertIn(ORPHAN_PEN, e.message)
        self.assertIn("force1", e.message)
        self.assertEqual(self.log_count(), before)  # refusal mints nothing
        self.assertEqual(self.ruling_parents(rid), [pen])

    def test_detach_pen_with_other_parents(self):
        c1, c2 = self._chain("A"), self._chain("B")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        self.verb("ruling", action="detach", ruling_id=rid, parents=[c1])
        pen = self.intention_ids(ORPHAN_PEN)[0]
        # the pen + a live parent: popping the pen is a plain detach
        self.verb("ruling", action="put", name="Rule", parents=[c2])
        before = self.log_count()
        res = self.verb("ruling", action="detach", ruling_id=rid, parents=[pen])
        self.assertEqual(self.log_count(), before + 1)
        self.assertEqual(res["parents"], [c2])
        self.assertNotIn("orphaned", res)

    def test_pen_and_other_detach_pen_is_last_word(self):
        # a detach listing the pen AND the last other parent would leave
        # R parentless if the pen-pop were honored: the rescue fires and
        # the pen is the LAST WORD (excluded from the effective detach
        # set -- R is never parentless at any point). The pen is ALREADY
        # a live parent, so it gains nothing: no rescue row/edge/slot is
        # minted (its edge + slot stand) -- ONE row only.
        c1, c2 = self._chain("A"), self._chain("B")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        self.verb("ruling", action="detach", ruling_id=rid, parents=[c1])
        pen = self.intention_ids(ORPHAN_PEN)[0]
        self.verb("ruling", action="put", name="Rule", parents=[c2])
        # live parents: [pen, c2]
        res = self.verb("ruling", action="detach", ruling_id=rid,
                        parents=[pen, c2])
        # ONE row: c2's detach row (the pen mints nothing). Phase 4:
        # c2's list is the ruling alone -> tail departure -> `simple`
        rows = _rows_for_wid(self, res["write_id"])
        self.assertEqual(rows,
                         [("ruling / detach / simple", rid)])
        self.assertEqual(res["parents"], [pen])
        self.assertEqual(res["orphaned"], ORPHAN_PEN)
        self.assertEqual(self.ruling_parents(rid), [pen])
        self.assertEqual(self.ruling_slots(c2), [])

    def test_missing_parents_rejected(self):
        c1 = self._chain("A")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        self.expect_error("validation_failed", "ruling",
                          action="detach", ruling_id=rid)


class RulingDelete(QatenaTestCase):
    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def _chain(self, name):
        return self.verb("chain_put", name=name)["chain_id"]

    def test_default_reject_lists_all_live_parents(self):
        c1, c2 = self._chain("A"), self._chain("B")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1, c2])["ruling_id"]
        before = self.log_count()
        e = self.expect_error("not_empty", "ruling",
                              action="delete", ruling_id=rid)
        self.assertIn(c1, e.message)
        self.assertIn(c2, e.message)
        self.assertEqual(self.log_count(), before)  # refusal mints nothing
        self.assertEqual(self.ruling_parents(rid), [c1, c2])

    def test_force1_success(self):
        c1 = self._chain("A")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        # an incoming non-ruled-at edge (preserved + reported) and an
        # outgoing one (dies with the ruling)
        kept = self.verb("reblade_put", src=c1, dst=rid, kind="see",
                         note="n")["reblade"]
        self.verb("reblade_put", src=rid, dst=c1, kind="source")
        before = self.log_count()
        res = self.verb("ruling", action="delete", ruling_id=rid, force1=True)
        self.assertEqual(self.log_count(), before + 1)
        # stamped forensic row (visit 7): op + uuid only -- the name no
        # longer rides the value slots; ZERO family rows (the visit-2
        # precedent #5: replay re-fires the delete by uuid). Phase 4:
        # the sole parent's list is the ruling alone -> tail death ->
        # `ruling / delete / simple`
        self.assertEqual(
            self.sidecar_rev_rows(rid)[-1],
            ("ruling / delete / simple", rid))
        del_hid = self.sidecar_history_rows(rid)[-1][0]
        self.assertEqual(self.ruling_family_rows(del_hid), [])
        self.assertEqual(self.reblade_family_rows(del_hid), [])
        self.assertEqual(res["incoming"], [kept])
        # the ruling row + the sole edge are gone
        self.assertIsNone(self.conn.execute(
            "SELECT 1 FROM rulings WHERE ruling_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (rid,)).fetchone())
        self.assertEqual(
            self.reblades(src_uuid=c1, dst_uuid=rid, kind="ruled-at"), [])
        self.assertEqual(self.reblades(src_uuid=rid, kind="source"), [])
        # the sole slot drops; the parent ends EMPTY -> zero snapshot rows
        self.assertEqual(self.ruling_slots(c1), [])
        self.assertFalse(self.ruling_order_snapshot_rows(
            write_id=res["write_id"]))

    def test_force1_multi_parent_refused(self):
        c1, c2 = self._chain("A"), self._chain("B")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1, c2])["ruling_id"]
        before = self.log_count()
        e = self.expect_error("not_empty", "ruling",
                              action="delete", ruling_id=rid, force1=True)
        self.assertIn("2 live parent(s)", e.message)
        self.assertEqual(self.log_count(), before)

    def test_force1_mid_list_death_snapshots_reorder_set(self):
        # the shift gate (user ruling 2026-12-20, delete verbatim from
        # move/detach): the sole parent's twin reorder set fires ONLY
        # when the dead ruling sat MID-list -- a mid-list death shifts
        # the remaining slots, so the parent re-records its new gapless
        # list
        c1 = self._chain("A")
        r1 = self.verb("ruling", action="put", name="One",
                       parents=[c1])["ruling_id"]
        r2 = self.verb("ruling", action="put", name="Two",
                       parents=[c1])["ruling_id"]
        r3 = self.verb("ruling", action="put", name="Three",
                       parents=[c1])["ruling_id"]
        before = self.log_count()
        pre = self.max_history_id()
        res = self.verb("ruling", action="delete", ruling_id=r2, force1=True)
        self.assertEqual(self.log_count(), before + 1)
        # the parent retains r1 + r3: the post list is snapshotted
        # (gapless renumber), anchored by the forensic row -- phase 4:
        # a mid-list death's token carries `reordered`
        anchor = _anchor(self, pre, r2, "ruling / delete / reordered")
        self.assertEqual(
            self.ruling_order_snapshot_rows(write_id=res["write_id"]),
            [(anchor, res["write_id"], c1, r1, 0),
             (anchor, res["write_id"], c1, r3, 1)])
        self.assertEqual(self.ruling_slots(c1), [r1, r3])

    def test_force1_tail_death_writes_no_reorder_set(self):
        # the companion: a TAIL death changes no remaining positions
        # -> the shift gate holds, ZERO twin rows for the write
        c1 = self._chain("A")
        r1 = self.verb("ruling", action="put", name="One",
                       parents=[c1])["ruling_id"]
        r2 = self.verb("ruling", action="put", name="Two",
                       parents=[c1])["ruling_id"]
        before = self.log_count()
        res = self.verb("ruling", action="delete", ruling_id=r2, force1=True)
        self.assertEqual(self.log_count(), before + 1)
        self.assertFalse(
            self.ruling_order_snapshot_rows(write_id=res["write_id"]))
        self.assertEqual(self.ruling_slots(c1), [r1])

    def test_delete_unresolvable_not_found(self):
        self.expect_error("not_found", "ruling", action="delete",
                          ruling_id=new_uuid7())

    def test_unsupported_action(self):
        self.expect_error("unsupported_action", "ruling", action="wibble")


class IntentionParent(QatenaTestCase):
    """Intentions are valid ruling parents (user ruling 2026-12-18): the
    parent-resolution space gains intentions, and the verb surface
    treats an intention parent like any other -- the same rows, edges,
    slots, and snapshots, behind the same gates."""

    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def _chain(self, name):
        return self.verb("chain_put", name=name)["chain_id"]

    def _intention(self, name):
        return self.verb("intention", action="put", name=name)["intention_id"]

    def test_mint_with_intention_parent(self):
        i1 = self._intention("Alpha")
        before = self.log_count()
        pre = self.max_history_id()
        res = self.verb("ruling", action="put", name="Rule",
                        parents=[i1])
        rid = res["ruling_id"]
        # ONE primary row -- exactly like a chain-parented mint
        # (stamped, visit 7; the content payload rides
        # historical_rulings)
        self.assertEqual(self.log_count(), before + 1)
        self.assertEqual(
            self.sidecar_rev_rows(rid),
            [("ruling / put / full", rid)])
        self.assertEqual(res["parents"], [i1])
        # the disk-only edge + the slot on the intention parent
        self.assertEqual(
            self.pkeys(src_uuid=i1, dst_uuid=rid, kind="ruled-at"),
            {(i1, rid, "ruled-at")})
        self.assertEqual(self.ruling_slots(i1), [rid])
        # the parentage face (user ruling 2026-12-26): anchored by the
        # primary row
        anchor = _anchor(self, pre, rid, "ruling / put / full")
        self.assertEqual(
            self.ruling_family_rows(anchor),
            [(anchor, "Rule", "active", None)])
        self.assertEqual(
            self.ruling_admin_rows(write_id=res["write_id"]),
            [(anchor, res["write_id"], i1, None)])

    def test_update_gaining_intention_parent_mints_o1(self):
        c1 = self._chain("Alpha")
        i1 = self._intention("Beta")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        before = self.log_count()
        pre = self.max_history_id()
        res = self.verb("ruling", action="put", name="Rule",
                        parents=[c1, i1])
        # parentage IS a row change: the O1 row (stamped, visit 7);
        # the redesign (2026-12-20, revised by user ruling 2026-12-26):
        # a parents-only O1 sets NO family row -- the face rides the
        # ADMIN log (ONE row per GAINED parent -- i1 only; c1 already
        # held)
        self.assertEqual(self.log_count(), before + 1)
        self.assertEqual(
            self.sidecar_rev_rows(rid)[-1],
            ("ruling / put / parent", rid))
        self.assertEqual(res["parents"], [c1, i1])
        self.assertEqual(self.ruling_slots(i1), [rid])
        anchor = _anchor(self, pre, rid, "ruling / put / parent")
        self.assertEqual(self.ruling_family_rows(anchor), [])
        self.assertEqual(
            self.ruling_admin_rows(write_id=res["write_id"]),
            [(anchor, res["write_id"], i1, None)])

    def test_move_to_intention_parent(self):
        c1 = self._chain("Alpha")
        i1 = self._intention("Beta")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        pre = self.max_history_id()
        res = self.verb("ruling", action="move", ruling_id=rid, to_parent=i1)
        # stamped (visit 7); the transfer logs ONE admin row (the
        # 2026-12-20 redesign): parent = the moved-from, extra = the
        # moved-to (an intention parent -- the log is
        # parent-space-agnostic). Phase 4: a sole parent's tail
        # departure gaps nothing -> `ruling / move`, no flag,
        # no reorder set
        self.assertEqual(
            self.sidecar_rev_rows(rid)[-1],
            ("ruling / move", rid))
        self.assertEqual(res["parents"], [i1])
        wid = res["write_id"]
        anchor = _anchor(self, pre, rid, "ruling / move")
        self.assertEqual(
            self.ruling_admin_rows(history_id=anchor),
            [(anchor, wid, c1, i1)])
        self.assertEqual(
            self.ruling_order_snapshot_rows(write_id=wid), [])
        self.assertEqual(self.ruling_slots(c1), [])
        self.assertEqual(self.ruling_slots(i1), [rid])

    def test_move_multi_parent_with_intention_refused(self):
        # the exactly-one-live-parent gate counts intention parents too
        c1 = self._chain("Alpha")
        i1 = self._intention("Beta")
        c2 = self._chain("Gamma")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1, i1])["ruling_id"]
        e = self.expect_error("validation_failed", "ruling",
                              action="move", ruling_id=rid, to_parent=c2)
        self.assertIn("exactly one", e.message)
        self.assertEqual(sorted(self.ruling_parents(rid)),
                         sorted([c1, i1]))

    def test_detach_intention_parent_no_rescue(self):
        i1 = self._intention("Alpha")
        c1 = self._chain("Beta")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[i1, c1])["ruling_id"]
        before = self.log_count()
        res = self.verb("ruling", action="detach", ruling_id=rid, parents=[i1])
        # the parent survives via c1: ONE detach row, no rescue
        self.assertEqual(self.log_count(), before + 1)
        self.assertEqual(res["parents"], [c1])
        self.assertNotIn("orphaned", res)
        self.assertEqual(
            self.pkeys(src_uuid=i1, dst_uuid=rid, kind="ruled-at"), set())
        self.assertEqual(self.ruling_slots(i1), [])
        self.assertEqual(self.intention_ids(ORPHAN_PEN), [])  # no pen

    def test_detach_last_intention_parent_rescues(self):
        # the rescue is parent-space-agnostic: popping an intention's
        # last parent lands the ruling in the pen like any other
        i1 = self._intention("Alpha")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[i1])["ruling_id"]
        res = self.verb("ruling", action="detach", ruling_id=rid, parents=[i1])
        # THREE rows: the pen's birth, the rescue row, the detach row
        rows = _rows_for_wid(self, res["write_id"])
        self.assertEqual(len(rows), 3)
        pen = self.intention_ids(ORPHAN_PEN)[0]
        self.assertEqual(rows, [
            ("intention / put", pen),
            ("ruling / put / parent", rid),
            ("ruling / detach / simple", rid)])
        # the redesign (2026-12-20, revised by user ruling 2026-12-26):
        # the preemptive put's parentage face is the pen GAINED-PARENT
        # admin row on the put's own anchor; the detach logs ONE admin
        # row (i1's list is the ruling alone -> tail -> the token is
        # `simple`, no flag); ZERO historical_reblades rows
        wid = res["write_id"]
        rescue_hid = _hids_for_op(self, wid, "ruling / put / parent")[0]
        detach_hid = _hids_for_op(self, wid, "ruling / detach / simple")[0]
        self.assertEqual(
            self.ruling_admin_rows(history_id=rescue_hid),
            [(rescue_hid, wid, pen, None)])
        self.assertEqual(
            self.ruling_admin_rows(history_id=detach_hid),
            [(detach_hid, wid, i1, None)])
        self.assertEqual(res["parents"], [pen])
        self.assertEqual(res["orphaned"], ORPHAN_PEN)

    def test_unresolvable_parent_message_names_the_spaces(self):
        e = self.expect_error("not_found", "ruling", action="put",
                              name="Rule", parents=[new_uuid7()])
        self.assertIn("chain, blade, open item, or intention", e.message)

    def test_ruling_order_slots_gapless_on_an_intention_parent(self):
        # the fourth ordering axis is polymorphic: an intention parent
        # slots and snapshots exactly like a chain parent
        i1 = self._intention("Alpha")
        r1 = self.verb("ruling", action="put", name="R1",
                       parents=[i1])["ruling_id"]
        pre = self.max_history_id()
        res = self.verb("ruling", action="put", name="R2", parents=[i1])
        r2 = res["ruling_id"]
        self.assertEqual(self.ruling_slots(i1), [r1, r2])
        pos = [r["ruling_pos"] for r in self.conn.execute(
            "SELECT ruling_pos FROM ruling_order WHERE parent_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "ORDER BY ruling_pos", (i1,))]
        self.assertEqual(pos, [0, 1])
        # the redesign (2026-12-20, revised by user ruling 2026-12-26):
        # the ADMIN log carries r2's GAINED-PARENT event under i1, NOT
        # the parent's full list -- r1 (a prior ruling, not supplied to
        # this put) carries no row; the slot pos is dead (tail-only
        # seating -- derivable)
        anchor = _anchor(self, pre, r2, "ruling / put / full")
        self.assertEqual(
            self.ruling_admin_rows(write_id=res["write_id"]),
            [(anchor, res["write_id"], i1, None)])


class MixedParentage(QatenaTestCase):
    """Chain-side structural ops never touch an intention parent (user
    ruling 2026-12-18): the split clones / moves the SOURCE chain's edge
    only, the merge relinks the FOLD chain's edge only, and the chain
    delete cascade spares a mixed ruling living on its intention
    parent -- the intention edge + slot ride untouched through every
    chain op."""

    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def _src(self, name="Mix Src", n=2):
        sid = self.verb("chain_put", name=name)["chain_id"]
        blades = [
            self.verb("blade_insert", chain=sid,
                      text=f"blade {i} of {name}")["blade"]["blade_id"]
            for i in range(n)]
        return sid, blades

    def _intention(self, name):
        return self.verb("intention", action="put", name=name)["intention_id"]

    def test_split_clone_leaves_the_intention_parent_untouched(self):
        sid, blades = self._src()
        i1 = self._intention("Keeper")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[sid, i1])["ruling_id"]
        pre_slots = self.ruling_slots(i1)
        res = self.verb("chain_split", source=sid, blades=[blades[0]],
                        name="Split New")
        nid = res["new"]["chain_id"]
        self.assertEqual(res["cloned"], [rid])
        # the clone adds the N-parent edge; S keeps its slot, I untouched
        self.assertEqual(sorted(self.ruling_parents(rid)),
                         sorted([sid, i1, nid]))
        self.assertEqual(self.ruling_slots(i1), pre_slots)
        self.assertEqual(self.ruling_slots(sid), [rid])

    def test_split_move_leaves_the_intention_parent_untouched(self):
        sid, blades = self._src()
        i1 = self._intention("Keeper")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[sid, i1])["ruling_id"]
        pre_slots = self.ruling_slots(i1)
        res = self.verb("chain_split", source=sid, blades=[blades[0]],
                        name="Split New", move_rulings=[rid])
        nid = res["new"]["chain_id"]
        self.assertEqual(res["moved"], [rid])
        # the move transfers S -> N; I untouched
        self.assertEqual(sorted(self.ruling_parents(rid)),
                         sorted([i1, nid]))
        self.assertEqual(self.ruling_slots(i1), pre_slots)
        self.assertEqual(self.ruling_slots(sid), [])
        self.assertEqual(self.ruling_slots(nid), [rid])

    def test_chain_merge_relinks_only_the_fold_edge(self):
        fold = self.verb("chain_put", name="Fold")["chain_id"]
        into = self.verb("chain_put", name="Into")["chain_id"]
        i1 = self._intention("Keeper")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[fold, i1])["ruling_id"]
        pre_slots = self.ruling_slots(i1)
        self.verb("chain_merge", into=into, fold=fold)
        # the fold's edge relinks onto the survivor; I untouched
        self.assertEqual(sorted(self.ruling_parents(rid)),
                         sorted([into, i1]))
        self.assertEqual(self.ruling_slots(i1), pre_slots)
        self.assertEqual(self.ruling_slots(into), [rid])

    def test_chain_delete_spares_a_mixed_ruling(self):
        doomed = self.verb("chain_put", name="Doomed")["chain_id"]
        i1 = self._intention("Keeper")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[doomed, i1])["ruling_id"]
        res = self.verb("chain_delete", chain_id=doomed)
        # the cascade trigger fires on the chain parent's death, but the
        # ruling lives on via its intention parent: NO kill
        self.assertEqual(res["killed_rulings"], [])
        self.assertEqual(self.ruling_parents(rid), [i1])


class OrphanPenIntention(QatenaTestCase):
    """The pen's post-migration shape (user ruling 2026-12-18): the pen
    is an intention row seeded no_autolink=1 -- excluded from the alias
    registry like any backbone intention -- and an EMPTY pen stays
    deletable: the next orphanage re-mints it (the detach handler's
    lookup-then-birth self-heal)."""

    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def _chain(self, name):
        return self.verb("chain_put", name=name)["chain_id"]

    def test_pen_excluded_from_the_alias_registry(self):
        from qatena.autolink import load_aliases
        # orphan a ruling: the pen is born
        c1 = self._chain("Host")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        self.verb("ruling", action="detach", ruling_id=rid, parents=[c1])
        pen = self.intention_ids(ORPHAN_PEN)[0]
        # the seed flag: the backbone pattern (no_autolink=1)
        self.assertEqual(self.section_no_autolink(ORPHAN_PEN), 1)
        names = {(a["alias"], a["space"])
                 for a in load_aliases(self.conn)}
        self.assertNotIn((ORPHAN_PEN, "intention"), names)
        # a blade bearing the pen's name mints NO name-ref to it
        cid = self._chain("Bearing")
        bid = self.verb("blade_insert", chain=cid, text=(
            "the " + ORPHAN_PEN + " shelf"))["blade"]["blade_id"]
        self.assertEqual(
            self.pkeys(src_uuid=bid, dst_uuid=pen, kind="name-ref"), set())

    def test_empty_pen_deletable_and_rebirth_self_heal(self):
        c1, c2 = self._chain("A"), self._chain("B")
        r1 = self.verb("ruling", action="put", name="One",
                       parents=[c1])["ruling_id"]
        self.verb("ruling", action="detach", ruling_id=r1, parents=[c1])
        pen = self.intention_ids(ORPHAN_PEN)[0]
        # move r1 off the pen (the sole-parent transfer): the pen ends
        # EMPTY -- no member chains, no ruling parents
        self.verb("ruling", action="move", ruling_id=r1, to_parent=c2)
        # an empty pen stays deletable (the gate sees nothing)
        res = self.verb("intention", action="delete", intention_id=pen)
        self.assertEqual(res["intention_id"], pen)
        self.assertIsNone(self.conn.execute(
            "SELECT 1 FROM vIntentions WHERE intention_id = ?",
            (pen,)).fetchone())
        # the next orphanage re-mints the pen (lookup-then-birth): a
        # NEW uuid stands under the same name
        r2 = self.verb("ruling", action="put", name="Two",
                       parents=[c2])["ruling_id"]
        self.verb("ruling", action="detach", ruling_id=r2, parents=[c2])
        pen2 = self.intention_ids(ORPHAN_PEN)
        self.assertEqual(len(pen2), 1)
        self.assertNotEqual(pen2[0], pen)
        self.assertEqual(self.ruling_slots(pen2[0]), [r2])
        # the reborn pen carries the seed flag again
        self.assertEqual(self.section_no_autolink(ORPHAN_PEN), 1)


class RulingOrder(QatenaTestCase):
    """The twin under the 2026-12-20 recording redesign: TWO styles --
    (a) put PLACEMENT rows (one per supplied parent, the ruling's slot
    under it, anchored on the put's own row); (b) move/detach REORDER
    SETS (the departing parent's new full gapless list, ONLY for a
    reordered departure -- a tail departure gaps nothing; phase 4: the
    verb-level aggregate rides the op token). The moved-to parent
    is always a tail append and never reorders."""

    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def test_put_admin_rows_per_gained_parent(self):
        c1 = self.verb("chain_put", name="A")["chain_id"]
        r1 = self.verb("ruling", action="put", name="R1",
                       parents=[c1])["ruling_id"]
        pre = self.max_history_id()
        res = self.verb("ruling", action="put", name="R2", parents=[c1])
        r2 = res["ruling_id"]
        # the second put's parentage face (user ruling 2026-12-26) is
        # r2's GAINED-PARENT admin row under c1 -- NOT the parent's
        # complete list: r1 (not supplied to this put) carries no row
        # (stamped, visit 7 anchor discipline); the slot pos is dead
        # (tail-only seating -- derivable)
        anchor = _anchor(self, pre, r2, "ruling / put / full")
        self.assertEqual(
            self.ruling_admin_rows(write_id=res["write_id"]),
            [(anchor, res["write_id"], c1, None)])
        # gapless main-db slots
        pos = [r["ruling_pos"] for r in self.conn.execute(
            "SELECT ruling_pos FROM ruling_order WHERE parent_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "ORDER BY ruling_pos", (c1,))]
        self.assertEqual(pos, [0, 1])

    def test_move_midlist_writes_no_twin_rows(self):
        # user ruling 2026-12-26 (pass 2): the move's reorder face is
        # RETIRED -- a mid-list departure writes the admin row + the
        # BASE token, and ZERO twin rows (the departed parent's
        # gapless renumbering re-derives on replay by re-firing the
        # verb). rid sits MID-LIST (pos 1 of 3): its departure shifts
        # r2 up on the LIVE side, but the recording carries no twin.
        c1, c2, c3 = (self.verb("chain_put", name=n)["chain_id"]
                      for n in ("A", "B", "C"))
        r1 = self.verb("ruling", action="put", name="R1",
                       parents=[c1])["ruling_id"]
        rid = self.verb("ruling", action="put", name="R2",
                        parents=[c1])["ruling_id"]
        r2 = self.verb("ruling", action="put", name="R3",
                       parents=[c1])["ruling_id"]
        pre = self.max_history_id()
        res = self.verb("ruling", action="move", ruling_id=rid, to_parent=c2)
        anchor = _anchor(self, pre, rid, "ruling / move")
        wid = res["write_id"]
        # the admin row: parent = moved-from, extra = moved-to
        self.assertEqual(
            self.ruling_admin_rows(history_id=anchor),
            [(anchor, wid, c1, c2)])
        # ZERO twin rows (the reorder face is retired -- mid-list or
        # tail); the live side still reorders gapless ([r1, r2] under
        # c1), the moved-to parent tail-appends, c3 untouched
        self.assertEqual(
            self.ruling_order_snapshot_rows(write_id=wid), [])
        self.assertEqual(self.ruling_slots(c1), [r1, r2])

    def test_tail_move_writes_no_twin_rows(self):
        # the shift gate's zero side: a tail departure gaps nothing --
        # no reorder set anywhere (the admin row still logs)
        c1 = self.verb("chain_put", name="A")["chain_id"]
        r1 = self.verb("ruling", action="put", name="R1",
                       parents=[c1])["ruling_id"]
        rid = self.verb("ruling", action="put", name="R2",
                        parents=[c1])["ruling_id"]
        res = self.verb("ruling", action="move", ruling_id=rid,
                        to_parent=self.verb("chain_put", name="B")["chain_id"])
        self.assertEqual(
            self.ruling_order_snapshot_rows(write_id=res["write_id"]), [])
        self.assertEqual(len(self.ruling_admin_rows(
            write_id=res["write_id"])), 1)

    def test_snapshot_rows_mint_no_history_refs(self):
        # the parity invariant: historical_ruling_order + admin rows
        # carry an anchor pointer, never a history_refs mirror row
        c1 = self.verb("chain_put", name="A")["chain_id"]
        self.verb("ruling", action="put", name="R1", parents=[c1])
        rid = self.verb("ruling", action="put", name="R",
                        parents=[c1])["ruling_id"]
        self.verb("ruling", action="put", name="R3", parents=[c1])
        # the move logs an admin row (user ruling 2026-12-26 pass 2:
        # its reorder face is retired -- the twin carries NO rows for
        # the move; the admin log is the non-empty sibling log here)
        res = self.verb("ruling", action="move", ruling_id=rid,
                        to_parent=self.verb("chain_put", name="B")["chain_id"])
        self.assertEqual(
            self.ruling_order_snapshot_rows(write_id=res["write_id"]), [])
        self.assertTrue(self.ruling_admin_rows(write_id=res["write_id"]))
        # the write's history rows == the one claimed row (the move)
        self.assertEqual(len(self.history_ref_rows(res["write_id"])), 1)


class CascadeKilled(QatenaTestCase):
    """The trigger set is EXACTLY the three delete verbs; the killed
    child rulings (uuid + name) are reported at the three response
    sites; a split never cascade-kills."""

    def _chain(self, name):
        return self.verb("chain_put", name=name)["chain_id"]

    def test_chain_delete_kills_ruling(self):
        c1 = self._chain("Doomed")
        c2 = self._chain("Survivor")
        rid = self.verb("ruling", action="put", name="Doomed Rule",
                        parents=[c1])["ruling_id"]
        self.verb("reblade_put", src=rid, dst=c1, kind="see")        # outgoing: dies
        # the incoming edge comes from a NON-DYING entity (a blade of the
        # dying chain would die with it, and its outgoing edges too)
        self.verb("reblade_put", src=c2, dst=rid, kind="conflict")   # incoming: preserved
        res = self.verb("chain_delete", chain_id=c1)
        self.assertEqual(res["killed_rulings"],
                         [{"ruling_id": rid, "name": "Doomed Rule"}])
        self.assertIsNone(self.conn.execute(
            "SELECT 1 FROM rulings WHERE ruling_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (rid,)).fetchone())
        self.assertEqual(self.reblades(src_uuid=rid), [])  # outgoing gone
        self.assertEqual(
            len(self.reblades(dst_uuid=rid, kind="conflict")), 1)  # preserved

    def test_ruling_survives_when_other_parent_lives(self):
        c1 = self._chain("Doomed")
        o1 = self.insert_open_item("Task")
        rid = self.verb("ruling", action="put", name="Split Parentage",
                         parents=[c1, o1])["ruling_id"]
        res = self.verb("chain_delete", chain_id=c1)
        self.assertEqual(res["killed_rulings"], [])
        self.assertEqual(self.ruling_parents(rid), [o1])

    def test_blade_delete_kills_ruling(self):
        c1 = self._chain("Holder")
        b1 = self.verb("blade_insert", chain=c1, text="a blade")["blade"]["blade_id"]
        rid = self.verb("ruling", action="put", name="Blade Ruling",
                        parents=[b1])["ruling_id"]
        res = self.verb("blade_delete", blade_id=b1)
        self.assertEqual(res["killed_rulings"],
                         [{"ruling_id": rid, "name": "Blade Ruling"}])
        self.assertIsNone(self.conn.execute(
            "SELECT 1 FROM rulings WHERE ruling_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (rid,)).fetchone())

    def test_open_item_delete_kills_ruling(self):
        o1 = self.insert_open_item("Doomed Task")
        rid = self.verb("ruling", action="put", name="Item Ruling",
                        parents=[o1])["ruling_id"]
        res = self.verb("open_item", action="delete", open_item_id=o1)
        self.assertEqual(res["killed_rulings"],
                         [{"ruling_id": rid, "name": "Item Ruling"}])

    def test_delete_verb_without_ruling_parents_reports_empty(self):
        c1 = self._chain("Plain")
        res = self.verb("chain_delete", chain_id=c1)
        self.assertEqual(res["killed_rulings"], [])

    def test_split_never_cascade_kills(self):
        c1 = self._chain("Src")
        b1 = self.verb("blade_insert", chain=c1, text="one")["blade"]["blade_id"]
        b2 = self.verb("blade_insert", chain=c1, text="two")["blade"]["blade_id"]
        # a ruling parented on the source AND a surviving outside parent
        c2 = self._chain("Outside")
        rid = self.verb("ruling", action="put", name="Keeper",
                        parents=[c1, c2])["ruling_id"]
        res = self.verb("chain_split", source=c1, blades=[b1], name="Carved")
        # the split never cascade-kills: the ruling survives and clones
        self.assertNotIn("killed_rulings", res)
        self.assertEqual(res["cloned"], [rid])
        self.assertEqual(sorted(self.ruling_parents(rid)),
                         sorted([c1, c2, res["new"]["chain_id"]]))


class RebladeClosure(QatenaTestCase):
    """kind ruled-at is PROTECTED on the public reblade surface (the
    ruling parentage lives in the ruling verb family + the structural
    verbs); the ruling handlers' internal edge path is unaffected."""

    def _chain(self, name):
        return self.verb("chain_put", name=name)["chain_id"]

    def test_reblade_put_ruled_at_rejected(self):
        c1, c2 = self._chain("A"), self._chain("B")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        e = self.expect_error("protected_kind", "reblade_put",
                              src=c2, dst=rid, kind="ruled-at")
        self.assertIn("protected", e.message)
        self.assertEqual(
            self.reblades(src_uuid=c2, dst_uuid=rid, kind="ruled-at"), [])

    def test_reblade_delete_ruled_at_rejected(self):
        c1 = self._chain("A")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        # the ruling verb minted the edge -- the public surface still
        # cannot touch it
        self.assertEqual(
            self.pkeys(src_uuid=c1, dst_uuid=rid, kind="ruled-at"),
            {(c1, rid, "ruled-at")})
        self.expect_error("protected_kind", "reblade_delete",
                          src=c1, dst=rid, kind="ruled-at")
        self.assertEqual(self.ruling_parents(rid), [c1])

    def test_valid_kind_still_works(self):
        c1 = self._chain("A")
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1])["ruling_id"]
        res = self.verb("reblade_put", src=c1, dst=rid, kind="see",
                        note="n")
        self.assertEqual(res["reblade"]["kind"], "see")


class SplitRulings(QatenaTestCase):
    """_3 section 4: the clone set = the rulings carrying the source as a live
    parent; default = clone (keeps S, gains S', one ruling / put row);
    move_rulings = a ruling / move row + slot swap; stay_rulings = zero
    rows; emission: intention ride-alongs -> the driver -> clones ->
    moves (NO attach rows -- the split's intention attaches are
    intrinsic, user ruling 2026-12-06); the driver anchors BOTH order
    snapshots. The disposition rows are identity rows and their edge
    payloads ride historical_reblades (F5 UNIFIED) --
    clones (rescue-shaped) note NULL; split move rows carry the OLD
    parent (the source chain) in note -- the uniform ruling / move
    shape (ruled 2026-12-18: one row shape per op token, no
    call-site exceptions)."""

    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def _src(self, name="Split Src", n=3):
        sid = self.verb("chain_put", name=name)["chain_id"]
        blades = []
        for i in range(n):
            blades.append(
                self.verb("blade_insert", chain=sid,
                          text=f"blade {i} of {name}")["blade"]["blade_id"])
        return sid, blades

    def test_clone_default(self):
        sid, blades = self._src()
        c1 = self.verb("chain_put", name="P1")["chain_id"]
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1, sid])["ruling_id"]
        pre = self.max_history_id()
        res = self.verb("chain_split", source=sid, blades=[blades[0]],
                        name="Split New")
        nid = res["new"]["chain_id"]
        self.assertEqual(res["cloned"], [rid])
        self.assertEqual(res["moved"], [])
        # driver + the clone row (the clone's parent-gain is CLAIMED)
        rows = _rows_for_wid(self, res["write_id"])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0],
                         ("chain / split", sid))
        self.assertEqual(rows[1],
                         ("ruling / put / parent", rid))
        # the redesign (2026-12-20, revised by user ruling 2026-12-26):
        # a clone is a PUT -- its parentage face is ONE admin row (the
        # gained parent = the new chain), anchored on the clone's OWN
        # row; ZERO historical_reblades rows; the driver anchors NO
        # ruling rows (no move -> no source reorder set)
        clone_hid = _hids_for_op(self, res["write_id"], "ruling / put / parent")[0]
        self.assertEqual(
            self.ruling_admin_rows(history_id=clone_hid),
            [(clone_hid, res["write_id"], nid, None)])
        self.assertEqual(self.reblade_family_rows(clone_hid), [])
        # R keeps S and gains S'
        self.assertEqual(sorted(self.ruling_parents(rid)),
                         sorted([c1, sid, nid]))
        self.assertEqual(self.ruling_slots(nid), [rid])
        # the driver anchors the M4 split-travel rows (user ruling
        # 2026-12-25 -- ONE row per moved blade); the ruling twin is empty
        # under it (the blade-order twin is dropped entirely -- user
        # ruling 2026-12-26)
        anchor = _anchor(self, pre, sid, "chain / split")
        self.assertEqual(
            self.ruling_order_snapshot_rows(history_id=anchor), [])
        self.assertEqual(
            self.split_travel_rows(history_id=anchor),
            [(anchor, res["write_id"], nid, blades[0], 1)])

    def test_move(self):
        sid, blades = self._src()
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[sid])["ruling_id"]
        pre = self.max_history_id()
        res = self.verb("chain_split", source=sid, blades=[blades[0]],
                        name="Split New", move_rulings=[rid])
        nid = res["new"]["chain_id"]
        self.assertEqual(res["moved"], [rid])
        self.assertEqual(res["cloned"], [])
        rows = _rows_for_wid(self, res["write_id"])
        self.assertEqual(rows[0],
                         ("chain / split", sid))
        self.assertEqual(rows[1],
                         ("ruling / move", rid))
        # the redesign (2026-12-20): the split's move disposition logs
        # ONE admin row per moved ruling (parent = the source chain,
        # extra = the new chain), anchored on the DRIVER. Phase 4: the
        # source's list is the ruling alone -> tail departure ->
        # `ruling / move`, no flag ->
        # NO source reorder set; the new chain's landing is a tail
        # append (never a reorder set). ZERO historical_reblades rows
        move_hid = _hids_for_op(self, res["write_id"],
                                "ruling / move")[0]
        self.assertEqual(self.reblade_family_rows(move_hid), [])
        # the slot swap: S empties, S' gains the slot
        self.assertEqual(self.ruling_parents(rid), [nid])
        self.assertEqual(self.ruling_slots(sid), [])
        self.assertEqual(self.ruling_slots(nid), [rid])
        anchor = _anchor(self, pre, sid, "chain / split")
        self.assertEqual(
            self.ruling_admin_rows(history_id=anchor),
            [(anchor, res["write_id"], sid, nid)])
        self.assertEqual(
            self.ruling_order_snapshot_rows(write_id=res["write_id"]), [])
        # the admin row anchors on the DRIVER (the block anchor); the
        # move row carries its own history_ordinal after it
        self.assertLess(anchor, move_hid)

    def test_stay_zero_rows(self):
        sid, blades = self._src()
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[sid])["ruling_id"]
        res = self.verb("chain_split", source=sid, blades=[blades[0]],
                        name="Split New", stay_rulings=[rid])
        # the driver row ONLY: no ruling rows, no ruling-order snapshot
        rows = _rows_for_wid(self, res["write_id"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0],
                         ("chain / split", sid))
        self.assertEqual(res["cloned"], [])
        self.assertEqual(res["moved"], [])
        self.assertEqual(self.ruling_parents(rid), [sid])
        self.assertFalse(self.ruling_order_snapshot_rows(
            write_id=res["write_id"]))

    def test_disjoint_rejected(self):
        sid, blades = self._src()
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[sid])["ruling_id"]
        self.expect_error("validation_failed", "chain_split",
                          source=sid, blades=[blades[0]], name="N",
                          move_rulings=[rid], stay_rulings=[rid])

    def test_not_a_live_parent_rejected_naming_offender(self):
        sid, blades = self._src()
        other = self.verb("chain_put", name="Elsewhere")["chain_id"]
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[other])["ruling_id"]
        e = self.expect_error("validation_failed", "chain_split",
                              source=sid, blades=[blades[0]], name="N",
                              move_rulings=[rid])
        self.assertIn(rid, e.message)

    def test_unresolvable_rejected(self):
        sid, blades = self._src()
        self.expect_error("not_found", "chain_split",
                          source=sid, blades=[blades[0]], name="N",
                          stay_rulings=[new_uuid7()])

    def test_duplicate_listed_rejected(self):
        sid, blades = self._src()
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[sid])["ruling_id"]
        self.expect_error("validation_failed", "chain_split",
                          source=sid, blades=[blades[0]], name="N",
                          move_rulings=[rid, rid])

    def test_emission_order_intention_then_driver_then_clones_then_moves(self):
        sid, blades = self._src()
        c1 = self.verb("chain_put", name="P1")["chain_id"]
        r_clone = self.verb("ruling", action="put", name="Clone Me",
                            parents=[sid])["ruling_id"]
        r_move = self.verb("ruling", action="put", name="Move Me",
                           parents=[c1, sid])["ruling_id"]
        res = self.verb("chain_split", source=sid, blades=[blades[0]],
                        name="Split New",
                        intentions=[{"name": "Fresh Stratum"}],
                        move_rulings=[r_move])
        nid = res["new"]["chain_id"]
        # the intention ride-along row carries the NEW intention's uuid
        # (the entity mint, family op `intention`)
        iid = self.conn.execute(
            "SELECT intention_id FROM vIntentions WHERE intention_name = 'Fresh Stratum'"
        ).fetchone()["intention_id"]
        rows = _rows_for_wid(self, res["write_id"])
        self.assertEqual(rows[0],
                         ("intention / put", iid))  # ride-along leads
        self.assertEqual(rows[1],
                         ("chain / split", sid))  # the driver introduces the new uuid
        # the supplied membership's attach ride-along comes AFTER the
        # driver (user ruling 2026-12-25: the chain must exist before
        # anything can attach -- the chain's birth record precedes the
        # references to it)
        self.assertEqual(rows[2],
                         ("intention / attach", iid))
        # clones (the source's slot-list order) then moves (param order)
        self.assertEqual(rows[3],
                         ("ruling / put / parent", r_clone))
        self.assertEqual(rows[4],
                         ("ruling / move", r_move))
        self.assertEqual(len(rows), 5)
        # the redesign (2026-12-20, revised by user ruling 2026-12-26):
        # the clone's parentage face is ONE admin row on the clone's
        # OWN row; the move logs ONE admin row on the DRIVER (parent =
        # the source, extra = the new chain; r_move sits at the TAIL of
        # the source's list -> phase 4: `ruling / move`, no
        # flag -> no reorder set). ZERO historical_reblades
        # rows for the disposition
        hids = [r[0] for r in self.sidecar_history_rows()
                if r[1] == res["write_id"]
                and r[3] in ("ruling / put / parent", "ruling / move")]
        driver_hid = [r[0] for r in self.sidecar_history_rows()
                      if r[1] == res["write_id"]
                      and r[3] == "chain / split"][0]
        self.assertEqual(
            self.ruling_admin_rows(history_id=hids[0]),
            [(hids[0], res["write_id"], nid, None)])
        self.assertEqual(
            self.ruling_admin_rows(history_id=driver_hid),
            [(driver_hid, res["write_id"], sid, nid)])
        self.assertEqual(
            self.reblade_family_rows(hids[0]), [])
        self.assertEqual(
            self.reblade_family_rows(hids[1]), [])
        self.assertEqual(res["cloned"], [r_clone])
        self.assertEqual(res["moved"], [r_move])

    def test_other_parents_untouched(self):
        sid, blades = self._src()
        c1 = self.verb("chain_put", name="P1")["chain_id"]
        rid = self.verb("ruling", action="put", name="Rule",
                        parents=[c1, sid])["ruling_id"]
        pre = self.ruling_slots(c1)
        self.verb("chain_split", source=sid, blades=[blades[0]],
                  name="Split New")
        self.assertEqual(self.ruling_slots(c1), pre)  # c1's list: unchanged


class HostSideRulings(QatenaTestCase):
    """_3 §4.2: the `rulings` array on chain_put / blade_insert /
    open_item put; entries upserted by NAME; each fresh entry = one
    ruling / put ride-along FOLLOWING the host's primary (array order);
    an existing entry's change claims its O1 row; an unchanged entry is
    a deduped no-op; the response 'rulings' key is present only when the
    param is supplied."""

    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def test_chain_put_rulings(self):
        before = self.log_count()
        res = self.verb("chain_put", name="Host",
                        rulings=[{"name": "Rule A"},
                                 {"name": "Rule B", "state": "final",
                                  "body": "b"}])
        cid = res["chain_id"]
        a, b = res["rulings"]
        self.assertEqual([r["name"] for r in res["rulings"]],
                         ["Rule A", "Rule B"])
        # host primary FIRST (stamped, visit 4 -- the name rides
        # historical_chains), then the ride-alongs in array order
        # (stamped, visit 7 -- the content images ride
        # historical_rulings)
        rows = _rows_for_wid(self, res["write_id"])
        self.assertEqual(rows, [
            ("chain / put", cid),
            ("ruling / put / full", a["ruling_id"]),
            ("ruling / put / full", b["ruling_id"])])
        # the ride-alongs' wide snapshots in array order (Rule B's
        # state change lands as the post-image)
        hids = _hids_for_op(self, res["write_id"], "ruling / put / full")
        self.assertEqual(
            _ruling_family(self, hids),
            [(hids[0], "Rule A", "active", None),
             (hids[1], "Rule B", "final", "b")])
        self.assertEqual(self.ruling_family_write_ids(hids[0]),
                         [res["write_id"]])
        self.assertEqual(self.ruling_family_write_ids(hids[1]),
                         [res["write_id"]])
        # the ride-along's state change is recorded on the ruling row
        # (the response entries are {ruling_id, name} only)
        # read through vRulings (the `v<Table>` view convention, user
        # ruling 2026-12-19; normalization pass 2): the state slot stays
        # value-shaped (the view denormalizes the ordinal to the
        # register's TEXT under `ruling_state`)
        self.assertEqual(self.conn.execute(
            "SELECT ruling_state FROM vRulings WHERE ruling_id = ?",
            (b["ruling_id"],)).fetchone()["ruling_state"], "final")
        # the host's slot list + the disk-only edges
        self.assertEqual(self.ruling_slots(cid), [a["ruling_id"], b["ruling_id"]])
        self.assertEqual(
            self.pkeys(src_uuid=cid, kind="ruled-at"),
            {(cid, a["ruling_id"], "ruled-at"), (cid, b["ruling_id"], "ruled-at")})
        # the 'rulings' key is ABSENT when the param is not supplied
        self.assertNotIn("rulings", self.verb("chain_put", name="Bare"))

    def test_blade_insert_rulings(self):
        cid = self.verb("chain_put", name="Host")["chain_id"]
        res = self.verb("blade_insert", chain=cid, text="t",
                        rulings=[{"name": "Rule B"}])
        bid, rid = res["blade"]["blade_id"], res["rulings"][0]["ruling_id"]
        # the host primary is stamped (visit 5 -- the payload rides
        # historical_blades), then the ride-along in array order
        rows = _rows_for_wid(self, res["write_id"])
        self.assertEqual(rows, [
            ("blade / insert / simple", bid),
            ("ruling / put / full", rid)])
        # the ruling ride-along's wide snapshot (visit 7), double-anchored
        rhid = _hids_for_op(self, res["write_id"], "ruling / put / full")[0]
        self.assertEqual(
            self.ruling_family_rows(rhid),
            [(rhid, "Rule B", "active", None)])
        self.assertEqual(self.ruling_family_write_ids(rhid),
                         [res["write_id"]])
        # the blade's family payload (double anchor): tail append ->
        # the token is `blade / insert / simple` (phase 4)
        fam = self.blade_family_rows()
        self.assertEqual(len(fam), 1)
        self.assertEqual(fam[0][1:], (cid, bid, "t"))
        self.assertEqual(self.blade_family_write_ids(), [res["write_id"]])
        self.assertEqual(self.ruling_slots(bid), [rid])
        self.assertNotIn("rulings", self.verb(
            "blade_insert", chain=cid, text="u"))

    def test_open_item_put_rulings(self):
        res = self.verb("open_item", action="put", name="Task",
                        rulings=[{"name": "Rule C"}])
        oid, rid = res["open_item_id"], res["rulings"][0]["ruling_id"]
        rows = _rows_for_wid(self, res["write_id"])
        self.assertEqual(rows, [
            ("open_item / put", oid),
            ("ruling / put / full", rid)])
        rhid = _hids_for_op(self, res["write_id"], "ruling / put / full")[0]
        self.assertEqual(
            self.ruling_family_rows(rhid),
            [(rhid, "Rule C", "active", None)])
        self.assertEqual(self.ruling_slots(oid), [rid])
        self.assertNotIn("rulings",
                         self.verb("open_item", action="put", name="Bare"))

    def test_host_rulings_idempotent_upsert(self):
        res1 = self.verb("chain_put", name="Host",
                         rulings=[{"name": "Rule A"}])
        cid, rid = res1["chain_id"], res1["rulings"][0]["ruling_id"]
        before = self.log_count()
        res2 = self.verb("chain_put", chain_id=cid, rulings=[{"name": "Rule A"}])
        # a no-op host + a deduped entry: ZERO rows
        self.assertEqual(self.log_count(), before)
        self.assertEqual(res2["rulings"][0]["ruling_id"], rid)
        self.assertEqual(self.ruling_slots(cid), [rid])  # no duplicate slot

    def test_host_rulings_existing_state_change_claims_o1(self):
        res1 = self.verb("chain_put", name="Host",
                         rulings=[{"name": "Rule A"}])
        cid, rid = res1["chain_id"], res1["rulings"][0]["ruling_id"]
        before = self.log_count()
        res2 = self.verb("chain_put", chain_id=cid,
                         rulings=[{"name": "Rule A", "state": "final"}])
        self.assertEqual(self.log_count(), before + 1)
        rows = _rows_for_wid(self, res2["write_id"])
        self.assertEqual(rows, [
            ("ruling / put / body", rid)])
        # the O1 row's family payload: the COMPLETE post-image (the
        # state change rides it -- new-value-only convention)
        ohid = _hids_for_op(self, res2["write_id"], "ruling / put / body")[0]
        self.assertEqual(
            self.ruling_family_rows(ohid),
            [(ohid, "Rule A", "final", None)])
        # vRulings read (the pass-2 view convention): value-shaped slot
        self.assertEqual(self.conn.execute(
            "SELECT ruling_state FROM vRulings WHERE ruling_id = ?",
            (rid,)).fetchone()["ruling_state"],
            "final")

    def test_host_rulings_entry_validation(self):
        cid = self.verb("chain_put", name="Host")["chain_id"]
        self.expect_error("validation_failed", "chain_put", chain_id=cid,
                          rulings=[{"name": "Rule", "state": "not_a_state"}])
        self.expect_error("validation_failed", "chain_put", chain_id=cid,
                          rulings=[{}])
        self.expect_error("validation_failed", "chain_put", chain_id=cid,
                          rulings="not-an-array")


class ServerPath(QatenaTestCase):
    """The routed path: guard refusals DEFLECT (the cache is memory, not
    truth); a batch with a protected-kind op rolls back + deflections."""

    def setUp(self):
        super().setUp()
        self.armory = os.path.join(self._tmp, "armory")
        os.makedirs(self.armory)
        self.key = new_uuid7()
        self.conn.close()  # base-class conn unused; the armory file is the SUT
        self.dbfile = os.path.join(self.armory, self.key + ".db")
        boot = db.connect(self.dbfile)
        schema.bootstrap(boot)
        boot.close()
        self.conn = db.connect(self.dbfile)

    def route(self, verb, **args):
        return server._call_routed(
            self.armory, verb, dict({"vambrace": self.key}, **args))

    def _mk_chain(self, name):
        payload, is_err = self.route("chain_put", name=name)
        self.assertFalse(is_err, payload)
        return payload["chain_id"]

    def _mk_ruling(self, name, parents):
        payload, is_err = self.route(
            "ruling", action="put", name=name, parents=parents)
        self.assertFalse(is_err, payload)
        return payload

    def _deflected_rows(self, **where):
        sql, args = "SELECT * FROM deflected_writes WHERE 1=1", []
        for k, v in where.items():
            if v is None:
                sql += f" AND {k} IS NULL"  # `= NULL` never matches in SQL
            else:
                sql += f" AND {k} = ?"
                args.append(v)
        return self.conn.execute(sql + " ORDER BY deflected_write_ordinal", args).fetchall()

    def test_sole_pen_refusal_deflected(self):
        c1 = self._mk_chain("Alpha")
        rid = self._mk_ruling("Rule", [c1])["ruling_id"]
        res, is_err = self.route("ruling", action="detach", ruling_id=rid,
                                 parents=[c1])
        self.assertFalse(is_err, res)
        pen = res["parents"][0]
        res, is_err = self.route("ruling", action="detach", ruling_id=rid,
                                 parents=[pen])
        self.assertTrue(is_err, res)
        self.assertEqual(res["error"]["code"], "not_empty")
        rows = self._deflected_rows(group_id=None)
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            (rows[0]["op"], rows[0]["state"], rows[0]["group_id"]),
            ("ruling", "pending", None))
        self.assertIn("not_empty", rows[0]["error"])

    def test_delete_default_refusal_deflected(self):
        c1 = self._mk_chain("Alpha")
        rid = self._mk_ruling("Rule", [c1])["ruling_id"]
        res, is_err = self.route("ruling", action="delete", ruling_id=rid)
        self.assertTrue(is_err, res)
        self.assertEqual(res["error"]["code"], "not_empty")
        self.assertEqual(len(self._deflected_rows(group_id=None)), 1)

    def test_batch_ruled_at_reblade_rolls_back_and_deflects(self):
        c1, c2 = self._mk_chain("Alpha"), self._mk_chain("Beta")
        rid = self._mk_ruling("Rule", [c1])["ruling_id"]
        res, is_err = self.route("batch", ops=[
            {"op": "reblade_put",
             "args": {"src": c2, "dst": rid, "kind": "ruled-at"}},
            {"op": "chain_put", "args": {"name": "Never Lands"}},
        ])
        self.assertTrue(is_err, res)
        self.assertEqual(res["error"]["code"], "protected_kind")
        # the whole batch rolled back
        self.assertIsNone(self.conn.execute(
            "SELECT 1 FROM chains WHERE chain_name = 'Never Lands'"
        ).fetchone())
        # ALL ops parked under one group: the error on the failing op,
        # NULL on the sibling
        rows = self._deflected_rows()
        self.assertEqual([r["op"] for r in rows],
                         ["reblade_put", "chain_put"])
        self.assertEqual(rows[0]["group_id"], rows[1]["group_id"])
        self.assertIsNotNone(rows[0]["group_id"])
        self.assertIn("protected_kind", rows[0]["error"])
        self.assertIsNone(rows[1]["error"])

    def test_valid_ruling_write_lands_on_the_routed_path(self):
        c1 = self._mk_chain("Alpha")
        res = self._mk_ruling("Rule", [c1])
        self.assertIn("write_id", res)
        self.assertEqual(res["parents"], [c1])
        self.assertEqual(len(self._deflected_rows()), 0)


if __name__ == "__main__":
    import unittest
    unittest.main()
