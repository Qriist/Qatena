"""Blades: insert / edit / move / delete, gapless order, auto-linking (SPEC 1.6, 3.5-3.8)."""
from qatena.uuid7 import new_uuid7

from helpers import QatenaTestCase, UUID_RE

# Phase 3 condensation: the history rows are IDENTITY-ONLY (op +
# subject); the payload (chain_id + blade_id + blade_body) rides
# historical_blades, 1:1 with the claiming row. The `reordered` flag
# retired (op-qualifier phase 4): the twin-firing variance rides the
# op token.


def insert(case, chain, text, index=None):
    args = {"chain": chain, "text": text}
    if index is not None:
        args["index"] = index
    return case.verb("blade_insert", **args)


class Insert(QatenaTestCase):
    def test_default_index_appends_gapless(self):
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        r1 = insert(self, cid, "first line")
        r2 = insert(self, cid, "second line")
        self.assertEqual((r1["blade"]["pos"], r2["blade"]["pos"]), (0, 1))
        self.assertEqual(r1["blade"]["chain_id"], cid)
        self.assertRegex(r1["blade"]["blade_id"], UUID_RE)
        self.assertEqual(self.positions(cid), [r1["blade"]["blade_id"], r2["blade"]["blade_id"]])
        self.assert_gapless(cid)
        self.assertEqual(r1["minted"], [])
        self.assertEqual(r1["candidates"], [])

    def test_insert_at_0_middle_end(self):
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        a = insert(self, cid, "first line")["blade"]
        c = insert(self, cid, "third line")["blade"]
        b = insert(self, cid, "second line", index=1)["blade"]
        self.assertEqual(b["pos"], 1)
        self.assertEqual(self.positions(cid), [a["blade_id"], b["blade_id"], c["blade_id"]])
        self.assert_gapless(cid)
        # composite reflects the same order
        g = self.verb("get", id=cid)
        self.assertEqual([x["blade_id"] for x in g["blades"]], [a["blade_id"], b["blade_id"], c["blade_id"]])

    def test_insert_index_above_count_invalid_nothing_persisted(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        a = insert(self, cid, "first line")["blade"]["blade_id"]
        b = insert(self, cid, "second line")["blade"]["blade_id"]
        n = self.log_count()
        self.expect_error("invalid_index", "blade_insert",
                          chain=cid, text="third line", index=3)
        self.assertEqual(self.positions(cid), [a, b])
        self.assert_gapless(cid)
        # the failed write rolled back: its write_id was minted but the
        # spanning tx stored nothing
        self.assertEqual(self.log_count(), n)

    def test_insert_negative_index_validation_failed(self):
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        self.expect_error("validation_failed", "blade_insert",
                          chain=cid, text="x", index=-1)

    def test_insert_unknown_chain_not_found(self):
        self.expect_error("not_found", "blade_insert", chain="Missing", text="x")


class Edit(QatenaTestCase):
    def test_edit_replaces_text_and_reports_pos(self):
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        bid = insert(self, cid, "first line")["blade"]["blade_id"]
        res = self.verb("blade_edit", blade_id=bid, text="first line edited")
        self.assertEqual(res["blade"]["blade_id"], bid)
        self.assertEqual(res["blade"]["text"], "first line edited")
        self.assertEqual(res["blade"]["pos"], 0)
        self.assertEqual(res["blade"]["chain_id"], cid)
        self.assertIn("write_id", res)
        self.assertEqual(res["deleted"], [])  # SPEC 1.6: both lists in the response
        self.assertEqual(self.verb("get", id=bid)["text"], "first line edited")
        self.assert_gapless(cid)

    def test_edit_unknown_not_found(self):
        self.expect_error("not_found", "blade_edit", blade_id=new_uuid7(), text="x")

    def test_edit_missing_text_validation_failed(self):
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        bid = insert(self, cid, "first line")["blade"]["blade_id"]
        self.expect_error("validation_failed", "blade_edit", blade_id=bid)

    def test_edit_reconciliation_deleted_list_in_response_SPEC_1_6(self):
        # SPEC 1.6: reconciliation returns BOTH lists — stale refs as `deleted`
        # reblade dicts (same shape as `minted`), new refs as `minted`.
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        tid = self.insert_open_item("anvil")
        bid = insert(self, cid, "the anvil glows")["blade"]["blade_id"]
        self.assertEqual(self.pkeys(), {(bid, tid, "name-ref")})
        res = self.verb("blade_edit", blade_id=bid, text="the hammer glows")
        self.assertEqual(res["deleted"],
                         [{"src": bid, "dst": tid, "kind": "name-ref"}])
        self.assertEqual(res["minted"], [])
        self.assertEqual(self.pkeys(), set())
        res = self.verb("blade_edit", blade_id=bid, text="anvil again")
        self.assertEqual(res["deleted"], [])
        self.assertEqual(res["minted"],
                         [{"src": bid, "dst": tid, "kind": "name-ref"}])


class Move(QatenaTestCase):
    def test_move_within_chain(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        a = insert(self, cid, "first line")["blade"]["blade_id"]
        b = insert(self, cid, "second line")["blade"]["blade_id"]
        c = insert(self, cid, "third line")["blade"]["blade_id"]
        # index is measured after removal: [a, b, c] -> move c to 0 -> [c, a, b]
        n = self.log_count()
        res = self.verb("blade_move", blade_id=c, index=0)
        self.assertEqual(res["blade"]["blade_id"], c)
        self.assertEqual(res["blade"]["pos"], 0)
        self.assertEqual(res["blade"]["chain_id"], cid)
        self.assertEqual(self.positions(cid), [c, a, b])
        self.assert_gapless(cid)
        # same-chain reposition: the blade row claims ONE stamped row
        # (visit 5 -- the O1 shape's value slots no longer ride the row;
        # the payload -- destination chain, blade, text -- rides
        # historical_blades, and every same-chain move mints
        # `blade / move / reordered` -- phase 4: the shift-gate
        # aggregate rides the token), and
        # the order change itself is recorded by the historical_blade_order
        # snapshot (a genuine rebuild: the post-verb slot list, anchored
        # on the move row)
        self.assertIn("write_id", res)
        rows = self.history_ref_rows(res["write_id"])
        self.assertEqual([(r[2], r[3]) for r in rows], [(1, c)])
        self.assertEqual(
            self.sidecar_rev_rows(c)[-1],
            ("blade / move / reordered", c))
        self.assertEqual(self.log_count(), n + 1)
        anchor = rows[0][0]
        self.assertEqual(
            self.blade_family_rows(history_id=anchor),
            [(anchor, cid, c, "third line")])
        self.assertEqual(
            self.blade_family_write_ids(history_id=anchor),
            [res["write_id"]])
        self.assertEqual(
            self.order_snapshot_rows(history_id=anchor),
            [(anchor, res["write_id"], cid, c, 0),
             (anchor, res["write_id"], cid, a, 1),
             (anchor, res["write_id"], cid, b, 2)])

    def test_move_across_chains_gapless_both_uuid_and_reblades_stable(self):
        c1 = self.verb("chain_put", name="Alpha")["chain_id"]
        c2 = self.verb("chain_put", name="Beta")["chain_id"]
        a = insert(self, c1, "first line")["blade"]["blade_id"]
        m = insert(self, c1, "second line")["blade"]["blade_id"]
        b = insert(self, c2, "third line")["blade"]["blade_id"]
        self.verb("reblade_put", src=a, dst=b, kind="see")
        before = self.pkeys()
        res = self.verb("blade_move", blade_id=m, to_chain=c2, index=0)
        self.assertEqual(res["blade"]["chain_id"], c2)
        self.assertEqual(res["blade"]["pos"], 0)
        self.assertEqual(self.positions(c1), [a])
        self.assertEqual(self.positions(c2), [m, b])
        self.assert_gapless(c1)
        self.assert_gapless(c2)
        # blade UUID and its reblades are unchanged
        self.assertEqual(self.pkeys(), before)

    def test_move_invalid_index_nothing_persisted(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        a = insert(self, cid, "first line")["blade"]["blade_id"]
        b = insert(self, cid, "second line")["blade"]["blade_id"]
        n = self.log_count()
        # after removal the chain has 1 blade: valid indices 0..1
        self.expect_error("invalid_index", "blade_move", blade_id=a, index=2)
        self.assertEqual(self.positions(cid), [a, b])
        # the failed write rolled back: nothing stored
        self.assertEqual(self.log_count(), n)

    def test_move_unknown_not_found(self):
        self.expect_error("not_found", "blade_move", blade_id=new_uuid7())


class Delete(QatenaTestCase):
    def test_delete_gapless_outgoing_cascade_incoming_reported(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        a = insert(self, cid, "first line")["blade"]["blade_id"]
        b = insert(self, cid, "second line")["blade"]["blade_id"]
        c = insert(self, cid, "third line")["blade"]["blade_id"]
        tid = self.insert_open_item("anvil")
        self.verb("reblade_put", src=a, dst=b, kind="see")       # outgoing from a
        self.verb("reblade_put", src=tid, dst=a, kind="source")  # incoming to a
        n = self.log_count()
        res = self.verb("blade_delete", blade_id=a)
        self.assertIn("write_id", res)
        self.assertEqual(self.positions(cid), [b, c])
        self.assert_gapless(cid)
        # outgoing cascade-deleted; incoming preserved and reported
        self.assertEqual(self.pkeys(), {(tid, a, "source")})
        self.assertEqual(len(res["incoming"]), 1)
        inc = res["incoming"][0]
        self.assertEqual((inc["src"], inc["dst"], inc["kind"]), (tid, a, "source"))
        # blade_delete claims the SUBJECT ROW ONLY (ruling 2026-12-01
        # 18:11, "cascades ride on the verb") -- ONE stamped row for the
        # deleted blade (visit 5: the forensic text no longer rides the
        # row; the DYING text rides historical_blades -- phase 4: the
        # reorder flag retired, the token carries `blade / delete /
        # reordered`). The blade was NOT at its chain's tail ([a, b,
        # c], a at 0) -- a genuine rebuild: the twin carries the
        # post-verb slot list, anchored on the delete row. The
        # cascade-deleted OUTGOING reblade (a -> b, kind see) is
        # modified-but-unclaimed: re-derived on replay from verb +
        # subject + state. Incoming (tid -> a) is preserved, no row.
        self.assertEqual(
            self.sidecar_rev_rows(uuid=a)[-1:],
            [("blade / delete / reordered", a)])
        self.assertEqual(
            [(r[2], r[3]) for r in self.history_ref_rows(res["write_id"])],
            [(1, a)])
        anchor = self.history_ref_rows(res["write_id"])[0][0]
        self.assertEqual(
            self.blade_family_rows(history_id=anchor),
            [(anchor, cid, a, "first line")])
        self.assertEqual(
            self.blade_family_write_ids(history_id=anchor),
            [res["write_id"]])
        self.assertEqual(
            self.order_snapshot_rows(history_id=anchor),
            [(anchor, res["write_id"], cid, b, 0),
             (anchor, res["write_id"], cid, c, 1)])
        self.assertEqual(self.log_count(), n + 1)

    def test_delete_unknown_not_found(self):
        self.expect_error("not_found", "blade_delete", blade_id=new_uuid7())


class AutoLink(QatenaTestCase):
    def test_exact_multiword_chain_name_mints_one(self):
        cid = self.verb("chain_put", name="The Forge")["chain_id"]
        res = insert(self, cid, "visit the forge at dawn")
        self.assertEqual(res["blade"]["pos"], 0)
        self.assertEqual(res["minted"],
                         [{"src": res["blade"]["blade_id"], "dst": cid, "kind": "name-ref"}])
        self.assertEqual(res["candidates"], [])
        self.assertIn((res["blade"]["blade_id"], cid, "name-ref"), self.pkeys())

    def test_near_miss_is_candidate_not_linked(self):
        cid = self.verb("chain_put", name="Forge")["chain_id"]
        res = insert(self, cid, "the forges gleam")
        self.assertEqual(res["minted"], [])
        self.assertLessEqual(len(res["candidates"]), 5)
        self.assertIn({"name": "Forge", "space": "chain", "token": "forges"},
                      res["candidates"])
        self.assertEqual(self.pkeys(), set())

    def test_prefix_of_alias_is_candidate(self):
        self.insert_open_item("blacksmith")
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        res = insert(self, cid, "set the black on stone")
        self.assertEqual(res["minted"], [])
        self.assertIn({"name": "blacksmith", "space": "open_item", "token": "black"},
                      res["candidates"])
        self.assertEqual(self.pkeys(), set())

    def test_cross_space_exact_mints_one_per_space(self):
        cid = self.verb("chain_put", name="The Forge")["chain_id"]
        tid = self.insert_open_item("the forge")
        res = insert(self, cid, "the forge is open")
        self.assertEqual(len(res["minted"]), 2)
        self.assertEqual({m["dst"] for m in res["minted"]}, {cid, tid})
        self.assertTrue(all(m["kind"] == "name-ref"
                            and m["src"] == res["blade"]["blade_id"]
                            for m in res["minted"]))

    def test_edit_reconciliation_stale_gone_new_minted(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        tid = self.insert_open_item("anvil")
        bid = insert(self, cid, "the anvil glows")["blade"]["blade_id"]
        self.assertEqual(self.pkeys(), {(bid, tid, "name-ref")})
        # the insert mints its ONE row (stamped, visit 5 -- the text
        # rides historical_blades); the autolinked
        # name-ref is a disk-only consequence (ruled 2026-12-02, one
        # user-requestable verb = one history_id; explicit reblade_put is
        # the first-class path)
        self.assertEqual(
            self.sidecar_rev_rows(uuid=bid),
            [("blade / insert / simple", bid)])
        anchor = self.sidecar_history_rows(uuid=bid)[0][0]
        self.assertEqual(
            self.blade_family_rows(history_id=anchor),
            [(anchor, cid, bid, "the anvil glows")])
        self.assertEqual(
            self.blade_family_write_ids(history_id=anchor),
            [self.sidecar_history_rows(uuid=bid)[0][1]])
        # old match drops out -> stale ref deleted (disk only; NO row --
        # the autolink consequence)
        res = self.verb("blade_edit", blade_id=bid, text="the hammer glows")
        self.assertEqual(res["minted"], [])
        self.assertEqual(self.pkeys(), set())
        self.assertEqual(
            self.sidecar_rev_rows(uuid=bid)[-1:],
            [("blade / edit", bid)])
        anchor = self.sidecar_history_rows(uuid=bid)[-1][0]
        self.assertEqual(
            self.blade_family_rows(history_id=anchor),
            [(anchor, cid, bid, "the hammer glows")])
        # a match reappears -> ref minted again (disk only; NO row)
        res = self.verb("blade_edit", blade_id=bid, text="anvil again")
        self.assertEqual(res["minted"],
                         [{"src": bid, "dst": tid, "kind": "name-ref"}])
        self.assertEqual(self.pkeys(), {(bid, tid, "name-ref")})
        self.assertEqual(
            self.sidecar_rev_rows(uuid=bid)[-1:],
            [("blade / edit", bid)])
        anchor = self.sidecar_history_rows(uuid=bid)[-1][0]
        self.assertEqual(
            self.blade_family_rows(history_id=anchor),
            [(anchor, cid, bid, "anvil again")])

    def test_edit_same_text_keeps_ref_without_remint(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        tid = self.insert_open_item("anvil")
        bid = insert(self, cid, "the anvil glows")["blade"]["blade_id"]
        n = self.log_count()
        res = self.verb("blade_edit", blade_id=bid, text="the anvil glows")
        self.assertEqual(res["minted"], [])
        self.assertEqual(self.pkeys(), {(bid, tid, "name-ref")})
        # a no-op edit (old == new, no stale refs) is a zero-event write:
        # the write_id is minted-but-unrecorded, the count stays flat
        self.assertEqual(self.history_ref_rows(res["write_id"]), [])
        self.assertEqual(self.log_count(), n)

    def test_chain_put_does_not_autolink(self):
        self.insert_open_item("anvil")
        res = self.verb("chain_put", name="Anvil")
        self.assertNotIn("minted", res)
        self.assertNotIn("candidates", res)
        self.assertEqual(self.pkeys(), set())

    def test_candidate_cap_five(self):
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        for i in range(6):
            self.insert_open_item("base%d" % i)
        res = insert(self, cid, "a base of operations")
        self.assertEqual(res["minted"], [])
        self.assertEqual(len(res["candidates"]), 5)  # 6 near-misses, capped at 5
        for c in res["candidates"]:
            self.assertIn(c["name"], {"base%d" % i for i in range(6)})

    def test_unflagged_intention_still_autolinks(self):
        # a freshly minted intention defaults no_autolink to 0: its exact
        # name in blade text mints a name-ref as before (SPEC 1.6)
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["chain_id"]
        sid = self.conn.execute(
            "SELECT intention_id FROM vIntentions WHERE intention_name = 'Vault'").fetchone()["intention_id"]
        res = insert(self, cid, "the vault opens")
        self.assertEqual(
            res["minted"],
            [{"src": res["blade"]["blade_id"], "dst": sid, "kind": "name-ref"}])
        self.assertEqual(res["candidates"], [])
        self.assertIn((res["blade"]["blade_id"], sid, "name-ref"), self.pkeys())

    def test_flagged_intention_silenced_exact_mint(self):
        # a no_autolink=1 intention is absent from the alias registry: the
        # exact name mints no name-ref and surfaces in no candidate set
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vault"}])["chain_id"]
        res = self.verb("intention", action="put", name="Vault", no_autolink=1)
        self.assertEqual(res["no_autolink"], 1)
        res = insert(self, cid, "the vault opens")
        self.assertEqual(res["minted"], [])
        self.assertEqual(res["candidates"], [])
        self.assertEqual(self.pkeys(), set())

    def test_flagged_intention_silenced_candidates(self):
        # the flag silences candidate suggestions too, and clearing it
        # restores them
        cid = self.verb("chain_put", name="Alpha",
                        intentions=[{"name": "Vaults"}])["chain_id"]
        res = insert(self, cid, "the vault opens")
        self.assertEqual(res["minted"], [])
        self.assertIn({"name": "Vaults", "space": "intention", "token": "vault"},
                      res["candidates"])
        self.verb("intention", action="put", name="Vaults", no_autolink=1)
        res = self.verb("blade_edit", blade_id=res["blade"]["blade_id"],
                        text="the vault opens wide")
        self.assertEqual(res["minted"], [])
        self.assertEqual(res["candidates"], [])
        self.verb("intention", action="put", name="Vaults", no_autolink=0)
        res = self.verb("blade_edit", blade_id=res["blade"]["blade_id"],
                        text="the vault opens wider")
        self.assertIn({"name": "Vaults", "space": "intention", "token": "vault"},
                      res["candidates"])
        self.assertEqual(self.pkeys(), set())

    # -- the name-ref SYNC (user ruling 2026-12-25) ----------------------

    def test_chain_mint_syncs_existing_blades(self):
        # a chain minted whose name appears in PRE-EXISTING blade text:
        # the sync (the same transaction that mints the stratum) mints
        # the refs at mint time -- blade -> chain, the autolink direction
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        bid = insert(self, cid, "the forge awaits")["blade"]["blade_id"]
        res = self.verb("chain_put", name="The Forge")
        self.assertIn((bid, res["chain_id"], "name-ref"), self.pkeys())

    def test_intention_mint_syncs_existing_blades(self):
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        bid = insert(self, cid, "the vault opens")["blade"]["blade_id"]
        res = self.verb("intention", action="put", name="Vault")
        self.assertIn((bid, res["intention_id"], "name-ref"), self.pkeys())

    def test_open_item_mint_syncs_existing_blades(self):
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        bid = insert(self, cid, "the anvil glows")["blade"]["blade_id"]
        res = self.verb("open_item", action="put", name="Anvil")
        self.assertIn((bid, res["open_item_id"], "name-ref"), self.pkeys())

    def test_sync_mints_no_history_rows(self):
        # disk-only (the autolink-consequence category, ruled 2026-12-02):
        # the mint's write carries its OWN row only -- the sync adds NONE
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        insert(self, cid, "the forge awaits")
        res = self.verb("chain_put", name="The Forge")
        self.assertEqual(
            self.sidecar_rev_rows(uuid=res["chain_id"]),
            [("chain / put", res["chain_id"])])

    def test_flagged_mint_skips_the_sync(self):
        # a no_autolink=1 mint is not in the name-ref space at all: the
        # sync skips it (the registry excludes it)
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        insert(self, cid, "the vault opens")
        self.verb("intention", action="put", name="Vault", no_autolink=1)
        self.assertEqual(self.pkeys(), set())

    def test_flip_does_not_re_sync(self):
        # a later 1->0 flip does NOT re-sync (the flag governs the
        # registry going forward; the NEXT blade write picks the name up)
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        bid = insert(self, cid, "the vault opens")["blade"]["blade_id"]
        self.verb("intention", action="put", name="Vault", no_autolink=1)
        self.verb("intention", action="put", name="Vault", no_autolink=0)
        # the flip minted no refs -- the OLD blade stays unlinked
        self.assertEqual(self.pkeys(), set())
        # the next blade write autolinks it (the registry reads live rows)
        res = insert(self, cid, "the vault opens wider")
        sid = self.intention_ids(name="Vault")[0]
        self.assertEqual(
            res["minted"],
            [{"src": res["blade"]["blade_id"], "dst": sid,
              "kind": "name-ref"}])
        self.assertNotIn((bid, sid, "name-ref"), self.pkeys())

    def test_explicit_put_onto_a_sync_minted_edge_is_a_no_op(self):
        # the identical bare re-put claims nothing (a true no-op -- the
        # 2026-12-09 put semantics)
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        bid = insert(self, cid, "the forge awaits")["blade"]["blade_id"]
        res = self.verb("chain_put", name="The Forge")
        n = self.log_count()
        self.verb("reblade_put", src=bid, dst=res["chain_id"],
                  kind="name-ref")
        self.assertEqual(self.log_count(), n)

    def test_explicit_note_put_claims_the_sync_minted_edge(self):
        # the note CHANGE modifies the edge row -> claims exactly ONE
        # row (the 2026-12-09 note rule); subject = the src (the blade)
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        bid = insert(self, cid, "the forge awaits")["blade"]["blade_id"]
        res = self.verb("chain_put", name="The Forge")
        n = self.log_count()
        self.verb("reblade_put", src=bid, dst=res["chain_id"],
                  kind="name-ref", note="synced at mint")
        self.assertEqual(self.log_count(), n + 1)
        edge = self.reblades(src_uuid=bid, dst_uuid=res["chain_id"])
        self.assertEqual(len(edge), 1)
        # the row shape: (src, dst, kind, note, created)
        self.assertEqual(edge[0][3], "synced at mint")
