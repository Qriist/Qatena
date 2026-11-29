"""intention tool (SPEC 3.21): the no_autolink flag surface for the alias
registry. action=flag toggles an EXISTING intention (id or name), never
mints, and never touches any chain's intention membership."""
from helpers import QatenaTestCase


class Flag(QatenaTestCase):
    def test_flag_by_name(self):
        self.verb("chain_put", name="Alpha", intentions=[{"name": "Vault"}])
        res = self.verb("intention", action="flag", name="Vault", no_autolink=1)
        self.assertEqual(res["name"], "Vault")
        self.assertEqual(res["no_autolink"], 1)
        self.assertEqual(res["orientation"], "B")
        self.assertIn("log_id", res)
        self.assertEqual(self.section_no_autolink("Vault"), 1)

    def test_flag_by_id_takes_precedence(self):
        sid = self.insert_section("Vault")
        self.verb("chain_put", name="Alpha", intentions=[{"name": "Other"}])
        res = self.verb("intention", action="flag", id=sid, no_autolink=1)
        self.assertEqual(res["id"], sid)
        self.assertEqual(res["no_autolink"], 1)
        self.assertEqual(self.section_no_autolink("Vault"), 1)
        self.assertEqual(self.section_no_autolink("Other"), 0)  # untouched

    def test_flag_by_id_with_differing_name_validation_failed(self):
        # intentions have no rename path: id + name must agree
        sid = self.insert_section("Vault")
        self.expect_error("validation_failed", "intention",
                          action="flag", id=sid, name="Other", no_autolink=1)

    def test_unknown_name_not_found_never_mints(self):
        self.expect_error("not_found", "intention",
                          action="flag", name="Nobody", no_autolink=1)
        self.assertEqual(self.section_no_autolink("Nobody"), None)

    def test_unknown_id_not_found(self):
        self.expect_error("not_found", "intention",
                          action="flag",
                          id="00000000-0000-7000-8000-000000000000",
                          no_autolink=1)

    def test_omitted_no_autolink_is_noop_read(self):
        # documented choice: omitted = unchanged. The call is a write verb
        # (one log row minted) but changes nothing: no update, no log_refs
        # row for the intention, so no revision row is minted either.
        self.verb("chain_put", name="Alpha",
                  intentions=[{"name": "Vault", "no_autolink": 1}])
        sid = self.conn.execute(
            "SELECT id FROM chain_intentions WHERE name = 'Vault'").fetchone()["id"]
        before = self.log_count()
        res = self.verb("intention", action="flag", name="Vault")
        self.assertEqual(res["no_autolink"], 1)
        self.assertIn("log_id", res)
        self.assertEqual(self.log_count(), before + 1)
        self.assertEqual(self.ref_ops(res["log_id"]), [])

    def test_same_value_flag_mints_no_revision(self):
        sid = self.insert_section("Vault")
        self.verb("intention", action="flag", name="Vault", no_autolink=1)
        res = self.verb("intention", action="flag", id=sid, no_autolink=1)
        self.assertEqual(res["no_autolink"], 1)
        self.assertEqual(self.ref_ops(res["log_id"]), [])

    def test_changed_flag_records_revision_ref(self):
        sid = self.insert_section("Vault")
        res = self.verb("intention", action="flag", id=sid, no_autolink=1)
        self.assertEqual(
            self.ref_ops(res["log_id"]), [(res["log_id"], sid, "modified")])

    def test_flag_never_touches_membership(self):
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["id"]
        self.verb("intention", action="flag", name="Vault", no_autolink=1)
        self.assertEqual(self.section_names(cid), ["Vault"])
        self.verb("intention", action="flag", name="Vault", no_autolink=0)
        self.assertEqual(self.section_names(cid), ["Vault"])

    def test_bad_flag_validation_failed(self):
        self.insert_section("Vault")
        self.expect_error("validation_failed", "intention",
                          action="flag", name="Vault", no_autolink=2)

    def test_unsupported_action(self):
        self.insert_section("Vault")
        self.expect_error("unsupported_action", "intention",
                          action="rename", name="Vault")
