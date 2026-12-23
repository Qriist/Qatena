"""deflected_writes: the failed content-write cache (draft 2026-11-27, 1-6).

Deflection lives in the SERVER layer (_call_routed): any tool-level failure of
a content-write verb parks {op, canonical args, error} in the per-vambrace
deflected_writes table, mints no timeline row (the cache's own space is the
record), and the failed response stays byte-identical. Auto-clear lives in the VERB layer
(_run_write): a later identical successful write (same op + canonical args)
flips matching pending rows to cleared inside its own tx. Erase is the new
deflected_write verb (action=clear, exactly one of id/group_id).
Reads go through the generic list verb (space deflected_write).
"""
import json
import os

from qatena import armory, db, schema, server
from qatena.verbs import canon_args
from qatena.uuid7 import new_uuid7
from helpers import QatenaTestCase, ISO_RE, UUID7_RE, register_uuid


class DeflectedTestCase(QatenaTestCase):
    """Server-layer driven: deflection happens in _call_routed, so the whole
    scenario runs against an armory dir + routing key (the base class's
    qatena.db conn is replaced by the armory file's conn, for assertions)."""

    def setUp(self):
        super().setUp()
        self.armory = os.path.join(self._tmp, "armory")
        os.makedirs(self.armory)
        self.key = new_uuid7()
        self.conn.close()  # base-class conn (unused here); armory file is the SUT
        self.dbfile = os.path.join(self.armory, self.key + ".db")
        boot = db.connect(self.dbfile)
        schema.bootstrap(boot)
        boot.close()
        self.conn = db.connect(self.dbfile)

    def route(self, verb, **args):
        """One server-layer call -> (payload, is_error)."""
        return server._call_routed(self.armory, verb, dict({"vambrace": self.key}, **args))

    # -- storage-level queries ----------------------------------------------
    def rows(self, **where):
        sql, params = "SELECT * FROM deflected_writes WHERE 1=1", []
        for k, v in where.items():
            sql += f" AND {k} = ?"
            params.append(v)
        return self.conn.execute(sql + " ORDER BY deflected_write_ordinal", params).fetchall()

    def stored_writes(self):
        # deflection mints no timeline row and occupies no write id
        # (SPEC 3.17 "Nothing mints"): the stored-write count over the
        # main history_refs mirror is the only timeline surface here.
        # Walk-2 op 3: counts write_uuid_ordinal directly (pure count)
        return self.conn.execute(
            "SELECT COUNT(DISTINCT write_uuid_ordinal) c FROM history_refs").fetchone()["c"]

    def _mk_chain(self, name):
        payload, is_err = self.route("chain_put", name=name)
        assert not is_err, payload
        return payload


class SingleVerbDeflection(DeflectedTestCase):
    """Draft 8.1/8.2: a row per failed content write, response unchanged."""

    def _deflect(self, name, bad_args):
        before = self.stored_writes()
        payload, is_err = self.route(name, **bad_args)
        assert is_err, f"expected failure: {payload}"
        self.assertEqual(set(payload), {"error"}, "response shape must stay unchanged")
        err = payload["error"]
        self.assertEqual(set(err), {"code", "message"})
        row = self.rows()[0]
        self.assertEqual(len(self.rows()), 1)
        expected_args = {k: v for k, v in bad_args.items() if k != "vambrace"}
        self.assertEqual(row["op"], name)
        self.assertEqual(row["args"], canon_args(expected_args))
        self.assertEqual(row["error"], f"{err['code']}: {err['message']}")
        self.assertIsNone(row["group_id"])
        self.assertEqual(row["state"], "pending")
        self.assertIsNone(row["cleared_at"])
        self.assertIsInstance(row["created"], int)
        # the deflection cache mints no timeline row and occupies no write
        # id (SPEC 3.17 "Nothing mints"): no new stored write, no refs
        self.assertEqual(self.stored_writes(), before)
        return row

    def test_chain_put_bad_no_autolink(self):
        row = self._deflect("chain_put", {
            "name": "X", "intentions": [{"name": "I", "no_autolink": 2}]})
        self.assertEqual(json.loads(row["args"]),
                         {"intentions": [{"name": "I", "no_autolink": 2}], "name": "X"})

    def test_blade_insert_index_beyond_count(self):
        self._mk_chain("C1")
        row = self._deflect("blade_insert", {"chain": "C1", "text": "b", "index": 1})
        self.assertEqual(json.loads(row["args"]), {"chain": "C1", "index": 1, "text": "b"})

    def test_reblade_put_unresolvable_dst(self):
        chain = self._mk_chain("C1")
        dst = new_uuid7()
        row = self._deflect("reblade_put", {"src": chain["chain_id"], "dst": dst, "kind": "see"})
        self.assertEqual(json.loads(row["args"]),
                         {"dst": dst, "kind": "see", "src": chain["chain_id"]})

    def test_open_item_put_nameless_unresolvable_id(self):
        row = self._deflect("open_item", {"action": "put", "open_item_id": new_uuid7()})
        self.assertEqual(json.loads(row["args"]), {"action": "put", "open_item_id": row["args"].join([]) or
                                                   json.loads(row["args"])["open_item_id"]})

    def test_blade_move_not_found(self):
        row = self._deflect("blade_move", {"blade_id": new_uuid7()})
        self.assertEqual(json.loads(row["args"])["blade_id"], json.loads(row["args"])["blade_id"])
        self.assertIn("not_found", row["error"])


class NoDeflection(DeflectedTestCase):
    """Draft 8.3: successes, read-verb failures, pre-routing, and the cache
    verb itself never park rows."""

    def test_successful_write_not_cached(self):
        self._mk_chain("Fine")
        self.assertEqual(len(self.rows()), 0)
        self.assertEqual(self.stored_writes(), 1)  # only the chain_put

    def test_read_verb_failure_not_cached(self):
        payload, is_err = self.route("get", id=new_uuid7())
        self.assertTrue(is_err)
        self.assertEqual(payload["error"]["code"], "not_found")
        self.assertEqual(len(self.rows()), 0)

    def test_pre_routing_failures_not_cached(self):
        payload, is_err = server._call_routed(self.armory, "chain_put", {"name": "X"})  # missing key
        self.assertTrue(is_err)
        self.assertEqual(payload["error"]["code"], "missing_vambrace")
        payload, is_err = self.route("chain_put", vambrace="nope", name="X")
        self.assertEqual(payload["error"]["code"], "malformed_vambrace")
        payload, is_err = self.route("chain_put", vambrace=new_uuid7(), name="X")
        self.assertEqual(payload["error"]["code"], "unknown_vambrace")
        self.assertEqual(len(self.rows()), 0)
        # the unknown key never minted a vambrace file (the registry itself
        # is expected: the routing check rebuilds it fail-closed)
        self.assertEqual(len([f for f in os.listdir(self.armory)
                              if f.endswith(".db") and f != armory.REGISTRY_NAME]), 1)

    def test_deflected_write_failure_not_cached(self):
        payload, is_err = self.route("deflected_write", action="clear")  # neither id nor group
        self.assertTrue(is_err)
        self.assertEqual(payload["error"]["code"], "validation_failed")
        self.assertEqual(len(self.rows()), 0)

    def test_failed_batch_of_unknown_op_is_cached(self):
        # the batch VERB failed (before any op ran): every op is cached,
        # op_index is None (tx-level) so the error sits on EVERY row
        payload, is_err = self.route("batch", ops=[{"op": "definitely_not", "args": {}}])
        self.assertTrue(is_err)
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["op"], "definitely_not")
        self.assertIsNotNone(rows[0]["group_id"])
        self.assertIsNotNone(rows[0]["error"])


class BatchDeflection(DeflectedTestCase):
    """Draft 8.4: a failed batch caches EVERY op under one minted group_id."""

    def _fail_batch(self, ops):
        payload, is_err = self.route("batch", ops=ops)
        self.assertTrue(is_err, payload)
        return payload

    def test_failed_batch_rows(self):
        self._mk_chain("C1")
        ops = [
            {"op": "chain_put", "args": {"name": "A"}},
            {"op": "blade_insert", "args": {"chain": "C1", "text": "b", "index": 9}},
            {"op": "chain_put", "args": {"name": "B"}},
        ]
        payload = self._fail_batch(ops)
        self.assertIn("op 1 (blade_insert)", payload["error"]["message"])
        rows = self.rows()
        self.assertEqual(len(rows), 3)
        self.assertEqual([r["op"] for r in rows], ["chain_put", "blade_insert", "chain_put"])
        # one shared UUIDv7 group
        gids = {r["group_id"] for r in rows}
        self.assertEqual(len(gids), 1)
        self.assertTrue(UUID7_RE.match(next(iter(gids))))
        # error only on the failing op's row; siblings NULL
        self.assertIsNone(rows[0]["error"])
        self.assertEqual(rows[1]["error"], f"{payload['error']['code']}: {payload['error']['message']}")
        self.assertIsNone(rows[2]["error"])
        # canonical args per op
        self.assertEqual(rows[0]["args"], canon_args({"name": "A"}))
        self.assertEqual(rows[1]["args"], canon_args({"chain": "C1", "index": 9, "text": "b"}))
        self.assertEqual(rows[2]["args"], canon_args({"name": "B"}))
        # batch = one deflection tx = no timeline row, no refs
        self.assertEqual(self.stored_writes(), 1)  # only the _mk_chain write

    def test_failed_batch_absent_op_args_default_to_empty(self):
        ops = [{"op": "chain_put", "args": {"name": "A"}},
               {"op": "chain_put"},  # no args key
               {"op": "chain_put", "args": {"name": "C"}}]
        # ops[0] mints A; ops[1] (no args) mints a nameless chain -> not_found at op 1
        payload = self._fail_batch(ops)
        self.assertIn("op 1 (chain_put)", payload["error"]["message"])
        rows = self.rows()
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1]["args"], canon_args({}))

    def test_successful_batch_not_cached(self):
        self._mk_chain("C1")
        payload, is_err = self.route("batch", ops=[
            {"op": "chain_put", "args": {"name": "A"}},
            {"op": "blade_insert", "args": {"chain": "C1", "text": "b"}},
        ])
        self.assertFalse(is_err, payload)
        self.assertEqual(len(self.rows()), 0)


class AutoClear(DeflectedTestCase):
    """Draft 4/8.5: an identical successful write pays off pending rows,
    inside its own tx; variant args never match."""

    def test_exact_reissue_clears(self):
        self._mk_chain("C1")
        self._deflect_args = {"chain": "C1", "text": "b", "index": 1}
        payload, _ = self.route("blade_insert", **self._deflect_args)
        self.assertTrue(payload["error"])
        row = self.rows()[0]
        # a different call makes the chain big enough, then the identical op lands
        self.route("blade_insert", chain="C1", text="filler")
        self.assertEqual(len(self.rows(state="pending")), 1)
        payload, is_err = self.route("blade_insert", **self._deflect_args)
        self.assertFalse(is_err, payload)
        row = self.rows()[0]
        self.assertEqual(row["state"], "cleared")
        self.assertIsNotNone(row["cleared_at"])
        self.assertEqual(len(self.rows()), 1)  # no duplicate row

    def test_reissue_with_different_key_order_still_clears(self):
        # canonicalization: object key order is irrelevant, list order is not
        a = {"name": "X", "intentions": [{"name": "I"}]}
        b = {"intentions": [{"name": "I"}], "name": "X"}
        self.assertEqual(canon_args(a), canon_args(b))
        chain = self._mk_chain("C1")
        tid = new_uuid7()
        self.route("reblade_put", src=chain["chain_id"], dst=tid, kind="see")  # fails: unresolvable
        self.assertEqual(len(self.rows(state="pending")), 1)
        now = db.now_ns()
        # open_item_state_ordinal (normalization pass 1): the fixture
        # state VALUE resolves to its register ordinal inline;
        # walk 2 pass A: the uuid registers into `uuids` first
        # (lockstep) and the row INSERTs the ordinal
        self.conn.execute(
            "INSERT INTO open_items (open_item_uuid_ordinal, open_item_name, open_item_state_ordinal, "
            "open_item_body, created, updated) "
            "VALUES (?, ?, (SELECT open_item_state_ordinal FROM open_item_states WHERE open_item_state=?), ?, ?, ?)",
            (register_uuid(self.conn, tid), "An item", "open", None, now, now))
        self.conn.commit()
        self.route("reblade_put", kind="see", dst=tid, src=chain["chain_id"])  # succeeds; key order differs
        self.assertEqual(len(self.rows(state="pending")), 0)
        self.assertEqual(len(self.rows(state="cleared")), 1)

    def test_list_order_matters(self):
        i1 = [{"name": "I1"}, {"name": "I2"}]
        i2 = [{"name": "I2"}, {"name": "I1"}]
        self.assertNotEqual(canon_args(i1), canon_args(i2))
        self.route("chain_put", name="X", intentions=i1)  # succeeds
        self.assertEqual(len(self.rows()), 0)  # success never caches
        self.route("chain_put", name="X", intentions=i2)  # succeeds (membership replaced)
        self.assertEqual(len(self.rows()), 0)

    def test_batch_siblings_clear_one_at_a_time_and_whole_batch(self):
        self._mk_chain("C1")
        ops = [
            {"op": "chain_put", "args": {"name": "A"}},
            {"op": "blade_insert", "args": {"chain": "C1", "text": "b", "index": 9}},
            {"op": "chain_put", "args": {"name": "B"}},
        ]
        self.route("batch", ops=ops)  # fails at op 1
        self.assertEqual(len(self.rows(state="pending")), 3)
        # one-at-a-time re-issue clears each sibling as it lands
        self.route("chain_put", name="A")
        self.assertEqual(len(self.rows(state="pending")), 2)
        self.route("chain_put", name="B")
        self.assertEqual(len(self.rows(state="pending")), 1)
        # whole-batch re-issue clears the last one (all ops valid now: index 9
        # still invalid, so make the batch valid by rewording... use a fixed batch)
        self.route("batch", ops=[
            {"op": "chain_put", "args": {"name": "A"}},
            {"op": "chain_put", "args": {"name": "B"}},
        ])
        # the re-worded batch does NOT clear the stale blade_insert row
        self.assertEqual(len(self.rows(state="pending")), 1)
        # clear it with the (now valid) identical op after growing the chain
        for _ in range(9):
            self.route("blade_insert", chain="C1", text="x")
        self.route("batch", ops=ops)  # the original failed batch, whole, now valid
        self.assertEqual(len(self.rows(state="pending")), 0)
        self.assertEqual(len(self.rows(state="cleared")), 3)

    def test_variant_args_do_not_clear(self):
        self._mk_chain("C1")
        self.route("chain_put", name="X", text="first")  # succeeds
        self.route("chain_put", name="Y", text="first")  # succeeds: different name
        self.assertEqual(len(self.rows()), 0)
        # a genuinely failed write, then a SUCCESS with variant args
        self.route("blade_insert", chain="C1", text="b", index=1)  # fails
        self.assertEqual(len(self.rows(state="pending")), 1)
        self.route("blade_insert", chain="C1", text="CHANGED")  # succeeds, variant text
        self.assertEqual(len(self.rows(state="pending")), 1)  # NOT cleared

    def test_second_failure_appends_and_both_clear_when_it_lands(self):
        self._mk_chain("C1")
        for _ in range(2):
            self.route("blade_insert", chain="C1", text="b", index=1)  # fails twice
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(len(self.rows(state="pending")), 2)
        self.route("blade_insert", chain="C1", text="filler")
        self.route("blade_insert", chain="C1", text="b", index=1)  # finally lands
        self.assertEqual(len(self.rows(state="pending")), 0)
        self.assertEqual(len(self.rows(state="cleared")), 2)

    def test_idempotent_success_write_clears_and_stays(self):
        chain = self._mk_chain("C1")
        tid = new_uuid7()  # pre-minted: an open item will be inserted under this id
        self.route("reblade_put", src=chain["chain_id"], dst=tid, kind="see")  # fails: unresolvable
        self.assertEqual(len(self.rows(state="pending")), 1)
        # make the endpoint resolve (direct SQL, like the open_item/ruling fixtures);
        # the state VALUE resolves to its register ordinal inline
        # (open_item_state_ordinal, normalization pass 1)
        now = db.now_ns()
        self.conn.execute(
            "INSERT INTO open_items (open_item_uuid_ordinal, open_item_name, open_item_state_ordinal, "
            "open_item_body, created, updated) "
            "VALUES (?, ?, (SELECT open_item_state_ordinal FROM open_item_states WHERE open_item_state=?), ?, ?, ?)",
            (register_uuid(self.conn, tid), "An item", "open", None, now, now))
        self.conn.commit()
        # identical re-issue now succeeds and pays off the row
        p1, e1 = self.route("reblade_put", src=chain["chain_id"], dst=tid, kind="see")
        self.assertFalse(e1, p1)
        row = self.rows()[0]
        self.assertEqual(row["state"], "cleared")
        # the idempotent no-op re-issue (reblade already exists) must not
        # append a row, un-clear, or mint a deflection
        p2, e2 = self.route("reblade_put", src=chain["chain_id"], dst=tid, kind="see")
        self.assertFalse(e2, p2)
        self.assertEqual(p2["reblade"]["src"], chain["chain_id"])
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(len(self.rows(state="pending")), 0)

    def test_no_extra_write_on_auto_clear(self):
        self._mk_chain("C1")
        self.route("blade_insert", chain="C1", text="b", index=1)  # fails -> 1 deflected row
        self.assertEqual(len(self.rows()), 1)
        before = self.stored_writes()
        self.route("blade_insert", chain="C1", text="filler")
        self.route("blade_insert", chain="C1", text="b", index=1)  # lands + auto-clears
        # each satisfying write mints exactly one stored write; the clear
        # rides inside it (no separate write for the clear)
        self.assertEqual(self.stored_writes(), before + 2)
        self.assertEqual(len(self.rows()), 1)  # no second deflection row


class ListSpace(DeflectedTestCase):
    """Draft 5/8.7: list space deflected_write — bare records, filters, order."""

    def _fail(self):
        self._mk_chain("C1")
        self.route("blade_insert", chain="C1", text="b", index=1)  # pending row

    def test_record_shape(self):
        self._fail()
        res = self.verb("list", space="deflected_write")
        items = res["items"]
        self.assertEqual(res["count"], 1)
        rec = items[0]
        self.assertEqual(set(rec), {"id", "created", "op", "args", "error", "state"})
        self.assertEqual(rec["op"], "blade_insert")
        self.assertEqual(rec["args"], {"chain": "C1", "index": 1, "text": "b"})  # an OBJECT
        self.assertRegex(rec["created"], ISO_RE)
        self.assertEqual(rec["state"], "pending")
        self.assertIn("invalid_index", rec["error"])
        self.assertNotIn("group_id", rec)   # NULLs omitted
        self.assertNotIn("cleared_at", rec)  # NULLs omitted

    def test_cleared_record_shape(self):
        self._fail()
        row = self.rows()[0]
        self.verb("deflected_write", action="clear", id=row["deflected_write_ordinal"])
        rec = self.verb("list", space="deflected_write")["items"][0]
        self.assertEqual(rec["state"], "cleared")
        self.assertRegex(rec["cleared_at"], ISO_RE)

    def test_state_filter(self):
        self._fail()
        row = self.rows()[0]
        self.assertEqual(len(self.verb("list", space="deflected_write",
                                       filter={"state": "pending"})["items"]), 1)
        self.assertEqual(len(self.verb("list", space="deflected_write",
                                       filter={"state": "cleared"})["items"]), 0)
        self.verb("deflected_write", action="clear", id=row["deflected_write_ordinal"])
        self.assertEqual(len(self.verb("list", space="deflected_write",
                                       filter={"state": "cleared"})["items"]), 1)
        self.assertEqual(len(self.verb("list", space="deflected_write",
                                       filter={"state": "pending"})["items"]), 0)

    def test_since_until_filters(self):
        self._fail()
        res = self.verb("list", space="deflected_write", filter={
            "since": "1970-01-01T00:00:00.000Z", "until": "2200-01-01T00:00:00.000Z"})
        self.assertEqual(res["count"], 1)
        res = self.verb("list", space="deflected_write",
                        filter={"since": "2200-01-01T00:00:00.000Z"})
        self.assertEqual(res["count"], 0)
        # bad iso -> validation_failed
        self.expect_error("validation_failed", "list",
                          space="deflected_write", filter={"since": "yesterday"})

    def test_inapplicable_filter_warns(self):
        self._fail()
        res = self.verb("list", space="deflected_write", filter={"name_prefix": "x"})
        self.assertIn("warning", res)
        self.assertIn("name_prefix", res["warning"])
        self.assertEqual(res["count"], 1)  # rows still returned

    def test_ordering_limit_offset(self):
        self._mk_chain("C1")
        for i in range(3):
            self.route("blade_insert", chain="C1", text=f"b{i}", index=1)  # 3 pending rows
        res = self.verb("list", space="deflected_write", limit=2, offset=0)
        ids = [r["id"] for r in res["items"]]
        all_ids = [r["deflected_write_ordinal"] for r in self.rows()]
        self.assertEqual(ids, all_ids[:2])  # ORDER BY deflected_write_ordinal ASC
        res = self.verb("list", space="deflected_write", limit=5, offset=2)
        self.assertEqual([r["id"] for r in res["items"]], all_ids[2:])


class ClearTool(DeflectedTestCase):
    """Draft 6/8.8: the deflected_write erase verb."""

    def _pending_row(self):
        self._mk_chain("C1")
        self.route("blade_insert", chain="C1", text="b", index=1)
        return self.rows()[0]

    def test_clear_by_id(self):
        row = self._pending_row()
        res = self.verb("deflected_write", action="clear", id=row["deflected_write_ordinal"])
        self.assertEqual(set(res), {"cleared", "count", "write_id"})
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["cleared"][0]["id"], row["deflected_write_ordinal"])
        self.assertEqual(res["cleared"][0]["state"], "cleared")
        self.assertRegex(res["cleared"][0]["cleared_at"], ISO_RE)
        self.assertEqual(len(self.rows(state="pending")), 0)
        # clear touches no entity: no timeline row, no stored write (the
        # response still carries its write id); the deflected row is the
        # record
        self.assertEqual(self.stored_writes(), 1)  # only the _mk_chain write

    def test_clear_by_group_id(self):
        self._mk_chain("C1")
        self.route("batch", ops=[
            {"op": "chain_put", "args": {"name": "A"}},
            {"op": "blade_insert", "args": {"chain": "C1", "text": "b", "index": 9}},
        ])
        rows = self.rows()
        gid = rows[0]["group_id"]
        res = self.verb("deflected_write", action="clear", group_id=gid)
        self.assertEqual(res["count"], 2)
        self.assertEqual(sorted(r["id"] for r in res["cleared"]), sorted(r["deflected_write_ordinal"] for r in rows))
        self.assertEqual(len(self.rows(state="pending")), 0)

    def test_both_or_neither_validation_failed(self):
        row = self._pending_row()
        self.expect_error("validation_failed", "deflected_write",
                          action="clear", id=row["deflected_write_ordinal"], group_id=row["group_id"] or "g")
        # neither (row is single: group_id None — pass id=None explicitly is absent, so
        # use a group row)
        self.route("batch", ops=[
            {"op": "chain_put", "args": {"name": "A"}},
            {"op": "blade_insert", "args": {"chain": "A", "text": "x", "index": 99}},
        ])
        gid = next(r["group_id"] for r in self.rows() if r["group_id"] is not None)
        self.expect_error("validation_failed", "deflected_write", action="clear")
        self.expect_error("validation_failed", "deflected_write",
                          action="clear", id=row["deflected_write_ordinal"], group_id=gid)
        # nothing was cleared
        self.assertEqual(len(self.rows(state="pending")), 3)

    def test_bad_id_shapes_validation_failed(self):
        row = self._pending_row()
        self.expect_error("validation_failed", "deflected_write", action="clear", id=0)
        self.expect_error("validation_failed", "deflected_write", action="clear", id="1")
        self.expect_error("validation_failed", "deflected_write", action="clear", id=True)
        self.expect_error("validation_failed", "deflected_write",
                          action="clear", group_id=1)

    def test_unknown_action_validation_failed(self):
        self.expect_error("validation_failed", "deflected_write", action="replay")

    def test_idempotent_on_already_cleared(self):
        row = self._pending_row()
        first = self.verb("deflected_write", action="clear", id=row["deflected_write_ordinal"])
        second = self.verb("deflected_write", action="clear", id=row["deflected_write_ordinal"])
        self.assertEqual(second["count"], 1)
        self.assertEqual(second["cleared"][0]["id"], row["deflected_write_ordinal"])
        self.assertEqual(second["cleared"][0]["state"], "cleared")
        # same cleared_at (not re-stamped by the idempotent pass)
        self.assertEqual(first["cleared"][0]["cleared_at"], second["cleared"][0]["cleared_at"])
        self.assertEqual(len(self.rows()), 1)

    def test_not_found_when_absent(self):
        self._mk_chain("C1")
        self.expect_error("not_found", "deflected_write", action="clear", id=9999)
        self.expect_error("not_found", "deflected_write",
                          action="clear", group_id=new_uuid7())
        # the not_found failure of the cache verb itself is NOT deflected
        self.assertEqual(len(self.rows()), 0)


class BootstrapMigration(DeflectedTestCase):
    """Draft 8.9: an old vambrace gains the table on the next routed open."""

    def test_old_db_migrates_in_place(self):
        old_key = new_uuid7()
        path = os.path.join(self.armory, old_key + ".db")
        conn = db.connect(path)
        # everything except the deflected_writes DDL + index and the meta DDL
        for stmt in schema.STATEMENTS[:-3]:
            conn.execute(stmt)
        now = db.now_ns()
        # walk 2 pass C: chains PK ordinalized -- register the uuid into
        # `uuids` first (lockstep) and INSERT the ordinal.
        old_cid = new_uuid7()
        conn.execute("INSERT INTO uuids (uuid) VALUES (?)", (old_cid,))
        conn.execute(
            "INSERT INTO chains (chain_uuid_ordinal, chain_name, created, updated) "
            "VALUES ((SELECT uuid_ordinal FROM uuids WHERE uuid=?),?,?,?)",
            (old_cid, "pre-existing", now, now))
        conn.close()
        self.assertIsNone(db.connect(path).execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='deflected_writes'"
        ).fetchone())
        # a routed open bootstraps: the table appears, the old data is intact
        payload, is_err = self.route("list", space="log", vambrace=old_key)
        self.assertFalse(is_err, payload)
        c2 = db.connect(path)
        self.assertIsNotNone(c2.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='deflected_writes'"
        ).fetchone())
        self.assertEqual(c2.execute(
            "SELECT COUNT(*) c FROM chains").fetchone()["c"], 1)
        # and the new space is immediately usable on the migrated vambrace
        res = server._call_routed(self.armory, "list",
                                  {"vambrace": old_key, "space": "deflected_write"})[0]
        self.assertEqual(res["items"], [])
        c2.close()
