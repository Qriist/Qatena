"""reblades: endpoint resolution, idempotency, removal, timeline minting
(SPEC 1.5, 1.7, 3.10-3.11)."""
from qatena.uuid7 import new_uuid7

from helpers import QatenaTestCase, ISO_RE

REBLADE_STAMP = "[PHASE 2][COMPLETE]"  # flipped at the user confirmation 2026-12-10


def entities(case):
    cid = case.verb("chain_put", name="The Forge")["chain_id"]
    bid = case.verb("blade_insert", chain=cid, text="plain line")["blade"]["blade_id"]
    tid = case.insert_open_item("anvil")
    return cid, bid, tid


class Add(QatenaTestCase):
    def test_add_resolves_endpoints_and_persists(self):
        cid, bid, tid = entities(self)
        res = self.verb("reblade_put", src=bid, dst=cid, kind="part-of", note="n")
        p = res["reblade"]
        self.assertEqual((p["src"], p["dst"], p["kind"], p["note"]),
                         (bid, cid, "part-of", "n"))
        self.assertRegex(p["created"], ISO_RE)
        self.assertIn("write_id", res)
        self.assertIn((bid, cid, "part-of"), self.pkeys())
        # endpoints are polymorphic: chain -> open item also resolves server-side
        res2 = self.verb("reblade_put", src=cid, dst=tid, kind="source")
        self.assertIn((cid, tid, "source"), self.pkeys())
        self.assertIsNone(res2["reblade"]["note"])

    def test_add_idempotent_on_src_dst_kind(self):
        self.attach_sidecar()
        cid, bid, tid = entities(self)
        r1 = self.verb("reblade_put", src=bid, dst=cid, kind="see")
        n = self.log_count()
        r2 = self.verb("reblade_put", src=bid, dst=cid, kind="see")
        self.assertEqual(r1["reblade"], r2["reblade"])  # returned, not duplicated
        self.assertEqual(len(self.reblades(src_uuid=bid)), 1)
        # the repeat mints its own write_id but stores no event rows: the
        # no-op write occupies no stored id, so the count stays flat and
        # r2's id never lands in the mirror
        self.assertNotEqual(r1["write_id"], r2["write_id"])
        self.assertEqual(self.log_count(), n)
        self.assertNotIn(r2["write_id"],
                         {r[1] for r in self.history_ref_rows()})

    def test_note_update_cycles_on_the_same_reblade(self):
        # user ruling 2026-12-09: create-or-UPDATE -- the note is
        # presence-masked (absent = unchanged, explicit null = clear,
        # string = set); each note change claims ONE O1-style row +
        # the family row's post-image; an identical re-add is a true
        # no-op (zero rows)
        self.attach_sidecar()
        cid, bid, tid = entities(self)
        self.verb("reblade_put", src=cid, dst=tid, kind="see",
                  note="first")
        b = self.verb("reblade_put", src=cid, dst=tid, kind="see",
                      note="second")
        self.verb("reblade_put", src=cid, dst=tid, kind="see",
                  note="third")
        # the response carries the updated reblade; the live row the latest
        self.assertEqual(b["reblade"]["note"], "second")
        self.assertEqual(
            self.reblades(src_uuid=cid, dst_uuid=tid)[0][3], "third")
        # history: the birth + the two O1 claims, all stamped (visit 6)
        self.assertEqual(
            [r for r in self.sidecar_rev_rows(uuid=cid)
             if r[0] == "reblade / put"],
            [("reblade / put", cid, REBLADE_STAMP, REBLADE_STAMP,
              REBLADE_STAMP)] * 3)
        # the family rows: the post-images (kind, dst, note)
        hids = [r[0] for r in self.sidecar_history_rows(uuid=cid)
                if r[3] == "reblade / put"]
        self.assertEqual(
            self.reblade_family_rows(),
            [(h, "see", tid, n) for h, n in
             zip(hids, ("first", "second", "third"))])
        # an identical re-add: a true no-op -- zero rows, the note unchanged
        n0 = self.log_count()
        d = self.verb("reblade_put", src=cid, dst=tid, kind="see",
                      note="third")
        self.assertEqual(self.log_count(), n0)
        self.assertEqual(d["reblade"]["note"], "third")
        # explicit null CLEARS the note: one O1 claim + the post-image NULL
        self.verb("reblade_put", src=cid, dst=tid, kind="see", note=None)
        self.assertIsNone(
            self.reblades(src_uuid=cid, dst_uuid=tid)[0][3])
        hids2 = [r[0] for r in self.sidecar_history_rows(uuid=cid)
                 if r[3] == "reblade / put"]
        self.assertEqual(len(hids2), 4)
        self.assertEqual(
            self.reblade_family_rows(history_id=hids2[-1]),
            [(hids2[-1], "see", tid, None)])
        # an ABSENT note leaves it unchanged: zero rows
        n1 = self.log_count()
        self.verb("reblade_put", src=cid, dst=tid, kind="see")
        self.assertEqual(self.log_count(), n1)
        self.assertIsNone(
            self.reblades(src_uuid=cid, dst_uuid=tid)[0][3])

    def test_add_unresolvable_src(self):
        cid, bid, tid = entities(self)
        self.expect_error("unresolvable_endpoint", "reblade_put",
                          src=new_uuid7(), dst=cid, kind="see")

    def test_add_unresolvable_dst_fresh_uuid7(self):
        # write ids are UUIDv7, not entity ids: a fresh never-registered
        # uuid7 is the cleanest unresolvable endpoint (SPEC 1.7)
        cid, bid, tid = entities(self)
        self.expect_error("unresolvable_endpoint", "reblade_put",
                          src=cid, dst=new_uuid7(), kind="see")

    def test_add_unknown_kind_validation_failed(self):
        cid, bid, tid = entities(self)
        self.expect_error("validation_failed", "reblade_put",
                          src=cid, dst=tid, kind="loves")

    def test_add_conflict_and_depends_on_kinds(self):
        # SPEC 5 item 4, built 2026-11-28: the two context markers for the
        # agent driving the system; the register rows make the server-side
        # validation follow without a code change
        cid, bid, tid = entities(self)
        res = self.verb("reblade_put", src=bid, dst=cid, kind="conflict")
        self.assertEqual((res["reblade"]["src"], res["reblade"]["dst"],
                          res["reblade"]["kind"]), (bid, cid, "conflict"))
        self.verb("reblade_put", src=bid, dst=cid, kind="depends-on")
        self.assertEqual(self.pkeys(),
                         {(bid, cid, "conflict"), (bid, cid, "depends-on")})

    def test_add_missing_endpoint_validation_failed(self):
        cid, bid, tid = entities(self)
        self.expect_error("validation_failed", "reblade_put", src=cid, kind="see")
        self.expect_error("validation_failed", "reblade_put", dst=tid, kind="see")


class Remove(QatenaTestCase):
    def test_remove_then_not_found_other_kind_untouched(self):
        cid, bid, tid = entities(self)
        self.verb("reblade_put", src=bid, dst=cid, kind="see", note="keep")
        self.verb("reblade_put", src=bid, dst=cid, kind="part-of")
        res = self.verb("reblade_delete", src=bid, dst=cid, kind="see")
        p = res["reblade"]
        self.assertEqual((p["src"], p["dst"], p["kind"], p["note"]),
                         (bid, cid, "see", "keep"))
        self.assertIn("write_id", res)
        self.assertEqual(self.pkeys(), {(bid, cid, "part-of")})
        self.expect_error("not_found", "reblade_delete",
                          src=bid, dst=cid, kind="see")
        # the other kind on the same pair survived
        self.assertEqual(self.pkeys(), {(bid, cid, "part-of")})

    def test_remove_absent_reblade_not_found(self):
        cid, bid, tid = entities(self)
        self.expect_error("not_found", "reblade_delete",
                          src=cid, dst=new_uuid7(), kind="see")


class TimelineMinting(QatenaTestCase):
    """reblade events (SPEC 3.17 three-id model): the kind IS the field
    (visit 6 spun the payload out): the event's subject is the SRC
    endpoint and its row is stamped -- the kind + dst (+ the note on
    add) ride historical_reblades; history_refs carries the subject
    uuid only, never both endpoints (the mirror is 1:1)."""

    def test_add_mints_the_src_event_with_dst_as_new_val(self):
        self.attach_sidecar()
        put = self.verb("chain_put", name="The Forge")
        cid = put["chain_id"]
        tid = self.insert_open_item("anvil")
        res = self.verb("reblade_put", src=cid, dst=tid, kind="see")
        self.assertEqual(
            self.sidecar_rev_rows(),
            [("chain / put", cid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]"),
             ("reblade / put", cid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        # the 1:1 mirror: the same history_ordinals in the main db,
        # subject uuid only (the dst rides the family table, not the main db)
        self.assertEqual(
            self.history_ref_rows(),
            [(1, put["write_id"], 1, cid), (2, res["write_id"], 1, cid)])
        # the family row (visit 6): kind + dst + the note (none given)
        self.assertEqual(
            self.reblade_family_rows(history_id=2),
            [(2, "see", tid, None)])

    def test_remove_mints_dst_to_null(self):
        self.attach_sidecar()
        put = self.verb("chain_put", name="The Forge")
        cid = put["chain_id"]
        tid = self.insert_open_item("anvil")
        add = self.verb("reblade_put", src=cid, dst=tid, kind="see")
        res = self.verb("reblade_delete", src=cid, dst=tid, kind="see")
        # the chain birth (stamped, visit 4), the add then the remove
        # (both stamped, visit 6 -- the kind + dst ride the family
        # table), each write carrying its own event with write_rank_ordinal 1
        self.assertEqual(
            self.sidecar_rev_rows(),
            [("chain / put", cid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]"),
             ("reblade / put", cid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"),
             ("reblade / delete", cid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]")])
        self.assertEqual(
            self.history_ref_rows(),
            [(1, put["write_id"], 1, cid),
             (2, add["write_id"], 1, cid),
             (3, res["write_id"], 1, cid)])
        # the family rows: the add (the born endpoint) then the remove
        # (the dead endpoint; the note NULL -- ruled 2026-12-09)
        self.assertEqual(
            self.reblade_family_rows(),
            [(2, "see", tid, None), (3, "see", tid, None)])
