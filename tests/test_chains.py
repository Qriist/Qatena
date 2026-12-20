"""chain_put: create, presence-mask, rename, intention upsert/merge, uniqueness."""
from helpers import QatenaTestCase, ISO_RE, UUID_RE


class Create(QatenaTestCase):
    def test_create_fresh_uuid7(self):
        res = self.verb("chain_put", name="The Forge")
        self.assertTrue(UUID_RE.match(res["chain_id"]))
        self.assertEqual(res["chain_id"][14], "7")
        self.assertEqual(res["name"], "The Forge")
        self.assertIn("write_id", res)
        self.assertEqual(res["intentions"], [])
        self.assertEqual(res["blades"], [])
        self.assertRegex(res["created"], ISO_RE)
        self.assertRegex(res["updated"], ISO_RE)

    def test_presence_mask_absent_fields_untouched(self):
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Work"}])["chain_id"]
        res = self.verb("chain_put", name="Alpha")  # no intentions supplied
        self.assertEqual(res["chain_id"], cid)
        self.assertEqual(res["intentions"], ["Work"])
        self.assertEqual(self.section_names(cid), ["Work"])

    def test_id_and_new_name_is_rename(self):
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        res = self.verb("chain_put", chain_id=cid, name="Beta")
        self.assertEqual((res["chain_id"], res["name"]), (cid, "Beta"))
        self.assertEqual(self.chain_ids("Alpha"), [])
        self.assertEqual(self.chain_ids("Beta"), [cid])
        self.assertEqual(self.verb("chain_put", name="Beta")["chain_id"], cid)

    def test_id_and_same_name_noop(self):
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        self.assertEqual(self.verb("chain_put", chain_id=cid, name="alpha")["name"], "Alpha")

    def test_unknown_id_not_found(self):
        from qatena.uuid7 import new_uuid7
        self.expect_error("not_found", "chain_put", chain_id=new_uuid7(), name="X")


class Uniqueness(QatenaTestCase):
    def test_alias_case_insensitive_upsert(self):
        # SPEC 3.1: chain_put upserts by name; matching is case-insensitive,
        # so a second chain can never exist under a case variant.
        cid = self.verb("chain_put", name="Forge")["chain_id"]
        res = self.verb("chain_put", name="forge")
        self.assertEqual(res["chain_id"], cid)
        self.assertEqual(res["name"], "Forge")
        self.assertEqual(len(self.chain_ids()), 1)

    def test_rename_to_taken_case_insensitive_duplicate(self):
        self.verb("chain_put", name="Forge")
        vid = self.verb("chain_put", name="Voyager")["chain_id"]
        self.expect_error("duplicate_name", "chain_put", chain_id=vid, name="forge")
        self.assertEqual(self.chain_ids("Voyager"), [vid])
        self.assertEqual(len(self.chain_ids("Forge")), 1)

    def test_split_to_taken_case_insensitive_duplicate(self):
        self.verb("chain_put", name="Forge")
        cid = self.verb("chain_put", name="Voyager")["chain_id"]
        bid = self.verb("blade_insert", chain="Voyager", text="x")["blade"]["blade_id"]
        self.expect_error("duplicate_name", "chain_split",
                          source="Voyager", blades=[bid], name="FORGE")


class Intentions(QatenaTestCase):
    def test_merge_semantics_preserves_omitted_memberships(self):
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "A"}, {"name": "B"}])["chain_id"]
        self.assertEqual(self.section_names(cid), ["A", "B"])
        res = self.verb("chain_put", chain_id=cid, intentions=[{"name": "C"}])
        self.assertEqual(res["intentions"], ["A", "B", "C"])
        self.assertEqual(self.section_names(cid), ["A", "B", "C"])

    def test_fresh_intention_no_autolink_defaults_zero(self):
        self.verb("chain_put", name="Alpha", intentions=[{"name": "Smithy"}])
        self.assertEqual(self.section_no_autolink("Smithy"), 0)

    def test_supplied_no_autolink_honored_at_creation(self):
        self.verb("chain_put", name="Alpha",
                  intentions=[{"name": "Smithy", "no_autolink": 1}])
        self.assertEqual(self.section_no_autolink("Smithy"), 1)

    def test_existing_no_autolink_updates_only_if_supplied(self):
        # presence-masked: omitted leaves the flag unchanged, present sets it
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Smithy", "no_autolink": 1}])["chain_id"]
        self.verb("chain_put", chain_id=cid, intentions=[{"name": "Smithy"}])
        self.assertEqual(self.section_no_autolink("Smithy"), 1)
        self.verb("chain_put", chain_id=cid,
                  intentions=[{"name": "Smithy", "no_autolink": 0}])
        self.assertEqual(self.section_no_autolink("Smithy"), 0)

    def test_shared_intention_no_autolink_untouched(self):
        self.verb("chain_put", name="A",
                  intentions=[{"name": "Shared", "no_autolink": 1}])
        self.verb("chain_put", name="B", intentions=[{"name": "Shared"}])
        self.assertEqual(self.section_no_autolink("Shared"), 1)

    def test_bad_no_autolink_validation_failed(self):
        self.expect_error("validation_failed", "chain_put", name="Alpha",
                          intentions=[{"name": "X", "no_autolink": 2}])

    def test_sections_only_validation_failed(self):
        self.expect_error("validation_failed", "chain_put",
                          intentions=[{"name": "X"}])


class Delete(QatenaTestCase):
    def test_delete_cascades_header_and_blade_outgoing_reblades_SPEC_3_2(self):
        # SPEC 3.2: outgoing reblades are cascade-deleted — the header's AND
        # the deleted blades' (reblades hold polymorphic UUIDs; no FK cascade).
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        other = self.verb("chain_put", name="Beta")["chain_id"]
        a = self.verb("blade_insert", chain=cid, text="first line")["blade"]["blade_id"]
        b = self.verb("blade_insert", chain=cid, text="second line")["blade"]["blade_id"]
        self.verb("reblade_put", src=a, dst=other, kind="source")   # outgoing from a blade
        self.verb("reblade_put", src=cid, dst=b, kind="part-of")    # outgoing from header
        tid = self.insert_open_item("anvil")
        self.verb("reblade_put", src=tid, dst=cid, kind="see")      # incoming: preserved
        res = self.verb("chain_delete", chain_id=cid)
        self.assertEqual(len(res["incoming"]), 1)
        self.assertEqual(self.pkeys(), {(tid, cid, "see")})
        # the deleted entities are recorded by their own forensic events
        # under the delete request's one write_id -- but the SUBJECT ROW
        # ONLY (ruling 2026-12-01 18:11, "cascades ride on the verb"):
        # BOTH the birth and the delete rows carry the visit-4 stamp --
        # the birth's name rides historical_chains, the delete
        # mints ZERO family rows (op + uuid only; the visit-2 precedent).
        # The cascade CONSEQUENCE rows are modified-but-unclaimed: the
        # two blades' rows, and each cascade OUTGOING reblade (the
        # header's part-of and the blade's source) are re-derived on
        # replay from verb + subject + state. Incoming (tid -> cid) is
        # preserved: no row.
        self.assertEqual(
            self.sidecar_rev_rows(uuid=cid),
            [("chain / put", cid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]"),
             ("reblade / put", cid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"),
             ("chain / delete", cid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]")])
        # the births' names ride the family table; the delete adds none
        # (a delete family row would surface as an extra, NULL-less row)
        self.assertEqual(
            sorted(r[1] for r in self.chain_header_family_rows()),
            ["Alpha", "Beta"])
        # the blade births are stamped (visit 5): their text rides
        # historical_blades, not the row's value slots
        self.assertEqual(
            self.sidecar_rev_rows(uuid=a),
            [("blade / insert", a, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]"),
             ("reblade / put", a, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        self.assertEqual(
            self.sidecar_rev_rows(uuid=b),
            [("blade / insert", b, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]")])
        # exactly one mirror row: the subject header, write_rank_ordinal 1
        refs = self.history_ref_rows(res["write_id"])
        self.assertEqual([(r[2], r[3]) for r in refs], [(1, cid)])
