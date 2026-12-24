"""Reads: get / search / list / reblades_of / follow / history (SPEC 3.12-3.17)."""
from qatena.db import now_ns, ns_to_iso
from qatena.uuid7 import new_uuid7

from helpers import QatenaTestCase, ISO_RE, UUID7_RE


def insert(case, chain, text, index=None):
    args = {"chain": chain, "text": text}
    if index is not None:
        args["index"] = index
    return case.verb("blade_insert", **args)


class Get(QatenaTestCase):
    def test_chain_composite_shape(self):
        cid = self.verb("chain_put", name="The Forge",
                        intentions=[{"name": "Work"}])["chain_id"]
        b1 = insert(self, cid, "alpha line")["blade"]["blade_id"]
        b2 = insert(self, cid, "beta line")["blade"]["blade_id"]
        g = self.verb("get", id=cid)
        self.assertEqual(g["id"], cid)
        self.assertEqual(g["space"], "chain")
        self.assertEqual(g["name"], "The Forge")
        self.assertRegex(g["created"], ISO_RE)
        self.assertRegex(g["updated"], ISO_RE)
        self.assertEqual(g["intentions"], ["Work"])
        self.assertEqual([(x["blade_id"], x["pos"], x["text"]) for x in g["blades"]],
                         [(b1, 0, "alpha line"), (b2, 1, "beta line")])

    def test_blade_record_includes_chain_name(self):
        cid = self.verb("chain_put", name="The Forge")["chain_id"]
        bid = insert(self, cid, "alpha line")["blade"]["blade_id"]
        g = self.verb("get", id=bid)
        self.assertEqual(g["id"], bid)
        self.assertEqual(g["space"], "blade")
        self.assertEqual(g["chain_id"], cid)
        self.assertEqual(g["chain_name"], "The Forge")
        self.assertEqual(g["text"], "alpha line")
        self.assertRegex(g["created"], ISO_RE)
        self.assertRegex(g["updated"], ISO_RE)

    def test_bare_records_for_other_spaces(self):
        aid = self.insert_open_item("anvil", "open", "a heavy anvil")
        g = self.verb("get", id=aid)
        self.assertEqual(g["space"], "open_item")
        self.assertEqual(g["name"], "anvil")
        self.assertEqual(g["text"], "a heavy anvil")
        self.assertRegex(g["created"], ISO_RE)
        oid = self.insert_open_item("Task One", "open")
        g = self.verb("get", id=oid)
        self.assertEqual(g["space"], "open_item")
        self.assertEqual(g["name"], "Task One")
        self.assertEqual(g["state"], "open")
        sid = self.insert_section("Work")
        g = self.verb("get", id=sid)
        self.assertEqual(g["space"], "intention")
        self.assertEqual(g["name"], "Work")
        self.assertEqual(g["no_autolink"], 0)
        rid = self.insert_ruling("First Ruling")
        g = self.verb("get", id=rid)
        self.assertEqual(g["space"], "ruling")
        self.assertEqual(g["name"], "First Ruling")
        self.assertEqual(g["state"], "active")

    def test_not_found_and_validation(self):
        self.expect_error("not_found", "get", id=new_uuid7())
        self.expect_error("not_found", "get", id="not-a-uuid")
        self.expect_error("validation_failed", "get")


class Search(QatenaTestCase):
    def test_multi_probe_or_across_spaces(self):
        cid = self.verb("chain_put", name="The Forge")["chain_id"]
        bid = insert(self, cid, "hammer strikes")["blade"]["blade_id"]
        self.insert_open_item("anvil", text="a heavy anvil")
        res = self.verb("search", probes=["forge", "hammer"],
                        spaces=["chain", "blade"])
        self.assertEqual(sorted((h["space"], h["id"]) for h in res["hits"]),
                         sorted([("chain", cid), ("blade", bid)]))
        by_space = {h["space"]: h for h in res["hits"]}
        self.assertEqual(by_space["chain"]["name"], "The Forge")
        self.assertIn("forge", by_space["chain"]["context"].casefold())
        self.assertEqual(by_space["blade"]["name"], "The Forge")  # blade = its chain's name
        self.assertIn("hammer", by_space["blade"]["context"].casefold())

    def test_default_spaces_no_log_probe_on_bare_conn(self):
        # the timeline probe is sidecar-backed: a bare unit-level conn
        # (no sidecar) yields no log hits (SPEC 3.17 "Timeline access")
        self.verb("chain_put", name="Zephyr")
        res = self.verb("search", probes=["zephyr"])
        spaces = {h["space"] for h in res["hits"]}
        self.assertIn("chain", spaces)
        self.assertNotIn("log", spaces)

    def test_log_probe_hits_the_sidecar_timeline(self):
        # with the sidecar, the timeline probes the event rows
        # (op/field/old/new): a hit's id is the request's write_id
        # (a UUIDv7 string), its name the event's op. The chain_put row
        # is stamped (visit 4) -- its values no longer carry the name --
        # so the OP TOKEN is the probe that lands the timeline hit
        self.attach_sidecar()
        self.verb("chain_put", name="Zephyr")
        res = self.verb("search", probes=["chain / put"])
        by_space = {h["space"]: h for h in res["hits"]}
        self.assertIn("log", by_space)
        log = by_space["log"]
        self.assertRegex(log["id"], UUID7_RE)
        self.assertEqual(log["name"], "chain / put")

    def test_log_probe_hits_qualified_op_token(self):
        # op-qualifier phase 1 (2026-12-24): a ruling put row records
        # its call shape as the QUALIFIED token -- the probe lands on
        # the qualified string (the hit's name is the rendered token)
        self.attach_sidecar()
        cid = self.verb("chain_put", name="Zephyr")["chain_id"]
        self.verb("ruling", action="put", name="Rule", parents=[cid])
        res = self.verb("search", probes=["ruling / put / full"])
        by_space = {h["space"]: h for h in res["hits"]}
        self.assertIn("log", by_space)
        self.assertEqual(by_space["log"]["name"], "ruling / put / full")

    def test_case_insensitive_substring(self):
        self.verb("chain_put", name="The Forge")
        self.assertEqual(len(self.verb(
            "search", probes=["THE FORGE"], spaces=["chain"])["hits"]), 1)
        self.assertEqual(len(self.verb(
            "search", probes=["orge"], spaces=["chain"])["hits"]), 1)  # substring

    def test_context_window_bounds(self):
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        insert(self, cid, "X" * 100 + "needle" + "Y" * 100)
        res = self.verb("search", probes=["needle"], spaces=["blade"], context=10)
        self.assertEqual(len(res["hits"]), 1)
        self.assertEqual(res["hits"][0]["context"], "X" * 10 + "needle" + "Y" * 10)
        res = self.verb("search", probes=["needle"], spaces=["blade"], context=0)
        self.assertEqual(res["hits"][0]["context"], "needle")

    def test_limit_caps_hits_and_order_is_pinned(self):
        ids = {self.verb("chain_put", name="Dup %d" % i)["chain_id"] for i in range(3)}
        res = self.verb("search", probes=["dup"], spaces=["chain"])
        self.assertEqual(len(res["hits"]), 3)
        res = self.verb("search", probes=["dup"], spaces=["chain"], limit=2)
        self.assertEqual(len(res["hits"]), 2)
        self.assertTrue({h["id"] for h in res["hits"]} <= ids)
        keys = [(h["space"], h["id"]) for h in res["hits"]]
        self.assertEqual(keys, sorted(keys))  # SPEC-pinned sort by (space, id)

    def test_ruling_name_body_and_term_definition(self):
        self.insert_ruling("The Verdict", "active", "body prose here")
        self.insert_open_item("quorum", text="the quorum rule")
        self.assertEqual(len(self.verb(
            "search", probes=["The Verdict"], spaces=["ruling"])["hits"]), 1)
        self.assertEqual(len(self.verb(
            "search", probes=["body prose"], spaces=["ruling"])["hits"]), 1)
        self.assertEqual(len(self.verb(
            "search", probes=["quorum rule"], spaces=["open_item"])["hits"]), 1)

    def test_no_hits_and_validation(self):
        self.verb("chain_put", name="Alpha")
        self.assertEqual(self.verb("search", probes=["zzz"])["hits"], [])
        self.expect_error("validation_failed", "search", probes=[])
        self.expect_error("validation_failed", "search", probes=["x"],
                          spaces=["bogus"])
        self.expect_error("validation_failed", "search")


class List(QatenaTestCase):
    def test_chain_space_shape_and_include_blades(self):
        c1 = self.verb("chain_put", name="Alpha",
                       intentions=[{"name": "S1"}])["chain_id"]
        c2 = self.verb("chain_put", name="Beta")["chain_id"]
        insert(self, c1, "first line")
        res = self.verb("list", space="chain")
        self.assertEqual(res["count"], 2)
        by_name = {i["name"]: i for i in res["items"]}
        self.assertEqual(set(by_name), {"Alpha", "Beta"})
        self.assertEqual(by_name["Alpha"]["intentions"], ["S1"])
        self.assertNotIn("blades", by_name["Alpha"])  # default false
        self.assertRegex(by_name["Alpha"]["created"], ISO_RE)
        res = self.verb("list", space="chain", include_blades=True)
        by_name = {i["name"]: i for i in res["items"]}
        self.assertEqual(len(by_name["Alpha"]["blades"]), 1)
        self.assertEqual(by_name["Beta"]["blades"], [])

    def test_section_filter_and_name_prefix(self):
        self.verb("chain_put", name="Alpha",
                  intentions=[{"name": "S1"}])
        self.verb("chain_put", name="Alphabetic")
        res = self.verb("list", space="chain", filter={"intention": "S1"})
        self.assertEqual([i["name"] for i in res["items"]], ["Alpha"])
        res = self.verb("list", space="chain", filter={"name_prefix": "ALP"})
        self.assertEqual({i["name"] for i in res["items"]},
                         {"Alpha", "Alphabetic"})  # case-insensitive

    def test_name_prefix_escapes_like_wildcards(self):
        self.verb("chain_put", name="a_b")
        self.verb("chain_put", name="axb")
        res = self.verb("list", space="chain", filter={"name_prefix": "a_b"})
        self.assertEqual([i["name"] for i in res["items"]], ["a_b"])

    def test_section_space_name_prefix_filter(self):
        self.verb("chain_put", name="A",
                  intentions=[{"name": "Steel", "no_autolink": 1}])
        self.verb("chain_put", name="B", intentions=[{"name": "S1"}])
        res = self.verb("list", space="intention", filter={"name_prefix": "st"})
        self.assertEqual([i["name"] for i in res["items"]], ["Steel"])
        res = self.verb("list", space="intention")
        self.assertEqual({i["name"] for i in res["items"]}, {"Steel", "S1"})
        self.assertEqual({i["no_autolink"] for i in res["items"]}, {0, 1})

    def test_open_item_and_ruling_state_filters(self):
        self.insert_open_item("Task One", "open")
        self.insert_open_item("Task Done", "resolved")
        self.insert_ruling("First", "final")
        self.insert_ruling("Second", "active")
        res = self.verb("list", space="open_item", filter={"state": "resolved"})
        self.assertEqual([i["name"] for i in res["items"]], ["Task Done"])
        res = self.verb("list", space="ruling", filter={"state": "final"})
        self.assertEqual([i["name"] for i in res["items"]], ["First"])

    def test_unknown_filter_key_warning(self):
        self.verb("chain_put", name="Alpha")
        res = self.verb("list", space="chain", filter={"bogus": "x"})
        self.assertIn("bogus", res["warning"])
        self.assertEqual(res["count"], 1)  # list still works
        res = self.verb("list", space="chain", filter={"state": "open"})
        self.assertIn("state", res["warning"])  # inapplicable to chains

    def test_unknown_space_validation_failed(self):
        self.expect_error("validation_failed", "list", space="blade")
        self.expect_error("validation_failed", "list")

    def test_limit_and_offset_cover_space(self):
        for i in range(3):
            self.verb("chain_put", name="Page %d" % i)
        res = self.verb("list", space="chain", limit=2)
        self.assertEqual(res["count"], 2)
        seen = set()
        for off in range(3):
            r = self.verb("list", space="chain", limit=1, offset=off)
            self.assertEqual(len(r["items"]), 1)
            seen.add(r["items"][0]["name"])
        self.assertEqual(seen, {"Page 0", "Page 1", "Page 2"})


class ListLogs(QatenaTestCase):
    """the write timeline as a list space (SPEC 3.17 "Timeline access"):
    one entry per request ({write_id, ops, created, events}), ordered
    by the request's first history_id (emission order). A bare conn
    (no sidecar) stores no timeline rows, so the space is empty there."""

    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def test_log_space_by_uuid_since_until(self):
        cid = self.verb("chain_put", name="Zephyr")["chain_id"]
        res = self.verb("list", space="log", filter={"uuid": cid})
        self.assertEqual(res["count"], 1)
        item = res["items"][0]
        self.assertRegex(item["write_id"], UUID7_RE)
        self.assertEqual(item["ops"], ["chain / put"])
        self.assertRegex(item["created"], ISO_RE)
        # the events are identity rows ({uuid, op, created})
        self.assertEqual(item["events"], [
            {"uuid": cid, "op": "chain / put",
             "created": item["created"]}])
        # since/until are ISO ranges over the request's created
        res = self.verb("list", space="log",
                        filter={"uuid": cid,
                                "until": ns_to_iso(now_ns() + 1_000_000_000)})
        self.assertEqual(res["count"], 1)  # in the future: included
        res = self.verb("list", space="log",
                        filter={"uuid": cid,
                                "until": ns_to_iso(now_ns() - 1_000_000_000)})
        self.assertEqual(res["count"], 0)  # in the past: excluded
        res = self.verb("list", space="log",
                        filter={"uuid": cid,
                                "since": ns_to_iso(now_ns() + 1_000_000_000)})
        self.assertEqual(res["count"], 0)  # after the write: excluded
        self.expect_error("validation_failed", "list", space="log",
                          filter={"since": "yesterday"})

    def test_bare_conn_log_space_is_empty(self):
        # no attach_sidecar on this class instance: the mirror is empty,
        # so the space is empty (the 1:1 mirror must stay 1:1)
        self.conn.execute("DETACH DATABASE hist")
        del self._sidecar
        cid = self.verb("chain_put", name="Zephyr")["chain_id"]
        self.assertEqual(self.verb("list", space="log")["items"], [])
        self.assertEqual(
            self.verb("list", space="log", filter={"uuid": cid})["count"], 0)


class RebladesOf(QatenaTestCase):
    def test_in_out_both_with_resolved_endpoint_names(self):
        cid = self.verb("chain_put", name="The Forge")["chain_id"]
        tid = self.insert_open_item("anvil")
        self.verb("reblade_put", src=cid, dst=tid, kind="source", note="prov")
        self.verb("reblade_put", src=tid, dst=cid, kind="see")
        out = self.verb("reblades_of", id=cid, direction="out")["edges"]
        self.assertEqual(len(out), 1)
        e = out[0]
        self.assertEqual((e["src"], e["dst"], e["kind"], e["note"]),
                         (cid, tid, "source", "prov"))
        self.assertEqual((e["src_space"], e["src_name"]), ("chain", "The Forge"))
        self.assertEqual((e["dst_space"], e["dst_name"]), ("open_item", "anvil"))
        self.assertRegex(e["created"], ISO_RE)
        inn = self.verb("reblades_of", id=cid, direction="in")["edges"]
        self.assertEqual(len(inn), 1)
        self.assertEqual((inn[0]["src"], inn[0]["kind"]), (tid, "see"))
        both = self.verb("reblades_of", id=cid)["edges"]  # default: both
        self.assertEqual(len(both), 2)

    def test_kind_filter(self):
        cid = self.verb("chain_put", name="The Forge")["chain_id"]
        tid = self.insert_open_item("anvil")
        self.verb("reblade_put", src=cid, dst=tid, kind="source")
        self.verb("reblade_put", src=cid, dst=tid, kind="see")
        edges = self.verb("reblades_of", id=cid, kind="see")["edges"]
        self.assertEqual(len(edges), 1)
        self.assertEqual(edges[0]["kind"], "see")

    def test_blade_endpoint_named_by_its_chain(self):
        cid = self.verb("chain_put", name="The Forge")["chain_id"]
        bid = insert(self, cid, "first line")["blade"]["blade_id"]
        tid = self.insert_open_item("anvil")
        self.verb("reblade_put", src=tid, dst=bid, kind="source")
        e = self.verb("reblades_of", id=bid, direction="in")["edges"][0]
        self.assertEqual((e["dst_space"], e["dst_name"]), ("blade", "The Forge"))

    def test_unknown_kind_validation_failed(self):
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        self.expect_error("validation_failed", "reblades_of", id=cid, kind="loves")

    def test_unresolved_id_returns_empty(self):
        self.assertEqual(self.verb("reblades_of", id=new_uuid7())["edges"], [])


class Follow(QatenaTestCase):
    def _graph(self):
        a = self.verb("chain_put", name="A1")["chain_id"]
        b = self.verb("chain_put", name="B2")["chain_id"]
        c = self.verb("chain_put", name="C3")["chain_id"]
        self.verb("reblade_put", src=a, dst=b, kind="see")
        self.verb("reblade_put", src=b, dst=c, kind="source")
        return a, b, c

    def test_out_respects_max_hops(self):
        a, b, c = self._graph()
        res = self.verb("follow", **{"from": a, "direction": "out", "max_hops": 1})
        self.assertEqual({n["uuid"] for n in res["nodes"]}, {a, b})
        depths = {n["uuid"]: n["depth"] for n in res["nodes"]}
        self.assertEqual(depths, {a: 0, b: 1})
        res = self.verb("follow", **{"from": a, "max_hops": 2})  # default direction: out
        self.assertEqual({n["uuid"] for n in res["nodes"]}, {a, b, c})
        res = self.verb("follow", **{"from": a, "max_hops": 5})  # no more neighbors
        self.assertEqual({n["uuid"] for n in res["nodes"]}, {a, b, c})

    def test_in_direction(self):
        a, b, c = self._graph()
        res = self.verb("follow", **{"from": c, "direction": "in", "max_hops": 2})
        self.assertEqual({n["uuid"] for n in res["nodes"]}, {a, b, c})
        res = self.verb("follow", **{"from": c, "direction": "in", "max_hops": 1})
        self.assertEqual({n["uuid"] for n in res["nodes"]}, {b, c})

    def test_both_directions_with_edge_kinds(self):
        a, b, c = self._graph()
        res = self.verb("follow", **{"from": b, "direction": "both", "max_hops": 1})
        self.assertEqual({n["uuid"] for n in res["nodes"]}, {a, b, c})
        kinds = {n["uuid"]: n["edge_kind"] for n in res["nodes"]}
        self.assertEqual(kinds, {b: None, a: "see", c: "source"})

    def test_cycle_pruned(self):
        a = self.verb("chain_put", name="Loop A")["chain_id"]
        b = self.verb("chain_put", name="Loop B")["chain_id"]
        self.verb("reblade_put", src=a, dst=b, kind="see")
        self.verb("reblade_put", src=b, dst=a, kind="see")
        res = self.verb("follow", **{"from": a, "direction": "out", "max_hops": 5})
        self.assertEqual([n["uuid"] for n in res["nodes"]], [a, b])  # a not revisited

    def test_kinds_filter(self):
        a = self.verb("chain_put", name="A1")["chain_id"]
        b = self.verb("chain_put", name="B2")["chain_id"]
        c = self.verb("chain_put", name="C3")["chain_id"]
        self.verb("reblade_put", src=a, dst=b, kind="source")
        self.verb("reblade_put", src=a, dst=c, kind="see")
        res = self.verb("follow", **{"from": a, "kinds": ["see"], "max_hops": 2})
        self.assertEqual({n["uuid"] for n in res["nodes"]}, {a, c})

    def test_max_hops_and_direction_validation(self):
        a = self.verb("chain_put", name="A1")["chain_id"]
        self.expect_error("validation_failed", "follow", **{"from": a, "max_hops": 6})
        self.expect_error("validation_failed", "follow", **{"from": a, "max_hops": 0})
        self.expect_error("validation_failed", "follow", **{"from": a, "direction": "sideways"})

    def test_unresolvable_start_not_found(self):
        self.expect_error("not_found", "follow", **{"from": new_uuid7()})

    def test_expand_chains(self):
        a = self.verb("chain_put", name="A1")["chain_id"]
        b1 = insert(self, a, "first line")["blade"]["blade_id"]
        b2 = insert(self, a, "second line")["blade"]["blade_id"]
        d = self.verb("chain_put", name="D4")["chain_id"]
        self.verb("reblade_put", src=d, dst=a, kind="part-of")
        res = self.verb("follow", **{"from": d, "expand_chains": True, "max_hops": 1})
        node_a = [n for n in res["nodes"] if n["uuid"] == a][0]
        self.assertEqual(node_a["blades"], [b1, b2])
        node_d = [n for n in res["nodes"] if n["uuid"] == d][0]
        self.assertEqual(node_d["blades"], [])
        res = self.verb("follow", **{"from": d, "max_hops": 1})
        node_a = [n for n in res["nodes"] if n["uuid"] == a][0]
        self.assertNotIn("blades", node_a)


class History(QatenaTestCase):
    """history (SPEC 3.17): {genesis, history, trace} -- genesis the
    sidecar's birth-frame index (ordered array), history the
    limit-governed page of self-describing event rows (newest first),
    trace the requests touching the uuid deepened with their rows."""

    def setUp(self):
        super().setUp()
        self.attach_sidecar()

    def test_full_rows_newest_first(self):
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        self.verb("chain_put", chain_id=cid, name="Beta")  # rename
        res = self.verb("history", id=cid)
        self.assertEqual(sorted(res), ["genesis", "history", "trace"])
        self.assertEqual(res["genesis"], [])  # no birth frame on a test sidecar
        # the page is newest first, self-describing identity rows --
        # the ordering pin is the emission history_id (newest first)
        # + the op
        self.assertEqual(
            [(r["history_id"], r["op"]) for r in res["history"]],
            [(2, "chain / put"), (1, "chain / put")])
        self.assertGreater(res["history"][0]["history_id"],
                           res["history"][1]["history_id"])
        self.assertEqual(len(res["trace"]), 2)
        e0, e1 = res["trace"]  # newest request first
        self.assertEqual(e0["ops"], ["chain / put"])
        self.assertRegex(e0["created"], ISO_RE)
        # the trace rows are identity rows: {uuid, op, created}
        for e in (e0, e1):
            self.assertEqual(sorted(e["rows"][0]),
                             ["created", "op", "uuid"])
            self.assertEqual(e["rows"][0]["uuid"], cid)
            self.assertEqual(e["rows"][0]["op"], "chain / put")

    def test_limit_governs_the_page_and_unknown_uuid_empty(self):
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        self.verb("chain_put", chain_id=cid, name="Beta")
        self.verb("chain_put", chain_id=cid, name="Gamma")
        res = self.verb("history", id=cid, limit=2)
        # the page is limit-governed, newest first -- the rows are
        # stamped (visit 4) and read identically, so pin the emission
        # history_id instead (newest first)
        self.assertEqual([r["history_id"] for r in res["history"]], [3, 2])
        # the default page (20) carries all three -- stamped rows read
        # identically, so pin the emission history_ids (newest first)
        self.assertEqual(
            [r["history_id"] for r in self.verb("history", id=cid)["history"]],
            [3, 2, 1])
        empty = self.verb("history", id=new_uuid7())
        self.assertEqual(empty, {"genesis": [], "history": [], "trace": []})

    def test_bare_conn_degradation_is_entirely_empty(self):
        # bare conn (no sidecar): no timeline rows stored at all --
        # genesis the empty array, history empty, trace empty
        self.conn.execute("DETACH DATABASE hist")
        del self._sidecar
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        self.verb("chain_put", chain_id=cid, name="Beta")
        res = self.verb("history", id=cid)
        self.assertEqual(res, {"genesis": [], "history": [], "trace": []})
