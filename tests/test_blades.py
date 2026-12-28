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
        # same-chain reposition: the blade row claims ONE row -- the
        # BASE token `blade / move` (user ruling 2026-12-26: every move
        # writes the SAME footprint -- ONE historical_blade_moves row --
        # so the qualified pair is dead under the shape rule). MOVE
        # LEFT historical_blades (no family row -- the text stands in
        # the blade's own insert row); the twin is retired (the table
        # dropped); the landing rides ONE moves row (dst chain + the
        # resolved index)
        self.assertIn("write_id", res)
        rows = self.history_ref_rows(res["write_id"])
        self.assertEqual([(r[2], r[3]) for r in rows], [(1, c)])
        self.assertEqual(
            self.sidecar_rev_rows(c)[-1],
            ("blade / move", c))
        self.assertEqual(self.log_count(), n + 1)
        anchor = rows[0][0]
        self.assertEqual(
            self.blade_family_rows(history_id=anchor), [])
        self.assertEqual(
            self.blade_move_rows(history_id=anchor),
            [(anchor, res["write_id"], c, cid, 0)])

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
        # blade_delete claims its row ALONE (ruling 2026-12-01 18:11,
        # "cascades ride on the verb"; user ruling 2026-12-26: delete
        # records NOTHING beyond it -- no family row, no twin). The
        # BASE token `blade / delete` (the qualified pair is dead under
        # the shape rule). The blade was NOT at its chain's tail ([a, b,
        # c], a at 0) -- the LIVE side still reorders gapless, but the
        # recording is the identity row alone: the replay contract is
        # fully carried by subject + the verb's mechanics (the chain
        # resolves from the blade, the shift re-derives). The
        # cascade-deleted OUTGOING reblade (a -> b, kind see) is
        # modified-but-unclaimed: re-derived on replay from verb +
        # subject + state. Incoming (tid -> a) is preserved, no row.
        self.assertEqual(
            self.sidecar_rev_rows(uuid=a)[-1:],
            [("blade / delete", a)])
        self.assertEqual(
            [(r[2], r[3]) for r in self.history_ref_rows(res["write_id"])],
            [(1, a)])
        anchor = self.history_ref_rows(res["write_id"])[0][0]
        # NO family row for the delete (the dying text stands in the
        # blade's own insert row); the blade-order twin is DROPPED
        # entirely (user ruling 2026-12-26) -- no twin surface remains
        self.assertEqual(self.blade_family_rows(history_id=anchor), [])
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


class Epithet(QatenaTestCase):
    """The epithet (user ruling 2026-12-28): an optional key-like
    working-reference label on a blade -- NOT summonable content, no
    alias/name-ref/addressing. Per-chain CASE-SENSITIVE uniqueness (the
    BINARY register); empty/whitespace == absent (the NULL ordinal);
    collisions auto-dedupe to `epithet::blade_id` with a response flag
    on all four verbs; the return shape splits: no epithet -> the body
    string, epithet present -> {blade_epithet, blade_body}."""

    def _chain(self, name):
        return self.verb("chain_put", name=name)["chain_id"]

    def _register(self):
        return dict(self.conn.execute(
            "SELECT epithet, epithet_ordinal FROM epithets").fetchall())

    def _live_ordinal(self, bid):
        return self.conn.execute(
            "SELECT blade_epithet_ordinal FROM blades WHERE blade_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (bid,)).fetchone()[0]

    # -- insert -------------------------------------------------------------

    def test_insert_with_epithet_round_trips(self):
        cid = self._chain("Alpha")
        r = self.verb("blade_insert", chain=cid, text="the body", epithet="Key")
        self.assertEqual(r["blade"]["text"],
                         {"blade_epithet": "Key", "blade_body": "the body"})
        self.assertNotIn("epithet_deduped", r)
        bid = r["blade"]["blade_id"]
        # the register grew (verb-assigned); the live ordinal points at it
        reg = self._register()
        self.assertEqual(list(reg), ["Key"])
        self.assertEqual(self._live_ordinal(bid), reg["Key"])
        # every blade-returning read surface renders the payload
        g = self.verb("get", id=bid)
        self.assertEqual(g["text"],
                         {"blade_epithet": "Key", "blade_body": "the body"})
        comp = self.verb("get", id=cid)
        self.assertEqual(comp["blades"][0]["text"],
                         {"blade_epithet": "Key", "blade_body": "the body"})
        lst = self.verb("list", space="chain", include_blades=True)
        self.assertEqual(lst["items"][0]["blades"][0]["text"],
                         {"blade_epithet": "Key", "blade_body": "the body"})

    def test_insert_without_epithet_returns_the_body_string(self):
        cid = self._chain("Alpha")
        r = self.verb("blade_insert", chain=cid, text="the body")
        self.assertEqual(r["blade"]["text"], "the body")
        self.assertIsNone(self._live_ordinal(r["blade"]["blade_id"]))
        self.assertEqual(self._register(), {})  # verb-assigned: nothing registered

    def test_blank_epithet_is_absent(self):
        cid = self._chain("Alpha")
        r = self.verb("blade_insert", chain=cid, text="the body",
                      epithet="   ")
        self.assertEqual(r["blade"]["text"], "the body")
        self.assertIsNone(self._live_ordinal(r["blade"]["blade_id"]))
        self.assertEqual(self._register(), {})

    def test_epithet_scope_is_per_chain_and_case_sensitive(self):
        c1 = self._chain("Alpha")
        c2 = self._chain("Beta")
        a = self.verb("blade_insert", chain=c1, text="a", epithet="Key")
        b = self.verb("blade_insert", chain=c2, text="b", epithet="Key")
        c = self.verb("blade_insert", chain=c1, text="c", epithet="key")
        # no dedupe on any of them: per-chain scope + BINARY register
        for r in (a, b, c):
            self.assertNotIn("epithet_deduped", r)
        reg = self._register()
        self.assertEqual(set(reg), {"Key", "key"})
        self.assertNotEqual(reg["Key"], reg["key"])
        self.assertEqual(self._live_ordinal(a["blade"]["blade_id"]), reg["Key"])
        self.assertEqual(self._live_ordinal(c["blade"]["blade_id"]), reg["key"])

    def test_insert_collision_dedupes_and_flags(self):
        cid = self._chain("Alpha")
        first = self.verb("blade_insert", chain=cid, text="a", epithet="Key")
        second = self.verb("blade_insert", chain=cid, text="b", epithet="Key")
        self.assertNotIn("epithet_deduped", first)
        self.assertTrue(second["epithet_deduped"])
        bid2 = second["blade"]["blade_id"]
        # the stored epithet is the mangled form; the response shows it
        self.assertEqual(second["blade"]["text"],
                         {"blade_epithet": f"Key::{bid2}", "blade_body": "b"})
        self.assertEqual(self._live_ordinal(bid2), self._register()[f"Key::{bid2}"])
        # the first blade is untouched
        self.assertEqual(first["blade"]["text"],
                         {"blade_epithet": "Key", "blade_body": "a"})

    # -- edit -----------------------------------------------------------------

    def test_edit_rename_is_a_content_change(self):
        self.attach_sidecar()
        cid = self._chain("Alpha")
        bid = self.verb("blade_insert", chain=cid, text="the body",
                        epithet="A")["blade"]["blade_id"]
        n = self.log_count()
        r = self.verb("blade_edit", blade_id=bid, text="the body", epithet="B")
        self.assertEqual(r["blade"]["text"],
                         {"blade_epithet": "B", "blade_body": "the body"})
        # an epithet change CLAIMS the row (content) -- same one-row shape
        self.assertEqual(self.log_count(), n + 1)
        # the family row's post-image renders the new epithet
        rows = self.conn.execute(
            "SELECT blade_epithet FROM hist.vHistorical_blades "
            "WHERE blade_id = ? ORDER BY history_ordinal", (bid,)).fetchall()
        self.assertEqual([x["blade_epithet"] for x in rows], ["A", "B"])

    def test_edit_omitted_epithet_leaves_it_unchanged(self):
        cid = self._chain("Alpha")
        bid = self.verb("blade_insert", chain=cid, text="a",
                        epithet="Key")["blade"]["blade_id"]
        r = self.verb("blade_edit", blade_id=bid, text="a2")
        self.assertEqual(r["blade"]["text"],
                         {"blade_epithet": "Key", "blade_body": "a2"})

    def test_edit_blank_epithet_clears_it(self):
        self.attach_sidecar()
        cid = self._chain("Alpha")
        bid = self.verb("blade_insert", chain=cid, text="a",
                        epithet="Key")["blade"]["blade_id"]
        r = self.verb("blade_edit", blade_id=bid, text="a", epithet="")
        self.assertEqual(r["blade"]["text"], "a")
        self.assertIsNone(self._live_ordinal(bid))
        # the family post-image records the clear (NULL)
        rows = self.conn.execute(
            "SELECT blade_epithet FROM hist.vHistorical_blades "
            "WHERE blade_id = ? ORDER BY history_ordinal", (bid,)).fetchall()
        self.assertEqual([x["blade_epithet"] for x in rows], ["Key", None])

    def test_edit_epithet_only_change_claims_the_row(self):
        self.attach_sidecar()
        cid = self._chain("Alpha")
        bid = self.verb("blade_insert", chain=cid, text="a",
                        epithet="A")["blade"]["blade_id"]
        n = self.log_count()
        r = self.verb("blade_edit", blade_id=bid, text="a", epithet="B")
        # identical text + changed epithet: the row is still claimed
        self.assertEqual(self.log_count(), n + 1)
        self.assertEqual(r["blade"]["text"],
                         {"blade_epithet": "B", "blade_body": "a"})

    def test_edit_collision_dedupes_and_flags(self):
        cid = self._chain("Alpha")
        b1 = self.verb("blade_insert", chain=cid, text="a", epithet="X")["blade"]["blade_id"]
        b2 = self.verb("blade_insert", chain=cid, text="b", epithet="Y")["blade"]["blade_id"]
        r = self.verb("blade_edit", blade_id=b2, text="b", epithet="X")
        self.assertTrue(r["epithet_deduped"])
        self.assertEqual(r["blade"]["text"],
                         {"blade_epithet": f"X::{b2}", "blade_body": "b"})
        # the incumbent keeps X
        g = self.verb("get", id=b1)
        self.assertEqual(g["text"]["blade_epithet"], "X")

    # -- move -----------------------------------------------------------------

    def test_move_cross_chain_collision_dedupes_and_flags(self):
        c1 = self._chain("Alpha")
        c2 = self._chain("Beta")
        b1 = self.verb("blade_insert", chain=c1, text="a", epithet="K")["blade"]["blade_id"]
        self.verb("blade_insert", chain=c2, text="b", epithet="K")
        r = self.verb("blade_move", blade_id=b1, to_chain=c2)
        self.assertTrue(r["epithet_deduped"])
        self.assertEqual(r["blade"]["text"],
                         {"blade_epithet": f"K::{b1}", "blade_body": "a"})

    def test_move_without_collision_has_no_flag(self):
        c1 = self._chain("Alpha")
        c2 = self._chain("Beta")
        b1 = self.verb("blade_insert", chain=c1, text="a", epithet="K")["blade"]["blade_id"]
        self.verb("blade_insert", chain=c2, text="b", epithet="Z")
        r = self.verb("blade_move", blade_id=b1, to_chain=c2)
        self.assertNotIn("epithet_deduped", r)
        self.assertEqual(r["blade"]["text"],
                         {"blade_epithet": "K", "blade_body": "a"})

    def test_move_same_chain_never_flags(self):
        cid = self._chain("Alpha")
        b1 = self.verb("blade_insert", chain=cid, text="a", epithet="K")["blade"]["blade_id"]
        self.verb("blade_insert", chain=cid, text="b", epithet="Z")
        r = self.verb("blade_move", blade_id=b1, index=1)
        self.assertNotIn("epithet_deduped", r)
        self.assertEqual(r["blade"]["text"],
                         {"blade_epithet": "K", "blade_body": "a"})

    # -- merge ----------------------------------------------------------------

    def test_merge_collision_dedupes_and_flags(self):
        survivor = self._chain("Survivor")
        fold = self._chain("Fold")
        s_blade = self.verb("blade_insert", chain=survivor, text="s",
                            epithet="K")["blade"]["blade_id"]
        f_key = self.verb("blade_insert", chain=fold, text="f1",
                          epithet="K")["blade"]["blade_id"]
        f_other = self.verb("blade_insert", chain=fold, text="f2",
                            epithet="U")["blade"]["blade_id"]
        r = self.verb("chain_merge", into=survivor, fold=fold)
        self.assertEqual(r["epithet_deduped"], [f_key])
        texts = {b["blade_id"]: b["text"] for b in r["survivor"]["blades"]}
        self.assertEqual(texts[f_key],
                         {"blade_epithet": f"K::{f_key}", "blade_body": "f1"})
        self.assertEqual(texts[f_other], {"blade_epithet": "U", "blade_body": "f2"})
        self.assertEqual(texts[s_blade], {"blade_epithet": "K", "blade_body": "s"})

    def test_merge_without_collision_has_no_flag(self):
        survivor = self._chain("Survivor")
        fold = self._chain("Fold")
        self.verb("blade_insert", chain=survivor, text="s", epithet="K")
        f = self.verb("blade_insert", chain=fold, text="f", epithet="U")
        r = self.verb("chain_merge", into=survivor, fold=fold)
        self.assertNotIn("epithet_deduped", r)
        texts = {b["blade_id"]: b["text"] for b in r["survivor"]["blades"]}
        self.assertEqual(texts[f["blade"]["blade_id"]],
                         {"blade_epithet": "U", "blade_body": "f"})

    # -- batch (TWO-PLACE) ------------------------------------------------------

    def test_batch_epithet_param_and_flag(self):
        cid = self._chain("Alpha")
        r = self.verb("batch", ops=[
            {"op": "blade_insert",
             "args_blade_insert": {"chain": cid, "text": "a", "epithet": "Key"}},
            {"op": "blade_insert",
             "args_blade_insert": {"chain": cid, "text": "b", "epithet": "Key"}},
        ])
        first, second = r["ops"]
        self.assertEqual(first["blade"]["text"],
                         {"blade_epithet": "Key", "blade_body": "a"})
        self.assertNotIn("epithet_deduped", first)
        self.assertTrue(second["epithet_deduped"])
        bid2 = second["blade"]["blade_id"]
        self.assertEqual(second["blade"]["text"]["blade_epithet"], f"Key::{bid2}")
        # the nested `args` shape works identically (the wire fallback)
        cid2 = self._chain("Beta")
        r2 = self.verb("batch", ops=[
            {"op": "blade_insert", "args": {"chain": cid2, "text": "x", "epithet": "K"}},
        ])
        self.assertEqual(r2["ops"][0]["blade"]["text"],
                         {"blade_epithet": "K", "blade_body": "x"})

    def test_batch_edit_epithet_param(self):
        cid = self._chain("Alpha")
        bid = self.verb("blade_insert", chain=cid, text="a")["blade"]["blade_id"]
        r = self.verb("batch", ops=[
            {"op": "blade_edit",
             "args_blade_edit": {"blade_id": bid, "text": "a", "epithet": "K"}},
        ])
        self.assertEqual(r["ops"][0]["blade"]["text"],
                         {"blade_epithet": "K", "blade_body": "a"})

    # -- not summonable ---------------------------------------------------------

    def test_epithet_is_not_summonable(self):
        cid = self._chain("Alpha")
        self.verb("chain_put", name="Widget")  # an alias-registry entity
        # a blade WHOSE EPITHET matches the entity's name: no name-ref
        # mints (the epithet never enters the alias registry)
        r = self.verb("blade_insert", chain=cid, text="unrelated words",
                      epithet="Widget")
        self.assertEqual(r["minted"], [])
        self.assertEqual(self.reblades(), [])
        # the epithet is not an address: name-based resolution finds nothing
        self.expect_error("not_found", "get", id="Widget-x")
        g = self.verb("get", id=cid)
        # and the epithet rides ONLY the blade's own text slot
        self.assertEqual(g["blades"][0]["text"]["blade_epithet"], "Widget")

    def test_body_autolink_still_works_alongside_epithets(self):
        cid = self._chain("Alpha")
        self.verb("chain_put", name="Widget")
        r = self.verb("blade_insert", chain=cid, text="the Widget appears",
                      epithet="Key")
        # the BODY still autolinks exactly as before -- the epithet adds
        # no alias source and disturbs nothing
        self.assertEqual(len(r["minted"]), 1)
        self.assertEqual(r["minted"][0]["kind"], "name-ref")

    # -- recording ----------------------------------------------------------------

    def test_family_row_carries_the_epithet_postimage(self):
        self.attach_sidecar()
        cid = self._chain("Alpha")
        bid = self.verb("blade_insert", chain=cid, text="a",
                        epithet="Key")["blade"]["blade_id"]
        row = self.conn.execute(
            "SELECT blade_epithet FROM hist.vHistorical_blades "
            "WHERE blade_id = ?", (bid,)).fetchone()
        self.assertEqual(row["blade_epithet"], "Key")
        # the sidecar twin registered the text (its own sequence, never
        # cross-file: the sidecar ordinal resolves to the SAME text)
        twin = self.conn.execute(
            "SELECT e.epithet FROM hist.historical_blades f "
            "JOIN hist.historical_epithets e "
            "ON e.epithet_ordinal = f.blade_epithet_ordinal "
            "JOIN hist.historical_uuids g "
            "ON g.uuid_ordinal = f.blade_uuid_ordinal WHERE g.uuid = ?",
            (bid,)).fetchone()
        self.assertEqual(twin["epithet"], "Key")

    def test_footprint_unchanged_no_new_op_token(self):
        # the epithet rides the EXISTING blade family rows -- the op-token
        # footprint is IDENTICAL with and without an epithet (user ruling
        # 2026-12-28: no new token mints under the shape rule)
        self.attach_sidecar()
        c1 = self._chain("Alpha")
        c2 = self._chain("Beta")
        plain = self.verb("blade_insert", chain=c1, text="p")
        labeled = self.verb("blade_insert", chain=c2, text="l", epithet="Key")
        mid_plain = self.verb("blade_insert", chain=c1, text="m", index=0)
        mid_labeled = self.verb("blade_insert", chain=c2, text="m2",
                                index=0, epithet="Key")
        def ops_for(bid):
            return [r["op"] for r in self.conn.execute(
                "SELECT o.op_class || ' / ' || o.op_action || ' / ' || o.op_qualifier AS op "
                "FROM hist.history h JOIN hist.historical_ops o "
                "ON o.op_id = h.op_id "
                "JOIN hist.historical_uuids u ON u.uuid_ordinal = h.subject_uuid_ordinal "
                "WHERE u.uuid = ? ORDER BY h.history_ordinal", (bid,))]
        self.assertEqual(ops_for(plain["blade"]["blade_id"]),
                         ops_for(labeled["blade"]["blade_id"]))
        self.assertEqual(ops_for(plain["blade"]["blade_id"]),
                         ["blade / insert / simple"])
        self.assertEqual(ops_for(mid_labeled["blade"]["blade_id"]),
                         ["blade / insert / reordered"])
        # the argument table fires exactly as it would without an epithet
        n_ins = self.conn.execute(
            "SELECT COUNT(*) c FROM hist.historical_blade_inserts").fetchone()["c"]
        self.assertEqual(n_ins, 2)  # the two mid-chain inserts, no more

    def test_edit_family_postimage_and_dedupe_recording(self):
        self.attach_sidecar()
        cid = self._chain("Alpha")
        b1 = self.verb("blade_insert", chain=cid, text="a", epithet="X")["blade"]["blade_id"]
        b2 = self.verb("blade_insert", chain=cid, text="b", epithet="Y")["blade"]["blade_id"]
        r = self.verb("blade_edit", blade_id=b2, text="b", epithet="X")
        self.assertTrue(r["epithet_deduped"])
        # the family post-image carries the MANGLED stored form
        row = self.conn.execute(
            "SELECT blade_epithet FROM hist.vHistorical_blades "
            "WHERE blade_id = ? ORDER BY history_ordinal DESC LIMIT 1",
            (b2,)).fetchone()
        self.assertEqual(row["blade_epithet"], f"X::{b2}")
