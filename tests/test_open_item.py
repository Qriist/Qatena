"""open_item: the action-driven write verb (SPEC freeform paragraph).

put = presence-masked create-or-update: address by id (precedence) or name,
idempotent name-addressed put with the always-present created marker on that
path only, hard nameless guard (creation always goes through a non-empty
name), explicit-null-clears, state validated against the open_item_states
register. delete = by id or name; the row is deleted and its incoming
reblades are preserved and reported.
"""
import itertools
import time

from qatena.uuid7 import new_uuid7
from helpers import QatenaTestCase, ISO_RE, UUID7_RE


class PutMint(QatenaTestCase):
    def test_mint_by_name_defaults_and_marker(self):
        res = self.verb("open_item", action="put", name="Polish the blade")
        self.assertTrue(UUID7_RE.match(res["open_item_id"]))
        self.assertEqual(res["name"], "Polish the blade")
        self.assertEqual(res["state"], "open")  # default on mint only
        self.assertIs(res["created"], True)  # fresh mint: marker always present
        self.assertRegex(res["updated"], ISO_RE)
        self.assertIn("write_id", res)
        # non-supplied optional fields are ABSENT from the response (no zero-fill)
        for k in ("text", "freeform_current", "freeform_pending", "freeform_total",
                  "freeform_next", "freeform_last", "freeform_due", "freeform_priority"):
            self.assertNotIn(k, res)

    def test_mint_with_freeform_fields(self):
        res = self.verb("open_item", action="put", name="Track",
                        text="body", state="shelved",
                        current=3, pending=1, total=10,
                        next="ch.4", last="ch.2", due="2026-12-01", priority="high")
        self.assertIs(res["created"], True)
        self.assertEqual(res["text"], "body")
        self.assertEqual(res["state"], "shelved")
        self.assertEqual((res["freeform_current"], res["freeform_pending"],
                          res["freeform_total"]), (3, 1, 10))
        self.assertEqual((res["freeform_next"], res["freeform_last"],
                          res["freeform_due"], res["freeform_priority"]),
                         ("ch.4", "ch.2", "2026-12-01", "high"))

    def test_missing_action_validation_failed(self):
        self.expect_error("validation_failed", "open_item", name="X")

    def test_unknown_action_validation_failed(self):
        self.expect_error("validation_failed", "open_item",
                          action="rename", name="X")

    def test_neither_id_nor_name_validation_failed(self):
        self.expect_error("validation_failed", "open_item", action="put")

    def test_state_rejects_unknown_value(self):
        self.expect_error("validation_failed", "open_item",
                          action="put", name="X", state="closed")

    def test_state_rejects_explicit_null(self):
        self.expect_error("validation_failed", "open_item",
                          action="put", name="X", state=None)

    def test_int_fields_reject_string_and_bool(self):
        self.expect_error("validation_failed", "open_item",
                          action="put", name="X", current="3")
        self.expect_error("validation_failed", "open_item",
                          action="put", name="X", pending=True)

    def test_str_fields_reject_int(self):
        self.expect_error("validation_failed", "open_item",
                          action="put", name="X", due=1)

    def test_id_must_match_uuid_shape(self):
        self.expect_error("validation_failed", "open_item",
                          action="put", name="X", open_item_id="not-a-uuid")


class PutAddressing(QatenaTestCase):
    def test_name_addressed_idempotent_found(self):
        self.verb("open_item", action="put", name="Alpha", text="body", current=5)
        # case-insensitive name match: no clobber, no error, full row as it is
        res = self.verb("open_item", action="put", name="alpha")
        self.assertIs(res["created"], False)
        self.assertEqual(res["text"], "body")
        self.assertEqual(res["freeform_current"], 5)
        self.assertEqual(len(self.conn.execute(
            "SELECT u.uuid AS open_item_id FROM open_items o JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal WHERE o.open_item_name=?", ("Alpha",)).fetchall()), 1)

    def test_name_addressed_found_applies_supplied_fields(self):
        self.verb("open_item", action="put", name="Alpha")
        res = self.verb("open_item", action="put", name="Alpha", total=9)
        self.assertIs(res["created"], False)
        self.assertEqual(res["freeform_total"], 9)
        self.assertEqual(len(self.conn.execute(
            "SELECT u.uuid AS open_item_id FROM open_items o JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal WHERE o.open_item_name=?", ("Alpha",)).fetchall()), 1)

    def test_id_addressed_has_no_created_marker(self):
        oid = self.verb("open_item", action="put", name="Alpha")["open_item_id"]
        res = self.verb("open_item", action="put", open_item_id=oid, state="shelved")
        # id-addressed path: no created-vs-found marker (never a bool)
        self.assertNotIsInstance(res.get("created"), bool)
        self.assertEqual(res["state"], "shelved")
        self.assertEqual(res["open_item_id"], oid)

    def test_nameless_resolvable_id_succeeds_as_update(self):
        oid = self.verb("open_item", action="put", name="Alpha")["open_item_id"]
        res = self.verb("open_item", action="put", open_item_id=oid, state="resolved")
        self.assertEqual(res["state"], "resolved")
        self.assertEqual(res["name"], "Alpha")
        self.assertNotIsInstance(res.get("created"), bool)

    def test_nameless_unresolvable_id_not_found(self):
        self.expect_error("not_found", "open_item",
                          action="put", open_item_id=new_uuid7())

    def test_name_with_unresolvable_id_not_found(self):
        self.expect_error("not_found", "open_item",
                          action="put", name="New", open_item_id=new_uuid7())

    def test_empty_name_behaves_as_missing(self):
        # hard guard: empty name + unresolvable id -> not_found (not validation)
        self.expect_error("not_found", "open_item",
                          action="put", name="", open_item_id=new_uuid7())
        oid = self.verb("open_item", action="put", name="Alpha")["open_item_id"]
        res = self.verb("open_item", action="put", name="", open_item_id=oid, text="set")
        self.assertEqual(res["text"], "set")
        self.assertEqual(res["name"], "Alpha")  # name unchanged


class PutRename(QatenaTestCase):
    def test_id_and_new_name_is_rename(self):
        oid = self.verb("open_item", action="put", name="Alpha")["open_item_id"]
        res = self.verb("open_item", action="put", open_item_id=oid, name="Beta")
        self.assertEqual((res["open_item_id"], res["name"]), (oid, "Beta"))
        self.assertEqual(
            self.conn.execute("SELECT u.uuid AS open_item_id FROM open_items o JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal WHERE o.open_item_name=?",
                              ("Alpha",)).fetchall(), [])

    def test_rename_to_taken_name_duplicate(self):
        self.verb("open_item", action="put", name="Alpha")
        oid = self.verb("open_item", action="put", name="Beta")["open_item_id"]
        # case-insensitive duplicate check, as chain_put
        self.expect_error("duplicate_name", "open_item",
                          action="put", open_item_id=oid, name="alpha")
        self.assertEqual(self.conn.execute(
            "SELECT u.uuid AS open_item_id FROM open_items o JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal WHERE o.open_item_name=?", ("Beta",)).fetchall()[0]["open_item_id"],
            oid)

    def test_case_variant_of_own_name_is_not_a_rename(self):
        oid = self.verb("open_item", action="put", name="Alpha")["open_item_id"]
        res = self.verb("open_item", action="put", open_item_id=oid, name="alpha")
        self.assertEqual(res["name"], "Alpha")
        self.assertEqual(len(self.conn.execute(
            "SELECT u.uuid AS open_item_id FROM open_items o JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal").fetchall()), 1)


class PutClearing(QatenaTestCase):
    def test_explicit_null_clears_stored_fields(self):
        oid = self.verb("open_item", action="put", name="Alpha", text="body",
                        current=3, due="2026-12-01")["open_item_id"]
        res = self.verb("open_item", action="put", open_item_id=oid,
                        text=None, current=None, due=None)
        self.assertNotIn("text", res)
        self.assertNotIn("freeform_current", res)
        self.assertNotIn("freeform_due", res)
        row = self.conn.execute(
            "SELECT open_item_body, freeform_current, freeform_due FROM open_items WHERE open_item_uuid_ordinal=(SELECT uuid_ordinal FROM uuids WHERE uuid=?)",
            (oid,)).fetchone()
        self.assertEqual((row["open_item_body"], row["freeform_current"], row["freeform_due"]),
                         (None, None, None))

    def test_absent_fields_left_unchanged(self):
        oid = self.verb("open_item", action="put", name="Alpha",
                        text="body", total=7)["open_item_id"]
        res = self.verb("open_item", action="put", open_item_id=oid, state="shelved")
        self.assertEqual(res["text"], "body")
        self.assertEqual(res["freeform_total"], 7)
        self.assertEqual(res["state"], "shelved")

    def test_explicit_null_on_already_null_field_is_noop(self):
        self.attach_sidecar()
        oid = self.verb("open_item", action="put", name="Alpha")["open_item_id"]
        res = self.verb("open_item", action="put", open_item_id=oid, text=None)
        # nothing changed: a zero-event write, no updated bump
        self.assertEqual(self.history_ref_rows(res["write_id"]), [])


class PutNoOp(QatenaTestCase):
    def test_noop_put_does_not_bump_updated(self):
        self.attach_sidecar()
        oid = self.verb("open_item", action="put", name="Alpha")["open_item_id"]
        before = self.conn.execute(
            "SELECT updated FROM open_items WHERE open_item_uuid_ordinal=(SELECT uuid_ordinal FROM uuids WHERE uuid=?)", (oid,)).fetchone()["updated"]
        res = self.verb("open_item", action="put", open_item_id=oid)  # true no-op
        after = self.conn.execute(
            "SELECT updated FROM open_items WHERE open_item_uuid_ordinal=(SELECT uuid_ordinal FROM uuids WHERE uuid=?)", (oid,)).fetchone()["updated"]
        self.assertEqual(before, after)
        # the put still carries its minted write_id, but a no-op stores no
        # event rows: the stored-write count stays flat at the mint's one
        self.assertEqual(self.log_count(), 1)
        self.assertEqual(self.history_ref_rows(res["write_id"]), [])
        # Phase 2 visit 2 (wide snapshot): a no-op put mints no family
        # row either (no main row to anchor it) -- only the mint's
        # single row, the complete post-put image (name + the effective
        # state; everything else NULL)
        self.assertEqual(
            self.open_item_family_rows(),
            [(1, "Alpha", "open", None, None, None,
              None, None, None, None, None)])
        # the double anchor: the family row's write_id = the request
        # that minted its anchor main row
        self.assertEqual(
            self.open_item_family_write_ids(),
            [self.sidecar_history_rows(oid)[0][1]])

    def test_field_change_bumps_updated_and_mints_the_row_event(self):
        self.attach_sidecar()
        oid = self.verb("open_item", action="put", name="Alpha")["open_item_id"]
        before = self.conn.execute(
            "SELECT updated FROM open_items WHERE open_item_uuid_ordinal=(SELECT uuid_ordinal FROM uuids WHERE uuid=?)", (oid,)).fetchone()["updated"]
        time.sleep(0.002)  # ensure a strictly later nanosecond
        res = self.verb("open_item", action="put", open_item_id=oid, state="shelved")
        after = self.conn.execute(
            "SELECT updated FROM open_items WHERE open_item_uuid_ordinal=(SELECT uuid_ordinal FROM uuids WHERE uuid=?)", (oid,)).fetchone()["updated"]
        self.assertGreater(after, before)
        # a field change mints ONE event for the modified row -- Phase 2
        # visit 2: the put's value slots carry the spin-out stamp (the
        # wide-snapshot payload lives in historical_open_items)
        self.assertEqual(
            self.sidecar_rev_rows(oid)[-1],
            ("open_item / put", oid, "[PHASE 2][COMPLETE]",
             "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"))
        # wide snapshot: one row per claiming put, the complete post-put
        # image (the update's row carries the name + the new state --
        # everything else stayed NULL)
        self.assertEqual(
            self.open_item_family_rows(),
            [(1, "Alpha", "open", None, None, None,
              None, None, None, None, None),
             (2, "Alpha", "shelved", None, None, None,
              None, None, None, None, None)])


class Delete(QatenaTestCase):
    def _item_with_incoming(self):
        oid = self.verb("open_item", action="put", name="Alpha")["open_item_id"]
        cid = self.verb("chain_put", name="Forge")["chain_id"]
        self.verb("reblade_put", src=cid, dst=oid, kind="see")  # incoming
        return oid, cid

    def test_delete_by_id_reports_incoming(self):
        oid, _cid = self._item_with_incoming()
        res = self.verb("open_item", action="delete", open_item_id=oid)
        self.assertEqual(res["open_item_id"], oid)
        self.assertEqual(res["name"], "Alpha")
        self.assertEqual(len(res["incoming"]), 1)
        self.assertEqual(res["incoming"][0]["kind"], "see")
        self.assertIn("write_id", res)
        self.expect_error("not_found", "get", id=oid)  # row gone
        self.assertEqual(len(self.reblades(dst_uuid=oid)), 1)  # preserved

    def test_delete_by_name_case_insensitive(self):
        oid, _cid = self._item_with_incoming()
        res = self.verb("open_item", action="delete", name="alpha")
        self.assertEqual(res["open_item_id"], oid)
        self.expect_error("not_found", "get", id=oid)

    def test_delete_removes_outgoing_keeps_incoming(self):
        oid, cid = self._item_with_incoming()
        other = self.verb("chain_put", name="Voyager")["chain_id"]
        self.verb("reblade_put", src=oid, dst=other, kind="source")  # outgoing
        self.verb("open_item", action="delete", open_item_id=oid)
        self.assertEqual(self.pkeys(), {(cid, oid, "see")})

    def test_delete_unresolvable_not_found(self):
        self.expect_error("not_found", "open_item",
                          action="delete", open_item_id=new_uuid7())
        self.expect_error("not_found", "open_item",
                          action="delete", name="Nobody")
        self.expect_error("not_found", "open_item", action="delete")


class Timeline(QatenaTestCase):
    """open_item events (SPEC 3.17, per-row grain): a modified open_items
    row mints exactly ONE history_id, whatever the optional fields carry.
    Phase 2 visit 2 (ruled 2026-12-05, wide snapshot): the put's main
    row carries the spin-out stamp in its value slots -- the payload
    lives in the sidecar's historical_open_items, one row per claiming
    put: the complete post-put image of the row's ten content columns,
    1:1 with the main row via the history_id PK, double-anchored on the
    request's write_id (a regular column); cleared columns are NULL as
    stored. A delete mints no family row and its row carries the
    family stamp (the delete token joins the stamping lifecycle,
    ruled 2026-12-05); a no-op put mints nothing at all. The full
    2^10 optional-field permutation (incl. the family-row counts) is
    covered by RowGrainPermutation."""

    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def test_mint_mints_exactly_one_row_event(self):
        before = self.log_count()
        res = self.verb("open_item", action="put", name="Alpha")
        self.assertEqual(self.log_count(), before + 1)
        # a name-only mint mints exactly the one row event -- Phase 2
        # visit 2: the value slots carry the spin-out stamp (the payload
        # lives in historical_open_items)
        self.assertEqual(
            self.sidecar_rev_rows(res["open_item_id"]),
            [("open_item / put", res["open_item_id"],
              "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        self.assertEqual(
            self.history_ref_rows(res["write_id"]),
            [(1, res["write_id"], 1, res["open_item_id"])])
        # the family row: the complete post-put image (name + the
        # effective state default; the rest NULL), anchored on the main
        # row's history_ordinal, double-anchored on the request's write_id
        self.assertEqual(
            self.open_item_family_rows(1),
            [(1, "Alpha", "open", None, None, None,
              None, None, None, None, None)])
        self.assertEqual(
            self.open_item_family_write_ids(1),
            [res["write_id"]])
        # a mint with freeform fields is still exactly one event
        res2 = self.verb("open_item", action="put", name="Track",
                         text="body", state="shelved", current=3)
        self.assertEqual(self.log_count(), before + 2)
        self.assertEqual(
            self.sidecar_rev_rows(res2["open_item_id"]),
            [("open_item / put", res2["open_item_id"],
              "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        # family row: the complete post-put image (name, the supplied
        # state, text, freeform_current; the rest NULL)
        self.assertEqual(
            self.open_item_family_rows(2),
            [(2, "Track", "shelved", "body", 3, None, None,
              None, None, None, None)])
        self.assertEqual(
            self.open_item_family_write_ids(2),
            [res2["write_id"]])

    def test_update_mints_exactly_one_row_event(self):
        oid = self.verb("open_item", action="put", name="Alpha")["open_item_id"]
        before = self.log_count()
        # a non-rename update (several fields changing at once) is still
        # ONE event for the row -- the value slots carry the spin-out
        # stamp; the per-column delta is the family rows
        res = self.verb("open_item", action="put", open_item_id=oid, state="shelved",
                        text="body", current=3)
        self.assertEqual(self.log_count(), before + 1)
        self.assertEqual(
            self.sidecar_rev_rows(oid)[-1],
            ("open_item / put", oid, "[PHASE 2][COMPLETE]",
             "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"))
        self.assertEqual(
            self.history_ref_rows(res["write_id"]),
            [(2, res["write_id"], 1, oid)])
        # the family row: the complete post-put image (the changed
        # columns plus the name, which stayed put), anchored on the
        # main row's history_ordinal
        self.assertEqual(
            self.open_item_family_rows(2),
            [(2, "Alpha", "shelved", "body", 3, None, None,
              None, None, None, None)])
        self.assertEqual(
            self.open_item_family_write_ids(2),
            [res["write_id"]])
        # a rename (with a second field changing) is the same one row
        # event carrying the name delta -- family rows name + total
        res2 = self.verb("open_item", action="put", open_item_id=oid, name="Beta",
                         total=7)
        self.assertEqual(self.log_count(), before + 2)
        self.assertEqual(
            self.sidecar_rev_rows(oid)[-1],
            ("open_item / put", oid, "[PHASE 2][COMPLETE]",
             "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"))
        # family row: the complete post-put image (the rename + the new
        # total over the prior state)
        self.assertEqual(
            self.open_item_family_rows(3),
            [(3, "Beta", "shelved", "body", 3, None, 7,
              None, None, None, None)])
        self.assertEqual(
            self.open_item_family_write_ids(3),
            [res2["write_id"]])

    def test_clearing_fields_mints_family_row_with_nulls(self):
        # explicit-null clears are row modifications: the family row is
        # the complete post-put image with the cleared columns NULL
        oid = self.verb("open_item", action="put", name="Alpha",
                        text="body", current=3)["open_item_id"]
        self.verb("open_item", action="put", open_item_id=oid,
                  text=None, current=None)
        self.assertEqual(
            self.open_item_family_rows(2),
            [(2, "Alpha", "open", None, None, None, None,
              None, None, None, None)])

    def test_mint_explicit_null_records_null_in_snapshot(self):
        # a supplied explicit null on a mint establishes no value (the
        # column is not live): the snapshot records the column as NULL,
        # exactly as if it had been absent
        oid = self.verb("open_item", action="put", name="Alpha",
                        text=None)["open_item_id"]
        self.assertEqual(
            self.open_item_family_rows(1),
            [(1, "Alpha", "open", None, None, None, None,
              None, None, None, None)])
        self.assertIsNone(
            self.conn.execute(
                "SELECT open_item_body FROM open_items WHERE open_item_uuid_ordinal=(SELECT uuid_ordinal FROM uuids WHERE uuid=?)", (oid,),
            ).fetchone()["open_item_body"])

    def test_delete_mints_one_stamped_event(self):
        oid = self.verb("open_item", action="put", name="Alpha",
                        text="body", current=3)["open_item_id"]
        before = self.log_count()
        res = self.verb("open_item", action="delete", open_item_id=oid)
        self.assertEqual(self.log_count(), before + 1)
        # the deleted row is ONE event -- STAMPED like the family's put
        # (the delete token joins the family's stamping lifecycle,
        # ruled 2026-12-05) and no family rows
        self.assertEqual(
            self.sidecar_rev_rows(oid)[-1],
            ("open_item / delete", oid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"))
        self.assertEqual(
            self.history_ref_rows(res["write_id"]),
            [(2, res["write_id"], 1, oid)])
        self.assertEqual(self.open_item_family_rows(2), [])


class RowGrainPermutation(QatenaTestCase):
    """The per-row ruling, exhaustively: for EVERY presence/absence
    permutation of the open_item optional fields (name, state, text,
    current, pending, total, next, last, due, priority -- 2^10), a
    successful open_item write request that modifies a row mints exactly
    ONE history_id; a rejected or no-op request mints none. open_item is
    excluded from batching, so this is the whole combinatorial surface.
    Invariant asserted globally per test: history rows minted == the
    count of successful write requests that actually wrote (a put that
    mints or changes, a delete). Two passes: a simple walk down the
    optional fields one at a time (test_*_field_walk) verifies the basic
    shape; the full 2^10 permutation (test_*_permutation) extends it."""

    FIELDS = ("name", "state", "text", "current", "pending", "total",
              "next", "last", "due", "priority")

    # the tuple stays VALUE-shaped: the live read goes through vOpen_items
    # (the `v<Table>` view convention, user ruling 2026-12-19), which
    # denormalizes the state ordinal to the register's TEXT under
    # `open_item_state`
    FAMILY_COLS = ("open_item_name", "open_item_state", "open_item_body", "freeform_current",
                   "freeform_pending", "freeform_total", "freeform_next",
                   "freeform_last", "freeform_due", "freeform_priority")

    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def _live_row(self, oid):
        """The item's family columns as a live row (FAMILY_COLS order)."""
        return self.conn.execute(
            "SELECT " + ", ".join(self.FAMILY_COLS) +
            " FROM vOpen_items WHERE open_item_id=?", (oid,)).fetchone()

    def _family_row_for(self, hid, live):
        """The family row a put claims for one item (wide snapshot):
        the complete post-put image of the ten content columns in
        FAMILY_COLS order, anchored on hid -- the same image for a mint
        (the established columns over NULL) and for an update (the
        changed columns over the pre-put values)."""
        return (hid,) + tuple(live)

    def _values(self, i):
        """Per-combination values: every present field is a guaranteed
        change against whatever is stored (unique per combination index;
        state alternates so each supplier differs from its predecessor)."""
        return {
            "name": f"perm-{i:04d}",
            "state": "shelved" if i % 2 == 0 else "resolved",
            "text": f"t-{i:04d}",
            "current": 100 + i,
            "pending": 200 + i,
            "total": 300 + i,
            "next": f"n-{i:04d}",
            "last": f"l-{i:04d}",
            "due": f"d-{i:04d}",
            "priority": f"p-{i:04d}",
        }

    def _combos(self):
        for i, present in enumerate(itertools.product(
                (False, True), repeat=len(self.FIELDS))):
            yield i, dict(zip(self.FIELDS, present))

    def test_mint_field_walk(self):
        # pass 1: a simple walk down the optional fields, one at a time
        # -- every mint is exactly ONE row event, whatever the single
        # supplied field is
        for i, f in enumerate(f for f in self.FIELDS if f != "name"):
            name = f"walk-{i:02d}"
            oid = self.verb("open_item", action="put", name=name,
                            **{f: self._values(i)[f]})["open_item_id"]
            self.assertEqual(
                [tuple(r[3:8]) for r in self.sidecar_history_rows(oid)],
                [("open_item / put", oid, "[PHASE 2][COMPLETE]",
                  "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        self.assertEqual(len(self.sidecar_history_rows()),
                         len(self.FIELDS) - 1)

    def test_update_field_walk(self):
        # pass 1: seed one row, then change ONE optional field at a
        # time -- every modifying update is exactly ONE row event
        oid = self.insert_open_item("walk")  # direct SQL: no timeline rows
        for i, f in enumerate(f for f in self.FIELDS if f != "name"):
            res = self.verb("open_item", action="put", open_item_id=oid,
                            **{f: self._values(i)[f]})
            rows = self.sidecar_history_rows(oid)
            self.assertEqual(len(rows), i + 1)
            self.assertEqual(
                (rows[-1][3], rows[-1][4], rows[-1][5], rows[-1][6],
                 rows[-1][7]),
                ("open_item / put", oid, "[PHASE 2][COMPLETE]",
                 "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"))
        self.assertEqual(len(self.sidecar_history_rows()),
                         len(self.FIELDS) - 1)

    def test_mint_permutation(self):
        successful = 0
        for i, present in self._combos():
            vals = self._values(i)
            args = {f: vals[f] for f in self.FIELDS if present[f]}
            before = len(self.sidecar_history_rows())
            if not present["name"]:
                # hard guard: a nameless put (no id) never mints
                self.expect_error("validation_failed", "open_item",
                                  action="put", **args)
                self.assertEqual(len(self.sidecar_history_rows()), before)
            else:
                res = self.verb("open_item", action="put", **args)
                self.assertIs(res["created"], True)
                # exactly one row event, whatever the optional fields
                # carry: the value slots carry the Phase 2 spin-out
                # stamp (the payload lives in historical_open_items)
                rows = self.sidecar_history_rows(res["open_item_id"])
                self.assertEqual(
                    [tuple(r[3:8]) for r in rows],
                    [("open_item / put", res["open_item_id"],
                      "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
                      "[PHASE 2][COMPLETE]")])
                # the 1:1 mirror: one ref for the request's write_id
                self.assertEqual(
                    self.history_ref_rows(res["write_id"]),
                    [(rows[0][0], res["write_id"], 1, res["open_item_id"])])
                # Phase 2 visit 2 (wide snapshot): the family row is the
                # complete post-put image, 1:1 with the main row,
                # double-anchored on the request's write_id
                self.assertEqual(
                    self.open_item_family_rows(rows[0][0]),
                    [self._family_row_for(rows[0][0],
                                          self._live_row(res["open_item_id"]))])
                self.assertEqual(
                    self.open_item_family_write_ids(rows[0][0]),
                    [res["write_id"]])
                successful += 1
        # the invariant: history rows == successful writing requests
        # (512 name-carrying permutations; the 512 nameless ones are
        # rejected)
        self.assertEqual(successful, 2 ** (len(self.FIELDS) - 1))
        self.assertEqual(len(self.sidecar_history_rows()), successful)
        self.assertEqual(len(self.history_ref_rows()), successful)
        self.assertEqual(self.log_count(), successful)

    def test_update_permutation(self):
        oid = self.insert_open_item("seed")  # direct SQL: no timeline rows
        cur_name = "seed"
        successful = 0
        for i, present in self._combos():
            vals = self._values(i)
            args = {f: vals[f] for f in self.FIELDS if present[f]}
            before = len(self.sidecar_history_rows())
            fam_before = len(self.open_item_family_rows())
            res = self.verb("open_item", action="put", open_item_id=oid, **args)
            if not any(present.values()):
                # the empty combination: a true no-op -- success, zero
                # events (the write_id is minted-but-unrecorded) and
                # zero family rows
                self.assertEqual(len(self.sidecar_history_rows()), before)
                self.assertEqual(self.history_ref_rows(res["write_id"]), [])
                self.assertEqual(len(self.open_item_family_rows()),
                                 fam_before)
            else:
                rows = self.sidecar_history_rows(oid)
                # exactly one row event per modified row -- the value
                # slots carry the Phase 2 spin-out stamp
                self.assertEqual(len(rows), before + 1)
                self.assertEqual(
                    (rows[-1][3], rows[-1][4], rows[-1][5], rows[-1][6],
                     rows[-1][7]),
                    ("open_item / put", oid, "[PHASE 2][COMPLETE]",
                     "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"))
                self.assertEqual(
                    self.history_ref_rows(res["write_id"]),
                    [(rows[-1][0], res["write_id"], 1, oid)])
                # Phase 2 visit 2 (wide snapshot): the family row is the
                # complete post-put image (unchanged columns carry their
                # pre-put values), 1:1 with the claiming main row,
                # double-anchored on the request's write_id
                self.assertEqual(
                    self.open_item_family_rows(rows[-1][0]),
                    [self._family_row_for(rows[-1][0],
                                          self._live_row(oid))])
                self.assertEqual(
                    self.open_item_family_write_ids(rows[-1][0]),
                    [res["write_id"]])
                if present["name"]:
                    cur_name = vals["name"]
                successful += 1
        # the invariant: 1023 of the 1024 permutations modify the row
        # (only the empty one is a no-op)
        self.assertEqual(successful, 2 ** len(self.FIELDS) - 1)
        self.assertEqual(len(self.sidecar_history_rows()), successful)
        self.assertEqual(len(self.history_ref_rows()), successful)
        self.assertEqual(self.log_count(), successful)

    def test_delete_permutation(self):
        # a fully-populated row (every field present on the mint): one
        # event for the mint, one stamped event for the delete
        res = self.verb("open_item", action="put", **self._values(0))
        self.assertEqual(len(self.sidecar_history_rows(res["open_item_id"])), 1)
        # Phase 2 visit 2 (wide snapshot): the mint's family row = the
        # complete post-put image (ONE row, whatever the fields carry);
        # the delete mints none
        fam = self.open_item_family_rows()
        self.assertEqual(len(fam), 1)
        resd = self.verb("open_item", action="delete", open_item_id=res["open_item_id"])
        rows = self.sidecar_history_rows(res["open_item_id"])
        self.assertEqual(
            [tuple(r[3:8]) for r in rows],
            [("open_item / put", res["open_item_id"], "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"),
             ("open_item / delete", res["open_item_id"], "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")]
)
        self.assertEqual(
            self.history_ref_rows(resd["write_id"]),
            [(rows[-1][0], resd["write_id"], 1, res["open_item_id"])])
        self.assertEqual(self.open_item_family_rows(), fam)
        # delete by name: the same one-event grain
        oid2 = self.verb("open_item", action="put", name="Vestige")["open_item_id"]
        fam2 = self.open_item_family_rows()
        self.assertEqual(len(fam2), 2)  # + the name-only mint's row
        resd2 = self.verb("open_item", action="delete", name="Vestige")
        rows2 = self.sidecar_history_rows(oid2)
        self.assertEqual(
            [tuple(r[3:8]) for r in rows2],
            [("open_item / put", oid2, "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"),
             ("open_item / delete", oid2, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")]
)
        self.assertEqual(
            self.history_ref_rows(resd2["write_id"]),
            [(rows2[-1][0], resd2["write_id"], 1, oid2)])
        self.assertEqual(self.open_item_family_rows(), fam2)
        # absent targets: rejected, no rows
        before = len(self.sidecar_history_rows())
        self.expect_error("not_found", "open_item", action="delete",
                          open_item_id=new_uuid7())
        self.expect_error("not_found", "open_item", action="delete",
                          name="Nobody")
        self.assertEqual(len(self.sidecar_history_rows()), before)


class ReadsRoundTrip(QatenaTestCase):
    def test_get_list_search_see_open_item(self):
        res = self.verb("open_item", action="put", name="Anvil work",
                        text="hammer time")
        g = self.verb("get", id=res["open_item_id"])
        self.assertEqual(g["name"], "Anvil work")
        self.assertEqual(g["text"], "hammer time")
        lst = self.verb("list", space="open_item")
        self.assertEqual([r["name"] for r in lst["items"]], ["Anvil work"])
        s = self.verb("search", probes=["Anvil"], spaces=["open_item"])["hits"]
        self.assertEqual([(h["space"], h["id"]) for h in s],
                         [("open_item", res["open_item_id"])])
        # a deleted item leaves all read spaces
        self.verb("open_item", action="delete", open_item_id=res["open_item_id"])
        self.assertEqual(self.verb("list", space="open_item")["items"], [])
