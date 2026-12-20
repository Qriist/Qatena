"""Split / merge / delete policies, batch atomicity, the write timeline
(SPEC 1.4, 1.5, 1.7, 3.2-3.4, 3.9, 3.17)."""
from qatena.uuid7 import new_uuid7

from helpers import QatenaTestCase, ISO_RE, UUID_RE, UUID7_RE

# Phase 2 visit 5 (the blade family): the blade op rows carry the
# IN_DISCUSSION stamp in the value slots; the payload rides
# historical_blades.
BLADE_STAMP = "[PHASE 2][COMPLETE]"
REBLADE_STAMP = "[PHASE 2][COMPLETE]"  # flipped at the user confirmation 2026-12-10


def insert(case, chain, text, index=None):
    args = {"chain": chain, "text": text}
    if index is not None:
        args["index"] = index
    return case.verb("blade_insert", **args)


class Split(QatenaTestCase):
    def test_split_blades_and_reblades_travel(self):
        self.attach_sidecar()
        sid = self.verb("chain_put", name="Source")["chain_id"]
        b1 = insert(self, sid, "first line")["blade"]["blade_id"]
        b2 = insert(self, sid, "second line")["blade"]["blade_id"]
        b3 = insert(self, sid, "third line")["blade"]["blade_id"]
        tid = self.insert_open_item("anvil")
        self.verb("reblade_put", src=b1, dst=b3, kind="see")      # src stays, dst travels
        self.verb("reblade_put", src=tid, dst=b2, kind="source")  # dst travels
        before = self.pkeys()
        res = self.verb("chain_split", source=sid, blades=[b3, b2], name="Offcut")
        nid = res["new"]["chain_id"]
        self.assertRegex(nid, UUID_RE)
        self.assertNotEqual(nid, sid)
        self.assertIn("write_id", res)
        # new chain: blades in listed order; source: remainder in original order
        self.assertEqual([b["blade_id"] for b in res["new"]["blades"]], [b3, b2])
        self.assertEqual([b["blade_id"] for b in res["source"]["blades"]], [b1])
        self.assertEqual(res["source"]["chain_id"], sid)
        self.assertEqual(res["new"]["name"], "Offcut")
        # storage agrees with the composites
        self.assertEqual(self.positions(sid), [b1])
        self.assertEqual(self.positions(nid), [b3, b2])
        self.assert_gapless(sid)
        self.assert_gapless(nid)
        # blade UUIDs and their reblades travel intact (same rows)
        self.assertEqual(self.pkeys(), before)
        self.assertEqual(self.verb("get", id=nid)["name"], "Offcut")
        self.assertEqual([b["blade_id"] for b in self.verb("get", id=sid)["blades"]], [b1])
        # ruled 2026-12-02 (one verb = one history_id): the write's ONLY
        # row is the driver (subject = the source). The header birth and
        # the travels are disk-only consequences. The historical_blade_
        # order snapshot is anchored on the driver row: both touched
        # chains' post-verb slot lists (the source may end EMPTY -> zero
        # rows for it).
        self.assertEqual(self.sidecar_rev_rows(nid), [])
        rows = self.history_ref_rows(res["write_id"])
        self.assertEqual(
            [(r[2], r[3]) for r in rows],
            [(1, sid)])
        wrows = [r for r in self.sidecar_history_rows()
                 if r[1] == res["write_id"]]
        self.assertEqual(
            [(r[4], r[5], r[3]) for r in wrows],
            [(sid, "[PHASE 2][COMPLETE]", "chain / split")])
        anchor = rows[0][0]  # the driver row
        self.assertEqual(
            self.order_snapshot_rows(history_id=anchor),
            [(anchor, res["write_id"], sid, b1, 0),
             (anchor, res["write_id"], nid, b3, 0),
             (anchor, res["write_id"], nid, b2, 1)])

    def test_split_sections_option_upserted(self):
        sid = self.verb("chain_put", name="Source")["chain_id"]
        b = insert(self, sid, "first line")["blade"]["blade_id"]
        res = self.verb("chain_split", source=sid, blades=[b], name="Offcut",
                        intentions=[{"name": "Core", "no_autolink": 1}])
        self.assertEqual(res["new"]["intentions"], ["Core"])
        self.assertEqual(self.section_no_autolink("Core"), 1)
        self.assertEqual(res["source"]["intentions"], [])

    def test_split_inherits_source_intentions_plus_additions(self):
        # 2026-12-01 ruling: the new chain starts tied to EVERY intention
        # the source is tied to, plus the supplied additions (split and
        # merge are map-symmetric); the source keeps its full membership.
        sid = self.verb("chain_put", name="Source",
                        intentions=[{"name": "Fruit"}])["chain_id"]
        b1 = insert(self, sid, "first line")["blade"]["blade_id"]
        b2 = insert(self, sid, "second line")["blade"]["blade_id"]
        res = self.verb("chain_split", source=sid, blades=[b1], name="Offcut",
                        intentions=[{"name": "Green Object"}])
        self.assertEqual(res["new"]["intentions"], ["Fruit", "Green Object"])
        self.assertEqual(res["source"]["intentions"], ["Fruit"])
        # no supplied param: pure inheritance
        res = self.verb("chain_split", source=sid, blades=[b2], name="Offcut 2")
        self.assertEqual(res["new"]["intentions"], ["Fruit"])
        self.assertEqual(res["source"]["intentions"], ["Fruit"])

    def test_split_no_autolink_presence_masked(self):
        # chain_split.intentions takes no_autolink with the same
        # presence-masking as chain_put (SPEC 3.3)
        sid = self.verb("chain_put", name="Source")["chain_id"]
        b = insert(self, sid, "first line")["blade"]["blade_id"]
        self.verb("chain_split", source=sid, blades=[b], name="Offcut",
                  intentions=[{"name": "Core", "no_autolink": 1}])
        self.assertEqual(self.section_no_autolink("Core"), 1)
        b2 = insert(self, sid, "second line")["blade"]["blade_id"]
        self.verb("chain_split", source=sid, blades=[b2], name="Offcut 2",
                  intentions=[{"name": "Core"}])
        self.assertEqual(self.section_no_autolink("Core"), 1)  # omitted
        b3 = insert(self, sid, "third line")["blade"]["blade_id"]
        self.verb("chain_split", source=sid, blades=[b3], name="Offcut 3",
                  intentions=[{"name": "Core", "no_autolink": 0}])
        self.assertEqual(self.section_no_autolink("Core"), 0)

    def test_split_unknown_blade_not_found_nothing_persisted(self):
        self.attach_sidecar()
        sid = self.verb("chain_put", name="Source")["chain_id"]
        insert(self, sid, "first line")
        chains, logs = len(self.chain_ids()), self.log_count()
        self.expect_error("not_found", "chain_split",
                          source=sid, blades=[new_uuid7()], name="Offcut")
        self.assertEqual(len(self.chain_ids()), chains)
        self.assertEqual(self.log_count(), logs)

    def test_split_foreign_blade_validation_failed(self):
        s1 = self.verb("chain_put", name="One")["chain_id"]
        s2 = self.verb("chain_put", name="Two")["chain_id"]
        b = insert(self, s2, "first line")["blade"]["blade_id"]
        self.expect_error("validation_failed", "chain_split",
                          source=s1, blades=[b], name="X")

    def test_split_blade_listed_twice_validation_failed(self):
        sid = self.verb("chain_put", name="Source")["chain_id"]
        b = insert(self, sid, "first line")["blade"]["blade_id"]
        self.expect_error("validation_failed", "chain_split",
                          source=sid, blades=[b, b], name="X")

    def test_split_name_taken_duplicate_name(self):
        self.verb("chain_put", name="Offcut")
        sid = self.verb("chain_put", name="Source")["chain_id"]
        b = insert(self, sid, "first line")["blade"]["blade_id"]
        self.expect_error("duplicate_name", "chain_split",
                          source=sid, blades=[b], name="offcut")  # case-insensitive

    def test_split_blank_blades_validation_failed(self):
        sid = self.verb("chain_put", name="Source")["chain_id"]
        self.expect_error("validation_failed", "chain_split",
                          source=sid, blades=[], name="X")


class Merge(QatenaTestCase):
    def test_merge_append_union_retargests(self):
        self.attach_sidecar()
        vid = self.verb("chain_put", name="Main",
                        intentions=[{"name": "Core"}])["chain_id"]
        did = self.verb("chain_put", name="Fold",
                        intentions=[{"name": "Extra"}, {"name": "Core"}])["chain_id"]
        v1 = insert(self, vid, "first line")["blade"]["blade_id"]
        f1 = insert(self, did, "second line")["blade"]["blade_id"]
        f2 = insert(self, did, "third line")["blade"]["blade_id"]
        tid = self.insert_open_item("anvil")
        self.verb("reblade_put", src=tid, dst=did, kind="source")  # aimed at dissolved
        self.verb("reblade_put", src=did, dst=tid, kind="see")     # dissolved's outgoing
        res = self.verb("chain_merge", into=vid, fold=did)
        self.assertIn("write_id", res)
        # blades appended in the dissolved chain's order
        self.assertEqual([b["blade_id"] for b in res["survivor"]["blades"]], [v1, f1, f2])
        self.assertEqual(self.positions(vid), [v1, f1, f2])
        self.assert_gapless(vid)
        # intention memberships unioned
        self.assertEqual(self.section_names(vid), ["Core", "Extra"])
        # reblade aimed at the dissolved header is retargeted onto the
        # survivor, AND the dissolved chain's outgoing reblade is
        # re-sourced onto the survivor (user ruling 2026-12-07:
        # "Otherwise it's not actually a merge" -- the incoming
        # treatment mirrored outward; clash-dedupe as the incoming pass)
        self.assertEqual(len(res["retargeted"]), 2)
        self.assertEqual((res["retargeted"][0]["src"], res["retargeted"][0]["dst"],
                          res["retargeted"][0]["kind"]), (tid, vid, "source"))
        self.assertEqual((res["retargeted"][1]["src"], res["retargeted"][1]["dst"],
                          res["retargeted"][1]["kind"]), (vid, tid, "see"))
        edges = self.verb("reblades_of", id=vid, direction="in")["edges"]
        self.assertIn((tid, vid, "source"),
                      {(e["src"], e["dst"], e["kind"]) for e in edges})
        out_edges = self.verb("reblades_of", id=vid, direction="out")["edges"]
        self.assertIn((vid, tid, "see"),
                      {(e["src"], e["dst"], e["kind"]) for e in out_edges})
        # dissolved header stops resolving; its reblades are gone
        self.expect_error("not_found", "get", id=did)
        self.assertEqual(self.pkeys(src_uuid=did), set())
        self.assertEqual(self.pkeys(dst_uuid=did), set())
        # The driver is the write's ONLY row (ruled 2026-12-02, one verb
        # = one history_id; supersedes the 22:21 sub-row set): it claims
        # the dissolved header (the header death IS the chain_merge --
        # the replay unit is the verb, so the driver carries the verb's
        # identity + both parameters); the travels, the map union, the
        # retarget pair, and the cascade map deaths are disk-only
        # consequences
        self.assertEqual(
            [(r[4], r[5], r[6], r[7], r[3]) for r in
             self.sidecar_history_rows() if r[1] == res["write_id"]],
            [(did, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
              "chain / merge")])
        self.assertEqual(
            [(r[2], r[3]) for r in self.history_ref_rows(res["write_id"])],
            [(1, did)])
        # MERGE TWIN-EXEMPT (user ruling 2026-12-07): the append is
        # intrinsic -- the replay unit is the verb itself (a full
        # automatic append deterministic from into/fold), so the merge
        # writes NO historical_blade_order rows under its driver (this
        # supersedes the as-is did_ids-conditional survivor snapshot)
        self.assertEqual(
            self.order_snapshot_rows(
                history_id=self.history_ref_rows(res["write_id"])[0][0]),
            [])
        # the field sweep's gap-fix (user ruling 2026-12-18): the
        # driver's family row carries the survivor's uuid -- the merge's
        # `into` parameter, whose pre-stamp value-slot carrier died with
        # the 2026-12-07 COMPLETE flip; the row SET is unchanged (the
        # driver remains the merge's ONLY history row)
        self.assertEqual(
            # walk-2 op 4: ordinal storage -- registry JOIN-RENDER of
            # the uuid string (the pin compares the response's string)
            [tuple(r) for r in self.conn.execute(
                "SELECT m.history_ordinal, u.uuid, i.uuid AS into_uuid "
                "FROM hist.historical_chain_merges m "
                "JOIN hist.historical_uuids u "
                "ON u.uuid_ordinal = m.write_uuid_ordinal "
                "JOIN hist.historical_uuids i "
                "ON i.uuid_ordinal = m.into_uuid_ordinal").fetchall()],
            [(self.history_ref_rows(res["write_id"])[0][0],
              res["write_id"], vid)])

    def test_merge_empty_fold_mints_only_the_driver(self):
        # Ruling 2026-12-01 22:21: the header death IS the chain_merge --
        # the driver mints FIRST and claims the dissolved header, so a
        # fully empty fold (no blades, no intentions, no reblades) is a
        # one-row write that appears in the timeline, no longer a
        # zero-event write
        self.attach_sidecar()
        vid = self.verb("chain_put", name="Main")["chain_id"]
        did = self.verb("chain_put", name="Fold")["chain_id"]
        res = self.verb("chain_merge", into=vid, fold=did)
        self.assertEqual(res["retargeted"], [])
        self.assertEqual([b["blade_id"] for b in res["survivor"]["blades"]], [])
        # the write's ENTIRE row set: exactly the driver
        self.assertEqual(
            [(r[4], r[5], r[6], r[7], r[3]) for r in
             self.sidecar_history_rows() if r[1] == res["write_id"]],
            [(did, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
              "chain / merge")])
        # the 1:1 mirror carries the single subject row (the write
        # appears in the timeline)
        self.assertEqual(
            [(r[2], r[3]) for r in self.history_ref_rows(res["write_id"])],
            [(1, did)])
        # no chain's order changed -> no snapshot rows
        self.assertEqual(self.order_snapshot_rows(), [])
        # the fold header is gone from the main db
        self.expect_error("not_found", "get", id=did)
        # the family row mints EVEN for an empty fold -- the sweep's
        # failing scenario was exactly this shape (a fold with no
        # position-changing rulings: the conditional ruling-order twin
        # stays silent); the carrier is the family row, not the twin
        self.assertEqual(
            # walk-2 op 4: ordinal storage -- registry JOIN-RENDER of
            # the uuid string (the pin compares the response's string)
            [tuple(r) for r in self.conn.execute(
                "SELECT m.history_ordinal, u.uuid, i.uuid AS into_uuid "
                "FROM hist.historical_chain_merges m "
                "JOIN hist.historical_uuids u "
                "ON u.uuid_ordinal = m.write_uuid_ordinal "
                "JOIN hist.historical_uuids i "
                "ON i.uuid_ordinal = m.into_uuid_ordinal").fetchall()],
            [(self.history_ref_rows(res["write_id"])[0][0],
              res["write_id"], vid)])

    def test_merge_dedupe_when_target_reblade_exists(self):
        vid = self.verb("chain_put", name="Main")["chain_id"]
        did = self.verb("chain_put", name="Fold")["chain_id"]
        tid = self.insert_open_item("anvil")
        self.verb("reblade_put", src=tid, dst=vid, kind="source")  # already exists
        self.verb("reblade_put", src=tid, dst=did, kind="source")  # would clash
        res = self.verb("chain_merge", into=vid, fold=did)
        self.assertEqual(res["retargeted"], [])  # deduped: deleted, not retargeted
        self.assertEqual(self.pkeys(src_uuid=tid), {(tid, vid, "source")})

    def test_merge_into_self_validation_failed(self):
        vid = self.verb("chain_put", name="Main")["chain_id"]
        self.expect_error("validation_failed", "chain_merge", into=vid, fold=vid)

    def test_merge_fold_not_found(self):
        vid = self.verb("chain_put", name="Main")["chain_id"]
        self.expect_error("not_found", "chain_merge", into=vid, fold=new_uuid7())


class ChainDelete(QatenaTestCase):
    def test_delete_cascades_blades_and_reports_incoming(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Doomed")["chain_id"]
        b = insert(self, cid, "first line")["blade"]["blade_id"]
        tid = self.insert_open_item("anvil")
        self.verb("reblade_put", src=cid, dst=tid, kind="see")      # outgoing
        self.verb("reblade_put", src=tid, dst=cid, kind="source")   # incoming
        res = self.verb("chain_delete", chain_id=cid)
        self.assertIn("write_id", res)
        self.assertEqual(self.chain_ids("Doomed"), [])
        blades = self.conn.execute(
            "SELECT COUNT(*) c FROM vBlades WHERE chain_id=?", (cid,)).fetchone()["c"]
        self.assertEqual(blades, 0)
        # outgoing cascade-deleted; incoming preserved and reported
        self.assertEqual(self.pkeys(), {(tid, cid, "source")})
        self.assertEqual(len(res["incoming"]), 1)
        self.assertEqual(res["incoming"][0]["src"], tid)
        # the deleted entity is recorded by its own forensic event --
        # the SUBJECT ROW ONLY (ruling 2026-12-01 18:11, "cascades ride
        # on the verb"), carrying the delete token's stamp (flipped to
        # [PHASE 2][COMPLETE] at the user confirmation 2026-12-06): op +
        # uuid only (the name no longer rides the row; ZERO family rows --
        # the visit-2 precedent). The cascade blade's text row and the
        # cascade OUTGOING reblade (cid's `see` to tid) are
        # modified-but-unclaimed. Incoming (tid -> cid) is preserved.
        self.assertEqual(
            [(r[4], r[5], r[6], r[7], r[3]) for r in
             self.sidecar_history_rows() if r[1] == res["write_id"]],
            [(cid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]", "chain / delete")])
        self.assertEqual(
            [(r[2], r[3]) for r in self.history_ref_rows(res["write_id"])],
            [(1, cid)])

    def test_delete_by_name_case_insensitive(self):
        self.verb("chain_put", name="Doomed")
        self.verb("chain_delete", name="doomed")
        self.assertEqual(self.chain_ids(), [])

    def test_delete_not_found(self):
        self.expect_error("not_found", "chain_delete", chain_id=new_uuid7())
        self.expect_error("not_found", "chain_delete", name="Missing")


class Batch(QatenaTestCase):
    def test_ops_in_order_later_observes_earlier_incl_autolink(self):
        res = self.verb("batch", ops=[
            {"op": "chain_put", "args": {"name": "Anvil"}},
            {"op": "blade_insert", "args": {"chain": "Anvil",
                                            "text": "the anvil glows"}},
        ])
        self.assertIn("write_id", res)
        self.assertEqual(len(res["ops"]), 2)
        r1, r2 = res["ops"]
        # one write_id per request: the batch's id rides every per-op result
        self.assertEqual(r1["write_id"], res["write_id"])
        self.assertEqual(r2["write_id"], res["write_id"])
        cid = r1["chain_id"]
        self.assertEqual(r2["blade"]["chain_id"], cid)
        # op 2 auto-links against op 1's creation
        self.assertEqual(r2["minted"],
                         [{"src": r2["blade"]["blade_id"], "dst": cid, "kind": "name-ref"}])
        self.assertEqual(self.verb("get", id=cid)["name"], "Anvil")

    def test_failing_op_rolls_back_whole_batch(self):
        self.attach_sidecar()
        self.verb("chain_put", name="Taken")
        vid = self.verb("chain_put", name="Voyager")["chain_id"]
        chains = len(self.chain_ids())
        blades = self.conn.execute(
            "SELECT COUNT(*) c FROM blades").fetchone()["c"]
        logs, rows = self.log_count(), len(self.history_ref_rows())
        self.expect_error("duplicate_name", "batch", ops=[
            {"op": "chain_put", "args": {"name": "FreshBatch"}},
            {"op": "blade_insert", "args": {"chain": "FreshBatch",
                                            "text": "first line"}},
            # rename to a case variant of a taken name -> duplicate_name
            {"op": "chain_put", "args": {"chain_id": vid, "name": "taken"}},
        ])
        self.assertEqual(len(self.chain_ids()), chains)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) c FROM blades").fetchone()["c"], blades)
        # the failed batch's spanning tx rolled back both files: no
        # timeline rows, no stored write id
        self.assertEqual(self.log_count(), logs)
        self.assertEqual(len(self.history_ref_rows()), rows)
        self.assertEqual(self.chain_ids("FreshBatch"), [])  # op 1 rolled back
        self.assertEqual(self.chain_ids("Voyager"), [vid])

    def test_three_ops_all_results_single_write_id(self):
        self.attach_sidecar()
        tid = self.insert_open_item("anvil")
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        bid = insert(self, cid, "first line")["blade"]["blade_id"]
        self.verb("reblade_put", src=cid, dst=tid, kind="see")
        res = self.verb("batch", ops=[
            {"op": "blade_edit", "args": {"blade_id": bid, "text": "first line edited"}},
            {"op": "blade_move", "args": {"blade_id": bid, "index": 0}},
            {"op": "reblade_delete", "args": {"src": cid, "dst": tid, "kind": "see"}},
        ])
        self.assertEqual(len(res["ops"]), 3)
        # one write_id per request: every per-op result carries it, and
        # the batch's events share it with write_rank_ordinal 1..N in dispatch
        # order (each op carrying its own family op; the positionally-
        # identical same-chain move is a TRUE NO-OP -- 2026-12-01 ruling:
        # zero rows -- so the index runs 1..2)
        for o in res["ops"]:
            self.assertEqual(o["write_id"], res["write_id"])
        # the edit row is stamped (visit 5): the post-text rides
        # historical_blades (double anchor)
        self.assertEqual(
            self.sidecar_rev_rows(bid)[-1],
            ("blade / edit", bid, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP))
        edit_row = [r for r in self.sidecar_history_rows()
                    if r[1] == res["write_id"]
                    and r[3] == "blade / edit"][0]
        self.assertEqual(
            self.blade_family_rows(history_id=edit_row[0]),
            [(edit_row[0], cid, bid, "first line edited", 0)])
        self.assertEqual(
            self.blade_family_write_ids(history_id=edit_row[0]),
            [res["write_id"]])
        # the remove row is stamped (visit 6): the kind + dst + the
        # (NULL) note ride historical_reblades
        self.assertEqual(
            self.sidecar_rev_rows(cid)[-1],
            ("reblade / delete", cid, REBLADE_STAMP, REBLADE_STAMP,
             REBLADE_STAMP))
        remove_row = [r for r in self.sidecar_history_rows()
                      if r[1] == res["write_id"]
                      and r[3] == "reblade / delete"][0]
        self.assertEqual(
            self.reblade_family_rows(history_id=remove_row[0]),
            [(remove_row[0], "see", tid, None)])
        self.assertEqual(
            self.reblade_family_write_ids(history_id=remove_row[0]),
            [res["write_id"]])
        self.assertEqual(
            [(r[2], r[4], r[3]) for r in
             self.sidecar_history_rows() if r[1] == res["write_id"]],
            [(1, bid, "blade / edit"),
             (2, cid, "reblade / delete")])
        # the positionally-identical same-chain move is a true no-op:
        # NO history rows, NO historical_blade_order rows for this write
        self.assertEqual(
            self.order_snapshot_rows(write_id=res["write_id"]), [])
        self.assertEqual(self.verb("get", id=bid)["text"], "first line edited")
        self.assertEqual(self.pkeys(), set())

    def test_batch_real_and_noop_moves_only_real_mints(self):
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        a = insert(self, cid, "first line")["blade"]["blade_id"]
        b = insert(self, cid, "second line")["blade"]["blade_id"]
        # [a, b]: move b to 0 (a REAL same-chain move: the O1 row + the
        # post-verb snapshot), then move a to 1 (a positionally-
        # identical same-chain move: true no-op -- 2026-12-01 ruling:
        # zero rows)
        res = self.verb("batch", ops=[
            {"op": "blade_move", "args": {"blade_id": b, "index": 0}},
            {"op": "blade_move", "args": {"blade_id": a, "index": 1}},
        ])
        self.assertEqual(len(res["ops"]), 2)
        for o in res["ops"]:
            self.assertEqual(o["write_id"], res["write_id"])
        self.assertEqual(res["ops"][0]["blade"]["pos"], 0)
        self.assertEqual(res["ops"][1]["blade"]["pos"], 1)
        # only the real move's O1 row mints (write_rank_ordinal 1); the no-op
        # move mints nothing
        self.assertEqual(
            [(r[2], r[4], r[3]) for r in
             self.sidecar_history_rows() if r[1] == res["write_id"]],
            [(1, b, "blade / move")])
        # the snapshot: the touched chain's post-verb slot list,
        # anchored on the real move's row
        rows = self.history_ref_rows(res["write_id"])
        self.assertEqual([(r[2], r[3]) for r in rows], [(1, b)])
        anchor = rows[0][0]
        self.assertEqual(
            self.order_snapshot_rows(history_id=anchor),
            [(anchor, res["write_id"], cid, b, 0),
             (anchor, res["write_id"], cid, a, 1)])

    def test_unknown_op_not_found(self):
        self.expect_error("not_found", "batch",
                          ops=[{"op": "get", "args": {"id": "x"}}])

    def test_empty_ops_validation_failed(self):
        self.expect_error("validation_failed", "batch", ops=[])

    def test_op_error_wrapped_with_index_and_rolled_back(self):
        exc = self.expect_error("not_found", "batch", ops=[
            {"op": "chain_put", "args": {"name": "OK"}},
            {"op": "chain_delete", "args": {"name": "missing"}},
        ])
        self.assertIn("op 1", exc.message)
        self.assertEqual(self.chain_ids("OK"), [])  # nothing persisted


class SystemLogs(QatenaTestCase):
    """The write timeline (SPEC 3.17 three-id model): one write_id per
    request, one event row per content change, the 1:1 mirror in the
    main db's history_refs. The old per-write ref roles
    (created/modified/deleted/referenced) are gone -- the event rows
    (subject_uuid, field, old, new) ARE the record."""

    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def test_each_write_mints_exactly_one_stored_write(self):
        before = self.log_count()
        self.verb("chain_put", name="Alpha")
        self.assertEqual(self.log_count(), before + 1)
        self.verb("blade_insert", chain="Alpha", text="first line")
        self.assertEqual(self.log_count(), before + 2)
        self.verb("reblade_put", src=self.chain_ids("Alpha")[0],
                  dst=self.insert_open_item("anvil"), kind="see")
        self.assertEqual(self.log_count(), before + 3)

    def test_write_event_sets_in_strict_emission_order(self):
        # the timeline is the per-write event sets in emission order
        # (the request's first history_ordinal): the old per-write ref
        # role sets are restated as (subject_uuid, field, old, new)
        # event sets
        tid = self.insert_open_item("anvil")
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        self.verb("reblade_put", src=cid, dst=tid, kind="see")
        bid = insert(self, cid, "first line")["blade"]["blade_id"]
        self.verb("blade_edit", blade_id=bid, text="second line")
        per_write, first = {}, {}
        for r in self.sidecar_history_rows():
            per_write.setdefault(r[1], []).append((r[4], r[5], r[6], r[7]))
            first[r[1]] = min(first.get(r[1], r[0]), r[0])
        w1, w2, w3, w4 = sorted(per_write, key=first.get)
        # the chain_put row is stamped (visit 4): op + uuid only
        self.assertEqual(per_write[w1],
                         [(cid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]")])
        # the reblade row stamped (visit 6): the kind + dst ride
        # historical_reblades
        self.assertEqual(per_write[w2],
                         [(cid, REBLADE_STAMP, REBLADE_STAMP,
                           REBLADE_STAMP)])
        # the blade rows stamped (visit 5): the texts ride
        # historical_blades
        self.assertEqual(per_write[w3],
                         [(bid, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP)])
        self.assertEqual(per_write[w4],
                         [(bid, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP)])

    def test_write_ids_are_distinct_and_recorded(self):
        # write_id is a UUIDv7, not a dense integer: the total-order
        # claim is replaced by distinctness + one stored id per write
        ids = [self.verb("chain_put", name="Chain %d" % i)["write_id"]
               for i in range(3)]
        self.assertEqual(len(set(ids)), 3)
        for i in ids:
            self.assertRegex(i, UUID7_RE)
        self.assertEqual({r[1] for r in self.history_ref_rows()}, set(ids))

    def test_reads_mint_zero_logs(self):
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        bid = insert(self, cid, "hello world")["blade"]["blade_id"]
        n = self.log_count()
        self.verb("get", id=cid)
        self.verb("get", id=bid)
        self.verb("search", probes=["hello"])
        self.verb("list", space="chain")
        self.verb("list", space="log")
        self.verb("reblades_of", id=cid)
        self.verb("follow", **{"from": cid})
        self.verb("history", id=cid)
        self.assertEqual(self.log_count(), n)

    def test_every_event_op_is_a_write_verb_and_each_write_has_rows(self):
        tid = self.insert_open_item("anvil")
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        self.verb("blade_insert", chain=cid, text="first line")
        self.verb("reblade_put", src=cid, dst=tid, kind="see")
        for r in self.sidecar_history_rows():
            self.assertIn(r[3], ("chain / put", "blade / insert", "reblade / put"))
        # each of the three writes stored at least one event row
        self.assertEqual(self.log_count(), 3)

    def test_log_record_shape(self):
        # the write-timeline record: {write_id, ops, created, events}
        # (SPEC 3.17 "Timeline access"), ordered by the request's first
        # history_ordinal (emission order); a bare conn (no sidecar) has an
        # EMPTY space (the mirror must stay 1:1)
        cid = self.verb("chain_put", name="The Forge")["chain_id"]
        res = self.verb("list", space="log", filter={"uuid": cid})
        self.assertEqual(res["count"], 1)
        item = res["items"][0]
        self.assertRegex(item["write_id"], UUID7_RE)
        self.assertEqual(item["ops"], ["chain / put"])
        self.assertRegex(item["created"], ISO_RE)
        # the chain_put row is stamped (visit 4): the name no longer
        # rides the row (it rides historical_chains)
        self.assertEqual(item["events"], [
            {"uuid": cid, "field": "[PHASE 2][COMPLETE]", "op": "chain / put",
             "old": "[PHASE 2][COMPLETE]", "new": "[PHASE 2][COMPLETE]",
             "created": item["created"]}])
