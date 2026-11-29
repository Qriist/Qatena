"""intention tool (SPEC 3.21): the write surface for the intention space.
Actions: put | rename | detach | delete. Only put mints; the other three
address existing intentions. Every call mints exactly one log row (area
'intention'); a no-op put/detach refs nothing and bumps nothing (like a
found open_item put). The tool never touches any chain's content (blades,
name); membership is its only chain-side effect."""
import unittest

from qatena.uuid7 import new_uuid7

from helpers import QatenaTestCase, ISO_RE


def sid_of(case, name):
    return case.conn.execute(
        "SELECT id FROM chain_intentions WHERE name = ?", (name,)).fetchone()["id"]


class Put(QatenaTestCase):
    def test_mint_created_true_defaults_B_0(self):
        before = self.log_count()
        res = self.verb("intention", action="put", name="Vault")
        self.assertTrue(res["created"])
        self.assertEqual(res["name"], "Vault")
        self.assertEqual(res["orientation"], "B")
        self.assertEqual(res["no_autolink"], 0)
        self.assertIn("log_id", res)
        self.assertRegex(res["updated"], ISO_RE)
        self.assertEqual(self.log_count(), before + 1)
        self.assertEqual(self.ref_ops(res["log_id"]),
                         [(res["log_id"], res["id"], "created")])

    def test_supplied_orientation_and_no_autolink_honored_at_mint(self):
        res = self.verb("intention", action="put", name="Vault",
                        orientation="W", no_autolink=1)
        self.assertTrue(res["created"])
        self.assertEqual(res["orientation"], "W")
        self.assertEqual(res["no_autolink"], 1)

    def test_found_created_false_idempotent_no_clobber(self):
        sid = self.insert_section("Vault", orientation="W")
        before = self.log_count()
        res = self.verb("intention", action="put", name="Vault")
        self.assertFalse(res["created"])  # the marker is ALWAYS on name-addressed
        self.assertEqual(res["id"], sid)
        self.assertEqual(res["orientation"], "W")  # not supplied: untouched
        self.assertEqual(res["no_autolink"], 0)
        # a no-op put still carries its write id, but stores no refs: the
        # stored-write count stays flat
        self.assertIn("log_id", res)
        self.assertEqual(self.log_count(), before)
        self.assertEqual(self.ref_ops(res["log_id"]), [])

    def test_found_updates_only_supplied_fields(self):
        sid = self.insert_section("Vault", orientation="W")
        res = self.verb("intention", action="put", name="Vault", no_autolink=1)
        self.assertFalse(res["created"])
        self.assertEqual(res["no_autolink"], 1)
        self.assertEqual(res["orientation"], "W")  # presence-masked out
        self.assertEqual(self.ref_ops(res["log_id"]),
                         [(res["log_id"], sid, "modified")])

    def test_same_value_update_is_noop(self):
        self.insert_section("Vault", orientation="W")
        res = self.verb("intention", action="put", name="Vault",
                        orientation="W", no_autolink=0)
        self.assertEqual(self.ref_ops(res["log_id"]), [])

    def test_id_takes_precedence_and_must_agree_with_name(self):
        sid = self.insert_section("Vault")
        res = self.verb("intention", action="put", id=sid, name="Vault",
                        no_autolink=1)
        self.assertEqual(res["id"], sid)
        self.assertEqual(res["no_autolink"], 1)
        # the created marker rides the name-addressed response ONLY: an
        # id-addressed put carries the ISO created timestamp, not the bool
        self.assertIsInstance(res["created"], str)
        self.assertRegex(res["created"], ISO_RE)

    def test_id_with_differing_name_validation_failed(self):
        sid = self.insert_section("Vault")
        self.expect_error("validation_failed", "intention",
                          action="put", id=sid, name="Other", no_autolink=1)
        self.assertEqual(self.section_no_autolink("Vault"), 0)  # untouched

    def test_nameless_put_unknown_id_not_found_never_mints(self):
        self.expect_error("not_found", "intention",
                          action="put", id=new_uuid7())
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) c FROM chain_intentions").fetchone()["c"], 0)

    def test_no_id_no_name_validation_failed(self):
        self.expect_error("validation_failed", "intention", action="put")

    def test_bad_orientation_validation_failed(self):
        self.expect_error("validation_failed", "intention",
                          action="put", name="Vault", orientation="S")
        self.assertEqual(self.section_orientation("Vault"), None)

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
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["id"]
        self.verb("intention", action="put", name="Vault", no_autolink=1)
        sid = sid_of(self, "Vault")
        before = self.log_count()
        res = self.verb("intention", action="rename", id=sid, new_name="Depot")
        self.assertEqual(res["id"], sid)
        self.assertEqual(res["name"], "Depot")
        self.assertEqual(res["no_autolink"], 1)  # the flag travels
        self.assertEqual(self.section_names(cid), ["Depot"])  # membership travels
        self.assertEqual(self.chain_ids("Alpha"), [cid])  # chains never touched
        self.assertEqual(self.log_count(), before + 1)
        self.assertEqual(self.ref_ops(res["log_id"]),
                         [(res["log_id"], sid, "modified")])

    def test_by_name(self):
        self.insert_section("Vault")
        res = self.verb("intention", action="rename", name="Vault",
                        new_name="Depot")
        self.assertEqual(res["name"], "Depot")
        self.assertEqual(self.section_orientation("Vault"), None)  # old name gone
        self.assertEqual(self.section_orientation("Depot"), "B")

    def test_duplicate_name_rejected(self):
        self.insert_section("Vault")
        self.insert_section("Depot")
        err = self.expect_error("duplicate_name", "intention",
                                action="rename", name="Vault", new_name="Depot")
        self.assertIn("Depot", err.message)  # the collision is named
        self.assertEqual(self.section_orientation("Vault"), "B")  # unchanged

    def test_case_insensitive_collision_rejected(self):
        self.insert_section("Vault")
        self.insert_section("DEPOT")
        self.expect_error("duplicate_name", "intention",
                          action="rename", name="Vault", new_name="depot")

    def test_onto_own_name_is_noop_write(self):
        self.insert_section("Vault")
        before = self.log_count()
        res = self.verb("intention", action="rename", name="Vault",
                        new_name="vault")
        self.assertEqual(res["name"], "Vault")  # stored name unchanged
        self.assertEqual(self.log_count(), before)  # no-op stores no refs
        self.assertEqual(self.ref_ops(res["log_id"]), [])

    def test_missing_new_name_validation_failed(self):
        self.insert_section("Vault")
        self.expect_error("validation_failed", "intention",
                          action="rename", name="Vault")

    def test_unknown_not_found(self):
        self.expect_error("not_found", "intention",
                          action="rename", name="Nobody", new_name="X")
        self.expect_error("not_found", "intention",
                          action="rename", id=new_uuid7(), new_name="X")

    def test_no_address_not_found(self):
        self.expect_error("not_found", "intention",
                          action="rename", new_name="X")


class Detach(QatenaTestCase):
    def test_member_detaches_and_moves_chain_updated(self):
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["id"]
        sid = sid_of(self, "Vault")
        before = self.log_count()
        res = self.verb("intention", action="detach", name="Vault",
                        chain="Alpha")
        self.assertTrue(res["detached"])
        self.assertEqual(res["id"], sid)
        self.assertEqual(self.section_names(cid), [])  # membership gone
        self.assertEqual(self.log_count(), before + 1)
        # an actual detach refs the owning chain (its updated moved); the
        # name->NULL chain revision row mints on the routed surface, covered
        # in test_history.ChainMinting.test_membership_add_and_remove
        self.assertEqual(self.ref_ops(res["log_id"]),
                         [(res["log_id"], cid, "modified")])
        # the tool never touches chain content
        self.assertEqual(self.verb("chain_put", name="Alpha")["id"], cid)

    def test_by_ids(self):
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["id"]
        res = self.verb("intention", action="detach", id=sid_of(self, "Vault"),
                        chain=cid)
        self.assertTrue(res["detached"])
        self.assertEqual(self.section_names(cid), [])

    def test_nonmember_is_idempotent_noop(self):
        self.insert_section("Vault")
        cid = self.verb("chain_put", name="Alpha")["id"]
        before = self.log_count()
        res = self.verb("intention", action="detach", name="Vault",
                        chain="Alpha")
        self.assertFalse(res["detached"])
        # a no-op still carries its write id; it refs nothing, stores no
        # stored write, and bumps nothing
        self.assertEqual(self.log_count(), before)
        self.assertEqual(self.ref_ops(res["log_id"]), [])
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


class Delete(QatenaTestCase):
    def test_empty_deleted(self):
        sid = self.insert_section("Vault")
        before = self.log_count()
        res = self.verb("intention", action="delete", name="Vault")
        self.assertEqual(res["id"], sid)
        self.assertEqual(res["name"], "Vault")
        self.assertIn("log_id", res)
        self.assertEqual(self.log_count(), before + 1)
        self.assertEqual(self.section_orientation("Vault"), None)
        self.assertEqual(self.ref_ops(res["log_id"]),
                         [(res["log_id"], sid, "deleted")])

    def test_by_id(self):
        sid = self.insert_section("Vault")
        res = self.verb("intention", action="delete", id=sid)
        self.assertEqual(res["id"], sid)
        self.assertEqual(self.section_orientation("Vault"), None)

    def test_not_empty_rejected_chains_intact(self):
        cid1 = self.verb("chain_put", name="Alpha",
                         intentions=[{"name": "Vault"}])["id"]
        self.verb("chain_put", name="Beta", intentions=[{"name": "Vault"}])
        err = self.expect_error("not_empty", "intention",
                                action="delete", name="Vault")
        self.assertIn("2 member chain(s)", err.message)
        self.assertIn("'Alpha'", err.message)
        self.assertIn("'Beta'", err.message)
        # nothing was deleted: the intention and every member chain survive
        self.assertEqual(self.section_orientation("Vault"), "B")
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


class LogSurface(QatenaTestCase):
    def test_every_call_mints_a_write_id_noop_stores_nothing(self):
        self.insert_section("Vault")
        self.verb("chain_put", name="Alpha")
        calls = (
            (dict(action="put", name="Vault"), True),          # no-op found
            (dict(action="put", name="Depot"), False),         # mint
            (dict(action="rename", name="Depot",
                  new_name="Coffer"), False),
            (dict(action="detach", name="Vault", chain="Alpha"), True),  # no-op
            (dict(action="delete", name="Vault"), False),
        )
        for args, noop in calls:
            before = self.log_count()
            res = self.verb("intention", **args)
            self.assertIn("log_id", res, args)
            # a no-op call stores no refs (count flat); a real write stores
            # exactly one
            self.assertEqual(self.log_count(),
                             before if noop else before + 1, args)

    def test_unsupported_action(self):
        self.insert_section("Vault")
        for bad in (None, "flag", "putx"):
            self.expect_error("unsupported_action", "intention",
                              action=bad, name="Vault")


class EntityRows(QatenaTestCase):
    """P3 (SPEC 3.17 "Intentions (entity rows)"): the intention's own uuid
    carries one row per changed field -- put mints the name on a fresh
    mint (a first appearance is a change) and orientation / no_autolink
    only when supplied (a default B/0 creation mints no row -- replay
    applies the defaults; a no-op put mints nothing); rename mints the
    name old->new row; the chain_put merge-upsert mints the same rows in
    the same write (the chain's membership rows ride the chain's uuid);
    detach mints ONLY the chain's membership row."""

    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def _sid(self, name):
        return self.conn.execute(
            "SELECT id FROM chain_intentions WHERE name = ?",
            (name,)).fetchone()["id"]

    def test_fresh_mint_mints_name_and_supplied_fields(self):
        # default creation: only the name mints (B/0 are the defaults)
        self.verb("intention", action="put", name="Vault")
        sid = self._sid("Vault")
        self.assertEqual(self.sidecar_rev_rows(sid),
                         [(sid, "name", None, "Vault", 1, "intention")])
        # supplied fields mint their rows on the same write
        res = self.verb("intention", action="put", name="Depot",
                        orientation="W", no_autolink=1)
        sid2 = res["id"]
        self.assertEqual(self.sidecar_rev_rows(sid2),
                         [(sid2, "name", None, "Depot", 2, "intention"),
                          (sid2, "orientation", None, "W", 2, "intention"),
                          (sid2, "no_autolink", None, "1", 2, "intention")])

    def test_update_mints_only_changed_supplied_fields(self):
        self.verb("intention", action="put", name="Vault", orientation="W")
        sid = self._sid("Vault")
        before = self.sidecar_rev_rows(sid)
        # a no-op put mints nothing
        self.verb("intention", action="put", id=sid, name="Vault",
                  orientation="W")
        self.assertEqual(self.sidecar_rev_rows(sid), before)
        # changed supplied fields: one row each (INTEGER stored as its
        # decimal string, as the open_item freeform columns)
        self.verb("intention", action="put", id=sid, orientation="B",
                  no_autolink=1)
        # the no-op stored no refs, so its id is re-derived: the change
        # lands on log_id 2 (the stored sequence advances past 1)
        self.assertEqual(self.sidecar_rev_rows(sid), before + [
            (sid, "orientation", "W", "B", 2, "intention"),
            (sid, "no_autolink", "0", "1", 2, "intention")])

    def test_rename_mints_the_name_row(self):
        self.verb("intention", action="put", name="Vault")
        sid = self._sid("Vault")
        self.verb("intention", action="rename", id=sid, new_name="Coffer")
        self.assertEqual(self.sidecar_rev_rows(sid),
                         [(sid, "name", None, "Vault", 1, "intention"),
                          (sid, "name", "Vault", "Coffer", 2, "intention")])
        # onto the own name (Coffer, post-rename): a no-op write, no row
        before = self.sidecar_rev_rows(sid)
        self.verb("intention", action="rename", id=sid, new_name="Coffer")
        self.assertEqual(self.sidecar_rev_rows(sid), before)

    def test_chain_put_upsert_mints_the_entity_rows(self):
        # a fresh upsert mints the entity rows under the intention's uuid
        # in the SAME write as the chain's name + membership rows
        res = self.verb("chain_put", name="Alpha", intentions=[
            {"name": "vault"},
            {"name": "depot", "orientation": "W", "no_autolink": 1}])
        cid, vsid, dsid = res["id"], self._sid("vault"), self._sid("depot")
        self.assertEqual(self.sidecar_rev_rows(vsid),
                         [(vsid, "name", None, "vault", 1, "chain_put")])
        self.assertEqual(self.sidecar_rev_rows(dsid),
                         [(dsid, "name", None, "depot", 1, "chain_put"),
                          (dsid, "orientation", None, "W", 1, "chain_put"),
                          (dsid, "no_autolink", None, "1", 1, "chain_put")])
        self.assertEqual(self.sidecar_rev_rows(cid),
                         [(cid, "name", None, "Alpha", 1, "chain_put"),
                          (cid, "intention", None, "vault", 1, "chain_put"),
                          (cid, "intention", None, "depot", 1, "chain_put")])
        # an existing upsert mints the changed entity rows
        self.verb("chain_put", id=cid,
                  intentions=[{"name": "vault", "orientation": "W"}])
        self.assertEqual(self.sidecar_rev_rows(vsid),
                         [(vsid, "name", None, "vault", 1, "chain_put"),
                          (vsid, "orientation", "B", "W", 2, "chain_put")])
        # a no-op upsert (equal orientation) mints nothing new
        before = self.sidecar_rev_rows()
        self.verb("chain_put", id=cid,
                  intentions=[{"name": "vault", "orientation": "W"}])
        self.assertEqual(self.sidecar_rev_rows(), before)

    def test_detach_mints_only_the_chain_membership_row(self):
        self.verb("chain_put", name="Alpha", intentions=[{"name": "vault"}])
        cid = self.chain_ids("Alpha")[0]
        vsid = self._sid("vault")
        res = self.verb("intention", action="detach", id=vsid, chain=cid)
        self.assertTrue(res["detached"])
        self.assertEqual(self.sidecar_rev_rows(cid),
                         [(cid, "name", None, "Alpha", 1, "chain_put"),
                          (cid, "intention", None, "vault", 1, "chain_put"),
                          (cid, "intention", "vault", None, 2, "intention")])
        # the intention entity itself mints nothing on detach
        self.assertEqual(self.sidecar_rev_rows(vsid),
                         [(vsid, "name", None, "vault", 1, "chain_put")])


if __name__ == "__main__":
    unittest.main()
