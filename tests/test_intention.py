"""intention tool (SPEC 3.21): the write surface for the intention space.
Actions: put | rename | detach | attach | move | delete; the latter five
address existing intentions. Every call returns exactly one minted
write_id (SPEC 3.17 three-id model); a no-op put/rename/detach/attach/move
is a zero-event write (id minted-but-unrecorded) and bumps nothing. The
tool never touches any chain's content (blades, name); membership is
its only chain-side effect. Events: put mints the name on a fresh mint
(a first appearance is a change); an update that modifies the row
(incl. refining-variable-only, no_autolink) mints exactly ONE O1 event
(identity field, old == new); rename mints the name old->new; detach
mints the membership-event row UNDER THE INTENTION (the subject,
ruling 2026-12-06; the chain's name -> NULL); attach mints the mirror
membership-event row (NULL -> the chain's name -- the same ruling,
symmetric); move mints ONE row per moved chain (subject = the SOURCE
intention, ruled 2026-12-06); delete mints one forensic row (the J6
precedent) and is gated while member chains OR ruling parents exist
(user ruling 2026-12-18: intentions are valid ruling carriers -- the
member-chains check runs first). The visit-3 spin-out (put + rename + detach + attach + move
+ delete, ruled 2026-12-06): all of those rows carry the stamp in their
value slots -- the put/rename payloads live in
historical_intentions (the wide snapshot: name + no_autolink),
the detach/attach chain endpoint rides historical_chain_intention_map
(chain_id), the move's two non-subject endpoints (the mover + the
destination) ride historical_intention_moves; delete mints NO family row
(replay re-fires it by uuid off the anchor). attach is a user-callable
action (user ruling 2026-12-06: any recorded op needs a visible tool
surface); the chain_put ride-along's attach mint is a later step."""
import unittest

from qatena.uuid7 import new_uuid7

from helpers import QatenaTestCase, ISO_RE


def sid_of(case, name):
    return case.conn.execute(
        "SELECT intention_id FROM vIntentions WHERE intention_name = ?", (name,)).fetchone()["intention_id"]


class Put(QatenaTestCase):
    def test_mint_created_true_defaults_B_0(self):
        self.attach_sidecar()
        before = self.log_count()
        res = self.verb("intention", action="put", name="Vault")
        self.assertTrue(res["created"])
        self.assertEqual(res["name"], "Vault")
        self.assertEqual(res["no_autolink"], 0)
        self.assertIn("write_id", res)
        self.assertRegex(res["updated"], ISO_RE)
        self.assertEqual(self.log_count(), before + 1)
        # a fresh mint mints the name row (a first appearance is a
        # change); the visit-3 spin-out STAMPS the value slots -- the
        # payload (name + no_autolink: the row's entire content
        # surface) lives in historical_intentions
        self.assertEqual(
            self.sidecar_rev_rows(res["intention_id"]),
            [("intention / put", res["intention_id"], "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        # the family row: the post-mint image, anchored on the main
        # row's history_ordinal, double-anchored on the request's write_id
        self.assertEqual(self.intention_family_rows(1),
                         [(1, "Vault", 0)])
        self.assertEqual(self.intention_family_write_ids(1),
                         [res["write_id"]])

    def test_supplied_no_autolink_honored_at_mint(self):
        res = self.verb("intention", action="put", name="Vault",
                        no_autolink=1)
        self.assertTrue(res["created"])
        self.assertEqual(res["no_autolink"], 1)

    def test_found_created_false_idempotent_no_clobber(self):
        self.attach_sidecar()
        sid = self.insert_section("Vault", no_autolink=1)
        before = self.log_count()
        res = self.verb("intention", action="put", name="Vault")
        self.assertFalse(res["created"])  # the marker is ALWAYS on name-addressed
        self.assertEqual(res["intention_id"], sid)
        self.assertEqual(res["no_autolink"], 1)  # not supplied: untouched
        # a no-op put still carries its minted write_id, but stores no
        # event rows: the stored-write count stays flat
        self.assertIn("write_id", res)
        self.assertEqual(self.log_count(), before)
        self.assertEqual(self.history_ref_rows(res["write_id"]), [])

    def test_found_updates_only_supplied_fields(self):
        self.attach_sidecar()
        sid = self.insert_section("Vault")
        res = self.verb("intention", action="put", name="Vault", no_autolink=1)
        self.assertFalse(res["created"])
        self.assertEqual(res["no_autolink"], 1)
        # an update that touches only no_autolink (name unchanged) is
        # still a MODIFIED ROW: it claims exactly ONE event, O1 shape --
        # the identity field, old == new (full-bijection ruling); the
        # visit-3 spin-out stamps the row, the post-image (the new
        # no_autolink) riding the family table
        self.assertEqual(
            self.history_ref_rows(res["write_id"]),
            [(1, res["write_id"], 1, sid)])
        self.assertEqual(
            self.sidecar_rev_rows(sid)[-1],
            ("intention / put", sid, "[PHASE 2][COMPLETE]",
             "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"))
        self.assertEqual(self.intention_family_rows(1),
                         [(1, "Vault", 1)])

    def test_same_value_update_is_noop(self):
        self.attach_sidecar()
        self.insert_section("Vault")
        res = self.verb("intention", action="put", name="Vault",
                        no_autolink=0)
        self.assertEqual(self.history_ref_rows(res["write_id"]), [])

    def test_id_takes_precedence_and_must_agree_with_name(self):
        sid = self.insert_section("Vault")
        res = self.verb("intention", action="put", intention_id=sid, name="Vault",
                        no_autolink=1)
        self.assertEqual(res["intention_id"], sid)
        self.assertEqual(res["no_autolink"], 1)
        # the created marker rides the name-addressed response ONLY: an
        # id-addressed put carries the ISO created timestamp, not the bool
        self.assertIsInstance(res["created"], str)
        self.assertRegex(res["created"], ISO_RE)

    def test_id_with_differing_name_validation_failed(self):
        sid = self.insert_section("Vault")
        self.expect_error("validation_failed", "intention",
                          action="put", intention_id=sid, name="Other", no_autolink=1)
        self.assertEqual(self.section_no_autolink("Vault"), 0)  # untouched

    def test_nameless_put_unknown_id_not_found_never_mints(self):
        self.expect_error("not_found", "intention",
                          action="put", intention_id=new_uuid7())
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) c FROM intentions").fetchone()["c"], 0)

    def test_no_id_no_name_validation_failed(self):
        self.expect_error("validation_failed", "intention", action="put")

    def test_bad_no_autolink_validation_failed(self):
        self.expect_error("validation_failed", "intention",
                          action="put", name="Vault", no_autolink=2)
        self.assertEqual(self.section_no_autolink("Vault"), None)

    def test_no_autolink_1_excluded_from_alias_registry(self):
        from qatena.autolink import load_aliases
        self.verb("intention", action="put", name="Vault", no_autolink=1)
        self.verb("intention", action="put", name="Depot")
        names = {(a["alias"], a["space"]) for a in load_aliases(self.conn)}
        self.assertNotIn(("Vault", "intention"), names)
        self.assertIn(("Depot", "intention"), names)


class Rename(QatenaTestCase):
    def test_success_membership_and_flags_travel(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["chain_id"]
        self.verb("intention", action="put", name="Vault", no_autolink=1)
        sid = sid_of(self, "Vault")
        before = self.log_count()
        res = self.verb("intention", action="rename", intention_id=sid, new_name="Depot")
        self.assertEqual(res["intention_id"], sid)
        self.assertEqual(res["name"], "Depot")
        self.assertEqual(res["no_autolink"], 1)  # the flag travels
        self.assertEqual(self.section_names(cid), ["Depot"])  # membership travels
        self.assertEqual(self.chain_ids("Alpha"), [cid])  # chains never touched
        self.assertEqual(self.log_count(), before + 1)
        # the rename mints the name row on the intention's uuid (the
        # chain_put upsert's own name row precedes it); visit-3
        # spin-out: the row carries the stamp, the post-image (the new
        # name + the traveling flag) rides the family table
        self.assertEqual(
            self.sidecar_rev_rows(sid)[-1],
            ("intention / rename", sid, "[PHASE 2][COMPLETE]",
             "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"))
        self.assertEqual(self.intention_family_rows(),
                         [(1, "Vault", 0), (4, "Vault", 1),
                          (5, "Depot", 1)])

    def test_by_name(self):
        self.insert_section("Vault")
        res = self.verb("intention", action="rename", name="Vault",
                        new_name="Depot")
        self.assertEqual(res["name"], "Depot")
        self.assertIsNone(self.section_no_autolink("Vault"))  # old name gone
        self.assertEqual(self.section_no_autolink("Depot"), 0)

    def test_duplicate_name_rejected(self):
        self.insert_section("Vault")
        self.insert_section("Depot")
        err = self.expect_error("duplicate_name", "intention",
                                action="rename", name="Vault", new_name="Depot")
        self.assertIn("Depot", err.message)  # the collision is named
        self.assertEqual(self.section_no_autolink("Vault"), 0)  # unchanged

    def test_case_insensitive_collision_rejected(self):
        self.insert_section("Vault")
        self.insert_section("DEPOT")
        self.expect_error("duplicate_name", "intention",
                          action="rename", name="Vault", new_name="depot")

    def test_onto_own_name_is_noop_write(self):
        self.attach_sidecar()
        self.insert_section("Vault")
        before = self.log_count()
        res = self.verb("intention", action="rename", name="Vault",
                        new_name="vault")
        self.assertEqual(res["name"], "Vault")  # stored name unchanged
        # a rename onto the own name is a zero-event write: id + nothing
        self.assertIn("write_id", res)
        self.assertEqual(self.log_count(), before)
        self.assertEqual(self.history_ref_rows(res["write_id"]), [])

    def test_missing_new_name_validation_failed(self):
        self.insert_section("Vault")
        self.expect_error("validation_failed", "intention",
                          action="rename", name="Vault")

    def test_unknown_not_found(self):
        self.expect_error("not_found", "intention",
                          action="rename", name="Nobody", new_name="X")
        self.expect_error("not_found", "intention",
                          action="rename", intention_id=new_uuid7(), new_name="X")

    def test_no_address_not_found(self):
        self.expect_error("not_found", "intention",
                          action="rename", new_name="X")


class Detach(QatenaTestCase):
    def test_member_detaches_and_moves_chain_updated(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["chain_id"]
        sid = sid_of(self, "Vault")
        before = self.log_count()
        res = self.verb("intention", action="detach", name="Vault",
                        chain="Alpha")
        self.assertTrue(res["detached"])
        self.assertEqual(res["intention_id"], sid)
        self.assertEqual(self.section_names(cid), [])  # membership gone
        self.assertEqual(self.log_count(), before + 1)
        # an actual detach mints the membership-event row UNDER THE
        # INTENTION (the subject, ruling 2026-12-06); the visit-3
        # spin-out stamps the row -- the chain endpoint (chain_id)
        # rides the map table; the intention's entity row is untouched
        self.assertEqual(
            self.sidecar_rev_rows(sid)[-1],
            ("intention / detach", sid, "[PHASE 2][COMPLETE]",
             "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"))
        self.assertEqual(self.intention_map_rows(4), [(4, cid)])
        self.assertEqual(self.intention_map_write_ids(4),
                         [res["write_id"]])
        # the tool never touches chain content
        self.assertEqual(self.verb("chain_put", name="Alpha")["chain_id"], cid)

    def test_by_ids(self):
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["chain_id"]
        res = self.verb("intention", action="detach", intention_id=sid_of(self, "Vault"),
                        chain=cid)
        self.assertTrue(res["detached"])
        self.assertEqual(self.section_names(cid), [])

    def test_nonmember_is_idempotent_noop(self):
        self.attach_sidecar()
        self.insert_section("Vault")
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        before = self.log_count()
        res = self.verb("intention", action="detach", name="Vault",
                        chain="Alpha")
        self.assertFalse(res["detached"])
        # a no-op still carries its minted write_id; it mints no event
        # rows, stores no stored write, and bumps nothing
        self.assertEqual(self.log_count(), before)
        self.assertEqual(self.history_ref_rows(res["write_id"]), [])
        self.assertEqual(self.section_names(cid), [])

    def test_missing_chain_validation_failed(self):
        self.insert_section("Vault")
        self.expect_error("validation_failed", "intention",
                          action="detach", name="Vault")

    def test_unknown_intention_not_found(self):
        self.verb("chain_put", name="Alpha")
        self.expect_error("not_found", "intention",
                          action="detach", name="Nobody", chain="Alpha")

    def test_unresolvable_chain_not_found(self):
        self.insert_section("Vault")
        self.expect_error("not_found", "intention",
                          action="detach", name="Vault", chain="Nobody")


class Attach(QatenaTestCase):
    def test_nonmember_attaches_and_moves_chain_updated(self):
        self.attach_sidecar()
        self.insert_section("Vault")
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        sid = sid_of(self, "Vault")
        before = self.log_count()
        res = self.verb("intention", action="attach", name="Vault",
                        chain="Alpha")
        self.assertTrue(res["attached"])
        self.assertEqual(res["intention_id"], sid)
        self.assertEqual(self.section_names(cid), ["Vault"])  # membership added
        self.assertEqual(self.log_count(), before + 1)
        # an actual attach mints the membership-event row UNDER THE
        # INTENTION (the subject, ruling 2026-12-06 -- symmetric with
        # detach); the visit-3 spin-out stamps the row -- the chain
        # endpoint (chain_id) rides the map table; the intention's
        # entity row is untouched
        self.assertEqual(
            self.sidecar_rev_rows(sid)[-1],
            ("intention / attach", sid, "[PHASE 2][COMPLETE]",
             "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"))
        self.assertEqual(self.intention_map_rows(2), [(2, cid)])
        self.assertEqual(self.intention_map_write_ids(2),
                         [res["write_id"]])
        # the tool never touches chain content
        self.assertEqual(self.verb("chain_put", name="Alpha")["chain_id"], cid)

    def test_by_ids(self):
        self.insert_section("Vault")
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        res = self.verb("intention", action="attach", intention_id=sid_of(self, "Vault"),
                        chain=cid)
        self.assertTrue(res["attached"])
        self.assertEqual(self.section_names(cid), ["Vault"])

    def test_member_is_idempotent_noop(self):
        self.attach_sidecar()
        self.insert_section("Vault")
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["chain_id"]
        before = self.log_count()
        res = self.verb("intention", action="attach", name="Vault",
                        chain="Alpha")
        self.assertFalse(res["attached"])
        # a no-op still carries its minted write_id; it mints no event
        # rows, stores no stored write, and bumps nothing
        self.assertEqual(self.log_count(), before)
        self.assertEqual(self.history_ref_rows(res["write_id"]), [])
        self.assertEqual(self.section_names(cid), ["Vault"])

    def test_missing_chain_validation_failed(self):
        self.insert_section("Vault")
        self.expect_error("validation_failed", "intention",
                          action="attach", name="Vault")

    def test_unknown_intention_not_found(self):
        self.verb("chain_put", name="Alpha")
        self.expect_error("not_found", "intention",
                          action="attach", name="Nobody", chain="Alpha")

    def test_unresolvable_chain_not_found(self):
        self.insert_section("Vault")
        self.expect_error("not_found", "intention",
                          action="attach", name="Vault", chain="Nobody")


class Move(QatenaTestCase):
    """intention / move (ruled 2026-12-06): the membership-side mirror of
    blade_move -- relocates chain membership(s) from the addressed SOURCE
    intention to a destination. Each moved chain mints ONE stamped
    `intention / move` row (subject = the source); the two non-subject
    endpoints (the mover chain_id + the destination to_intention_id) ride
    historical_intention_moves. A to_intention NAME that does not resolve
    is MINTED -- an `intention / put` ride-along emitted BEFORE the move
    rows; an unresolvable ID stays not_found. Edges: to == from is a true
    no-op (moved: 0, nothing bumped); a chain NOT under the source
    deflects not_found ATOMICALLY (one bad chain fails the whole batched
    call, no partial success); a chain ALREADY under the destination is a
    non-blocking dedupe (the detach leg runs, the attach leg no-ops, the
    row still mints)."""

    def test_single_move_existing_destination(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["chain_id"]
        sid = sid_of(self, "Vault")
        mid = self.verb("intention", action="put", name="Mint")["intention_id"]
        # hids so far: 1 put Vault, 2 header Alpha, 3 attach, 4 put Mint
        pre = self.max_history_id()
        self.assertEqual(pre, 4)
        before = self.log_count()
        res = self.verb("intention", action="move", name="Vault",
                        chain="Alpha", to_intention="Mint")
        self.assertEqual(res["moved"], 1)
        self.assertEqual(res["intention_id"], sid)
        self.assertEqual(self.section_names(cid), ["Mint"])
        self.assertEqual(self.log_count(), before + 1)
        # the stamped move row lands UNDER THE SOURCE (the subject); the
        # visit-3 spin-out carries the stamp -- the two non-subject
        # endpoints ride historical_intention_moves
        self.assertEqual(
            self.sidecar_rev_rows(sid)[-1],
            ("intention / move", sid, "[PHASE 2][COMPLETE]",
             "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"))
        hid = pre + 1
        self.assertEqual(self.intention_moves_rows(hid),
                         [(hid, res["write_id"], cid, mid)])
        self.assertEqual(self.intention_moves_write_ids(hid),
                         [res["write_id"]])
        # one row, write_rank_ordinal 1, under the request's write_id
        refs = self.history_ref_rows(res["write_id"])
        self.assertEqual([r[2] for r in refs], [1])
        self.assertEqual([r[3] for r in refs], [sid])
        # the tool never touches chain content
        self.assertEqual(self.verb("chain_put", name="Alpha")["chain_id"], cid)

    def test_batch_move_spans_write_index(self):
        self.attach_sidecar()
        a = self.verb("chain_put", name="Alpha",
                      intentions=[{"name": "Vault"}])["chain_id"]
        b = self.verb("chain_put", name="Beta",
                      intentions=[{"name": "Vault"}])["chain_id"]
        c = self.verb("chain_put", name="Gamma",
                      intentions=[{"name": "Vault"}])["chain_id"]
        self.insert_section("Mint")
        sid = sid_of(self, "Vault")
        mid = sid_of(self, "Mint")
        pre = self.max_history_id()
        res = self.verb("intention", action="move", name="Vault",
                        chain=["Alpha", "Beta", "Gamma"],
                        to_intention="Mint")
        self.assertEqual(res["moved"], 3)
        for cid in (a, b, c):
            self.assertEqual(self.section_names(cid), ["Mint"])
        # the source ends memberless
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM vChain_intention_map "
            "WHERE intention_id = ?", (sid,)).fetchone()[0], 0)
        # N move rows under ONE write_id, write_rank_ordinal spanning 1..N
        refs = self.history_ref_rows(res["write_id"])
        self.assertEqual([r[2] for r in refs], [1, 2, 3])
        self.assertEqual([r[3] for r in refs], [sid, sid, sid])
        rows = self.intention_moves_rows()
        self.assertEqual([r[0] for r in rows], [pre + 1, pre + 2, pre + 3])
        self.assertEqual({r[2] for r in rows}, {a, b, c})
        self.assertTrue(all(r[3] == mid for r in rows))
        self.assertEqual(set(self.intention_moves_write_ids()),
                         {res["write_id"]})

    def test_fresh_destination_mints_put_ride_along_first(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["chain_id"]
        sid = sid_of(self, "Vault")
        pre = self.max_history_id()
        res = self.verb("intention", action="move", name="Vault",
                        chain="Alpha", to_intention="Fresh")
        self.assertEqual(res["moved"], 1)
        self.assertEqual(self.section_names(cid), ["Fresh"])
        fid = sid_of(self, "Fresh")  # the mint landed
        # emission order: the put ride-along (LOWER history_ordinal)
        # precedes the move row -- a reference is never emitted before its
        # referent exists
        put_hid, move_hid = pre + 1, pre + 2
        rows = self.sidecar_history_rows()
        self.assertEqual(rows[put_hid - 1][3], "intention / put")
        self.assertEqual(rows[put_hid - 1][4], fid)
        self.assertEqual(rows[move_hid - 1][3], "intention / move")
        self.assertEqual(rows[move_hid - 1][4], sid)
        self.assertEqual([r[2] for r in
                          self.history_ref_rows(res["write_id"])], [1, 2])
        # the family split: the put's payload rides
        # historical_intentions (the wide snapshot), the move's
        # endpoints ride historical_intention_moves
        self.assertEqual(self.intention_family_rows(put_hid),
                         [(put_hid, "Fresh", 0)])
        self.assertEqual(self.intention_moves_rows(move_hid),
                         [(move_hid, res["write_id"], cid, fid)])

    def test_to_eq_from_is_a_true_noop(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["chain_id"]
        before = self.log_count()
        pre = self.max_history_id()
        bumped = self.conn.execute(
            "SELECT updated FROM vChains WHERE chain_id = ?",
            (cid,)).fetchone()["updated"]
        res = self.verb("intention", action="move", name="Vault",
                        chain="Alpha", to_intention="Vault")
        self.assertEqual(res["moved"], 0)
        # zero events, nothing bumped, membership intact
        self.assertEqual(self.log_count(), before)
        self.assertEqual(self.max_history_id(), pre)
        self.assertEqual(self.history_ref_rows(res["write_id"]), [])
        self.assertEqual(self.section_names(cid), ["Vault"])
        self.assertEqual(self.conn.execute(
            "SELECT updated FROM vChains WHERE chain_id = ?",
            (cid,)).fetchone()["updated"], bumped)
        # the id form addresses the same edge
        res = self.verb("intention", action="move",
                        intention_id=sid_of(self, "Vault"), chain=cid,
                        to_intention=sid_of(self, "Vault"))
        self.assertEqual(res["moved"], 0)
        self.assertEqual(self.max_history_id(), pre)

    def test_chain_not_under_source_deflects_atomically(self):
        self.attach_sidecar()
        a = self.verb("chain_put", name="Alpha",
                      intentions=[{"name": "Vault"}])["chain_id"]
        b = self.verb("chain_put", name="Beta")["chain_id"]  # NOT under Vault
        self.insert_section("Mint")
        pre = self.max_history_id()
        before = self.log_count()
        # the batch is ATOMIC: Alpha would move, Beta trips #2 -- the
        # whole call rolls back (rollback + deflection), no partial
        # success ever lands
        self.expect_error("not_found", "intention", action="move",
                          name="Vault", chain=["Alpha", "Beta"],
                          to_intention="Mint")
        self.assertEqual(self.max_history_id(), pre)
        self.assertEqual(self.log_count(), before)
        self.assertEqual(self.section_names(a), ["Vault"])
        self.assertEqual(self.section_names(b), [])

    def test_duplicate_chain_trips_on_the_second_hit(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["chain_id"]
        pre = self.max_history_id()
        # the duplicate trips #2 on the second hit: the chain is no
        # longer under the source once the first hit moved it -- and the
        # atomic rollback takes the first hit's move (and the fresh
        # destination's mint) down with it
        self.expect_error("not_found", "intention", action="move",
                          name="Vault", chain=["Alpha", "Alpha"],
                          to_intention="Mint")
        self.assertEqual(self.max_history_id(), pre)
        self.assertEqual(self.section_names(cid), ["Vault"])
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM intentions "
            "WHERE intention_name = 'Mint'").fetchone()[0], 0)

    def test_already_under_destination_dedupe(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"},
                                    {"name": "Mint"}])["chain_id"]
        sid = sid_of(self, "Vault")
        mid = sid_of(self, "Mint")
        pre = self.max_history_id()
        res = self.verb("intention", action="move", name="Vault",
                        chain="Alpha", to_intention="Mint")
        self.assertEqual(res["moved"], 1)
        # the detach leg ran, the attach leg no-oped (INSERT OR IGNORE):
        # the chain ends under the destination only, and the move row
        # STILL mints (no marker)
        self.assertEqual(self.section_names(cid), ["Mint"])
        hid = pre + 1
        self.assertEqual(
            self.sidecar_rev_rows(sid)[-1],
            ("intention / move", sid, "[PHASE 2][COMPLETE]",
             "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"))
        self.assertEqual(self.intention_moves_rows(hid),
                         [(hid, res["write_id"], cid, mid)])

    def test_unresolvable_to_intention_id_not_found(self):
        # ids reference, they do not mint: a uuid-format to_intention
        # that does not resolve stays not_found
        self.insert_section("Vault")
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["chain_id"]
        self.expect_error("not_found", "intention", action="move",
                          name="Vault", chain="Alpha",
                          to_intention=new_uuid7())

    def test_addressed_by_ids(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["chain_id"]
        sid = sid_of(self, "Vault")
        mid = self.verb("intention", action="put", name="Mint")["intention_id"]
        res = self.verb("intention", action="move", intention_id=sid, chain=cid,
                        to_intention=mid)
        self.assertEqual(res["moved"], 1)
        self.assertEqual(self.section_names(cid), ["Mint"])

    def test_missing_chain_validation_failed(self):
        self.insert_section("Vault")
        self.expect_error("validation_failed", "intention",
                          action="move", name="Vault",
                          to_intention="Mint")
        self.expect_error("validation_failed", "intention",
                          action="move", name="Vault", chain=[],
                          to_intention="Mint")

    def test_missing_to_intention_validation_failed(self):
        self.insert_section("Vault")
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["chain_id"]
        self.expect_error("validation_failed", "intention",
                          action="move", name="Vault", chain=cid)
        self.expect_error("validation_failed", "intention",
                          action="move", name="Vault", chain=cid,
                          to_intention="")

    def test_unknown_source_not_found(self):
        self.verb("chain_put", name="Alpha")
        self.expect_error("not_found", "intention", action="move",
                          name="Nobody", chain="Alpha",
                          to_intention="Mint")

    def test_unresolvable_chain_not_found(self):
        self.insert_section("Vault")
        self.expect_error("not_found", "intention", action="move",
                          name="Vault", chain="Nobody",
                          to_intention="Mint")


class Delete(QatenaTestCase):
    def test_empty_deleted(self):
        self.attach_sidecar()
        sid = self.insert_section("Vault")
        before = self.log_count()
        res = self.verb("intention", action="delete", name="Vault")
        self.assertEqual(res["intention_id"], sid)
        self.assertEqual(res["name"], "Vault")
        self.assertIn("write_id", res)
        # the entity is gone, and the deleted row claims ONE forensic
        # event -- the J6 precedent (the 2026-12-01 full-bijection
        # ruling closes the step-27 violator in this shape): the
        # write_id is recorded. The visit-3 spin-out STAMPS the row and
        # mints NO family row (the visit-2 delete precedent -- replay
        # re-fires delete by uuid off the anchor; the forensic name
        # value no longer rides the row)
        self.assertEqual(
            self.history_ref_rows(res["write_id"]),
            [(1, res["write_id"], 1, sid)])
        self.assertEqual(
            self.sidecar_rev_rows(sid),
            [("intention / delete", sid, "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        self.assertEqual(self.intention_family_rows(), [])
        self.assertEqual(self.log_count(), before + 1)
        self.assertIsNone(self.section_no_autolink("Vault"))

    def test_by_id(self):
        sid = self.insert_section("Vault")
        res = self.verb("intention", action="delete", intention_id=sid)
        self.assertEqual(res["intention_id"], sid)
        self.assertIsNone(self.section_no_autolink("Vault"))

    def test_not_empty_rejected_chains_intact(self):
        cid1 = self.verb("chain_put", name="Alpha",
                         intentions=[{"name": "Vault"}])["chain_id"]
        self.verb("chain_put", name="Beta", intentions=[{"name": "Vault"}])
        err = self.expect_error("not_empty", "intention",
                                action="delete", name="Vault")
        self.assertIn("2 member chain(s)", err.message)
        self.assertIn("'Alpha'", err.message)
        self.assertIn("'Beta'", err.message)
        # nothing was deleted: the intention and every member chain survive
        self.assertEqual(self.section_no_autolink("Vault"), 0)
        self.assertEqual(self.section_names(cid1), ["Vault"])
        self.assertEqual(len(self.chain_ids()), 2)

    def test_not_empty_message_lists_few_and_more(self):
        for n in ("Alpha", "Beta", "Gamma", "Delta"):
            self.verb("chain_put", name=n, intentions=[{"name": "Vault"}])
        err = self.expect_error("not_empty", "intention",
                                action="delete", name="Vault")
        self.assertIn("4 member chain(s)", err.message)
        self.assertIn("and 1 more", err.message)

    def test_unknown_not_found(self):
        self.expect_error("not_found", "intention", action="delete", name="Nobody")

    def test_deleted_name_can_be_reminted(self):
        self.verb("intention", action="put", name="Vault")
        self.verb("intention", action="delete", name="Vault")
        res = self.verb("intention", action="put", name="Vault")
        self.assertTrue(res["created"])

    # -- the ruling-parent gate (user ruling 2026-12-18: intentions are
    # valid ruling carriers, so ruling parents block deletion too -- the
    # cascade trigger set stays EXACTLY the three delete verbs) --------
    def test_not_empty_ruling_parent_rejected(self):
        sid = self.insert_section("Vault")
        rid = self.verb("ruling", action="put", name="Vault Rule",
                        parents=[sid])["ruling_id"]
        err = self.expect_error("not_empty", "intention",
                                action="delete", name="Vault")
        self.assertIn("1 ruling parent(s)", err.message)
        self.assertIn("'Vault Rule'", err.message)
        # nothing was deleted: the intention AND the ruling survive
        self.assertEqual(self.section_no_autolink("Vault"), 0)
        self.assertIsNotNone(self.conn.execute(
            "SELECT 1 FROM rulings WHERE ruling_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (rid,)).fetchone())

    def test_ruling_parent_message_lists_few_and_more(self):
        sid = self.insert_section("Vault")
        for n in ("Alpha", "Beta", "Gamma", "Delta"):
            self.verb("ruling", action="put", name=f"Rule {n}",
                      parents=[sid])
        err = self.expect_error("not_empty", "intention",
                                action="delete", name="Vault")
        self.assertIn("4 ruling parent(s)", err.message)
        self.assertIn("and 1 more", err.message)

    def test_member_chain_check_takes_precedence(self):
        # both present: the member-chains check runs FIRST (unchanged)
        self.verb("chain_put", name="Alpha", intentions=[{"name": "Vault"}])
        self.verb("ruling", action="put", name="Vault Rule",
                  parents=[sid_of(self, "Vault")])
        err = self.expect_error("not_empty", "intention",
                                action="delete", name="Vault")
        self.assertIn("1 member chain(s)", err.message)
        self.assertNotIn("ruling parent", err.message)

    def test_deletable_after_the_ruling_detaches(self):
        sid = self.insert_section("Vault")
        other = self.verb("chain_put", name="Beta")["chain_id"]
        rid = self.verb("ruling", action="put", name="Vault Rule",
                        parents=[sid, other])["ruling_id"]
        # detach the intention parent (the ruling survives via `other`:
        # no rescue, the gate empties)
        self.verb("ruling", action="detach", ruling_id=rid, parents=[sid])
        res = self.verb("intention", action="delete", name="Vault")
        self.assertEqual(res["intention_id"], sid)
        self.assertIsNone(self.section_no_autolink("Vault"))


class LogSurface(QatenaTestCase):
    def test_every_call_mints_a_write_id_noop_stores_nothing(self):
        self.attach_sidecar()
        self.insert_section("Vault")
        self.verb("chain_put", name="Alpha")
        calls = (
            (dict(action="put", name="Vault"), True),          # no-op found
            (dict(action="put", name="Depot"), False),         # mint: name row
            (dict(action="rename", name="Depot",
                  new_name="Coffer"), False),                  # name row
            (dict(action="detach", name="Vault", chain="Alpha"), True),  # no-op
            (dict(action="move", name="Vault", chain="Alpha",
                  to_intention="Vault"), True),                # no-op (to == from)
            (dict(action="delete", name="Vault"), False),      # forensic name row
        )
        for args, noop in calls:
            before = self.log_count()
            res = self.verb("intention", **args)
            self.assertIn("write_id", res, args)
            # a no-op call stores no event rows (count flat); a real write
            # stores exactly one
            self.assertEqual(self.log_count(),
                             before if noop else before + 1, args)

    def test_unsupported_action(self):
        self.insert_section("Vault")
        for bad in (None, "flag", "putx"):
            self.expect_error("unsupported_action", "intention",
                              action=bad, name="Vault")


class EntityRows(QatenaTestCase):
    """The intention's own uuid carries the name event (SPEC 3.17
    event map): put mints the name on a fresh mint (a first appearance
    is a change); an update that modifies the row (incl. refining-
    variable-only) mints exactly ONE O1 event (identity field, old ==
    new) -- the refining values themselves mint no dedicated field
    rows; rename mints the name old->new row; the chain_put
    merge-upsert mints the name row (family op `intention / put`) in the
    same write (the chain's membership rows ride the chain's uuid,
    family op `chain / put`); detach mints the membership-event row
    UNDER THE INTENTION (the subject, ruling 2026-12-06; the chain's
    name -> NULL); attach mints the mirror row (NULL -> the chain's
    name); delete mints one forensic
    row (the J6 precedent). The visit-3 spin-out (put + rename +
    detach + attach + delete, ruled 2026-12-06): those rows carry the
    stamp -- the put/rename payloads live in
    historical_intentions, the detach/attach chain endpoint rides
    historical_chain_intention_map; delete mints NO family row."""

    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def _sid(self, name):
        return self.conn.execute(
            "SELECT intention_id FROM vIntentions WHERE intention_name = ?",
            (name,)).fetchone()["intention_id"]

    def test_fresh_mint_mints_only_the_name(self):
        # a default creation mints the single name row; the visit-3
        # spin-out stamps its value slots (the payload -- name +
        # no_autolink -- lives in historical_intentions)
        self.verb("intention", action="put", name="Vault")
        sid = self._sid("Vault")
        self.assertEqual(self.sidecar_rev_rows(sid),
                         [("intention / put", sid, "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        # supplied no_autolink stands as state; the fresh mint is still
        # the single row event -- the flag rides the family snapshot
        res = self.verb("intention", action="put", name="Depot",
                        no_autolink=1)
        self.assertEqual(res["no_autolink"], 1)
        self.assertEqual(self.sidecar_rev_rows(res["intention_id"]),
                         [("intention / put", res["intention_id"], "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        # the family snapshots: the post-mint images (the 0 default /
        # the supplied 1), in mint order
        self.assertEqual(self.intention_family_rows(),
                         [(1, "Vault", 0), (2, "Depot", 1)])

    def test_update_mints_the_o1_row_when_the_name_is_unchanged(self):
        self.verb("intention", action="put", name="Vault")
        sid = self._sid("Vault")
        before = self.sidecar_rev_rows(sid)
        # a no-op put (no column differs) mints nothing
        self.verb("intention", action="put", intention_id=sid, name="Vault",
                  no_autolink=0)
        self.assertEqual(self.sidecar_rev_rows(sid), before)
        # the changed refining variable (no_autolink) stands as state AND
        # the modified row claims exactly ONE event, O1 shape (identity
        # field, old == new); the visit-3 spin-out stamps both rows --
        # the post-images (name + the new no_autolink) ride the family
        # table
        self.verb("intention", action="put", intention_id=sid, no_autolink=1)
        self.assertEqual(self.section_no_autolink("Vault"), 1)
        self.assertEqual(self.sidecar_rev_rows(sid),
                         before + [("intention / put", sid,
                                    "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
                                    "[PHASE 2][COMPLETE]")])
        self.assertEqual(self.intention_family_rows(),
                         [(1, "Vault", 0), (2, "Vault", 1)])

    def test_rename_mints_the_name_row(self):
        self.verb("intention", action="put", name="Vault")
        sid = self._sid("Vault")
        self.verb("intention", action="rename", intention_id=sid, new_name="Coffer")
        self.assertEqual(self.sidecar_rev_rows(sid),
                         [("intention / put", sid, "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"),
                          ("intention / rename", sid, "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        # the family snapshots: the mint + the rename's post-image
        # (the new name; the flag travels unchanged)
        self.assertEqual(self.intention_family_rows(),
                         [(1, "Vault", 0), (2, "Coffer", 0)])
        # onto the own name (Coffer, post-rename): a no-op write, no row
        before = self.sidecar_rev_rows(sid)
        self.verb("intention", action="rename", intention_id=sid, new_name="Coffer")
        self.assertEqual(self.sidecar_rev_rows(sid), before)

    def test_chain_put_upsert_mints_the_name_rows(self):
        # a fresh upsert mints the name row under the intention's uuid
        # (FAMILY op `intention / put` -- the ride-along, not the
        # request's chain_put) in the SAME write as the chain's name row
        # (the primary) + the attach ride-along (the map insert, user
        # ruling 2026-12-06 -- the attach rows follow the header:
        # intention exists, chain exists, link the two)
        res = self.verb("chain_put", name="Alpha", intentions=[
            {"name": "vault"},
            {"name": "depot", "no_autolink": 1}])
        cid, vsid, dsid = res["chain_id"], self._sid("vault"), self._sid("depot")
        self.assertEqual(self.sidecar_rev_rows(vsid),
                         [("intention / put", vsid, "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"),
                          ("intention / attach", vsid, "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        # the supplied refining variable stands as state; the mint's
        # row events carry the stamp (the flag rides the family
        # snapshot)
        self.assertEqual(self.section_no_autolink("depot"), 1)
        self.assertEqual(self.sidecar_rev_rows(dsid),
                         [("intention / put", dsid, "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"),
                          ("intention / attach", dsid, "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        # the chain claims only the primary header row (the attach
        # ride-alongs are above, under the intentions' own uuids) --
        # stamped by the visit-4 chain spin-out (the name rides
        # historical_chains)
        self.assertEqual(self.sidecar_rev_rows(cid),
                         [("chain / put", cid, "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        self.assertEqual([r[1] for r in self.chain_header_family_rows()],
                         ["Alpha"])
        # an existing upsert that changes only no_autolink: the CHAIN
        # mints nothing -- and vault is ALREADY mapped, so the attach
        # mint is the NO-OP check (an already-mapped membership mints
        # NOTHING) -- but the modified entity row claims its ONE O1
        # event (identity field, old == new)
        before = self.sidecar_rev_rows()
        self.verb("chain_put", chain_id=cid,
                  intentions=[{"name": "vault", "no_autolink": 1}])
        self.assertEqual(self.section_no_autolink("vault"), 1)
        self.assertEqual(self.sidecar_rev_rows(),
                         before + [("intention / put", vsid,
                                    "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
                                    "[PHASE 2][COMPLETE]")])
        # the family snapshots: the two mints (the ride-alongs lead --
        # history_ordinal 1, 2; the first write's header row is 3; the
        # two attach rows are 4, 5) + the O1 post-image (6)
        self.assertEqual(self.intention_family_rows(),
                         [(1, "vault", 0), (2, "depot", 1),
                          (6, "vault", 1)])

    def test_detach_mints_the_membership_row_under_the_intention(self):
        self.verb("chain_put", name="Alpha", intentions=[{"name": "vault"}])
        cid = self.chain_ids("Alpha")[0]
        vsid = self._sid("vault")
        res = self.verb("intention", action="detach", intention_id=vsid, chain=cid)
        self.assertTrue(res["detached"])
        # the header birth (the chain_put primary, stamped -- visit 4) is
        # the ONLY row under the chain's uuid (the map-add claims its
        # attach ride-along under the INTENTION, below) -- the detach
        # claims its membership-event row under the INTENTION's uuid (the
        # subject, ruling 2026-12-06)
        self.assertEqual(self.sidecar_rev_rows(cid),
                         [("chain / put", cid, "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        # under the intention: the entity's name row (the FAMILY op
        # `intention / put`, from chain_put's ride-along) + the attach
        # ride-along (the map insert, user ruling 2026-12-06) + the
        # detach -- all stamped by the visit-3 spin-out (the payloads
        # ride the family tables; the chain endpoint rides the map
        # table)
        self.assertEqual(self.sidecar_rev_rows(vsid),
                         [("intention / put", vsid, "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"),
                          ("intention / attach", vsid, "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"),
                          ("intention / detach", vsid, "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        self.assertEqual(self.intention_map_rows(3), [(3, cid)])


if __name__ == "__main__":
    unittest.main()
