"""The mythos snapshot codec (qatena.snapshot) + the furnish mythos branch
(draft scratch/vambrace_actions_draft.md, sections 5.5 + 6).

Codec tests are direct module-level: compute_mythos / render_mythos /
parse_mythos / write_mythos against a temp armory db built with
schema.bootstrap + prepared INSERTs (data in every space). The server
tests drive the real _call_vambrace dispatch in-process (the same pattern
as tests/test_one_shot_export.py): furnish root='mythos' end-to-end,
mythos + reblade_fidelity rejected, malformed root rejected, missing root
rejected as before, register_autoexport mythos rejected.
"""
import csv
import io
import json
import os
import shutil
import tempfile
import unittest

from qatena import db, schema, server, snapshot, verbs
from qatena.uuid7 import new_uuid7
from helpers import ISO_RE, UUID7_RE, register_uuid


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="qatena-snapshot-")
        self.armory = os.path.join(self._tmp, "armory")
        os.makedirs(self.armory)
        payload, is_error = server._call_vambrace(self.armory, {"action": "equip"})
        self.assertFalse(is_error, "equip failed: %r" % payload)
        self.key = payload["vambrace"]
        self.db_path = os.path.join(self.armory, self.key + ".db")
        self.conn = db.connect(self.db_path)
        schema.bootstrap(self.conn)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self._tmp, ignore_errors=True)

    # -- helpers -------------------------------------------------------------
    def call(self, arguments):
        return server._call_vambrace(self.armory, arguments)

    def _code(self, payload):
        return payload["error"]["code"] if "error" in payload else None

    def _counts(self):
        c = self.conn
        return (
            c.execute(
                "SELECT COUNT(DISTINCT write_uuid_ordinal) c FROM history_refs"
            ).fetchone()["c"],
            c.execute(
                "SELECT COUNT(*) c FROM history_refs").fetchone()["c"],
            c.execute(
                "SELECT COUNT(*) c FROM autoexport_registers").fetchone()["c"],
        )

    def _read_bytes(self, path):
        with open(path, "rb") as f:
            return f.read()

    def _read_text(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def plant(self):
        """Fixture: data in every space (prepared statements only), plus the
        saga meta row. Returns the minted UUIDs."""
        now = db.now_ns()
        f = {
            "chain": new_uuid7(),
            "intention": new_uuid7(),
            "blade1": new_uuid7(),
            "blade2": new_uuid7(),
            "open_item": new_uuid7(),
            "ruling": new_uuid7(),
        }
        conn = self.conn
        # walk 2 pass C (2026-12-19): chains PK ordinalized -- the
        # fixture registers the chain uuid into `uuids` first (lockstep,
        # the pass-A/B precedent); the map / blades / blade_order chain
        # sides carry the ordinal.
        cord = register_uuid(conn, f["chain"])
        conn.execute(
            "INSERT INTO chains (chain_uuid_ordinal, chain_name, created, updated) "
            "VALUES (?,?,?,?)", (cord, "Alpha", now, now))
        # walk 2 pass B (2026-12-19): intention_id ordinalizes -- the
        # fixture registers the uuid into `uuids` first (lockstep) and
        # INSERTs the ordinal; the map's intention side rides with it.
        iord = register_uuid(conn, f["intention"])
        conn.execute(
            "INSERT INTO intentions (intention_uuid_ordinal, intention_name, "
            "created, updated) VALUES (?,?,?,?)",
            (iord, "Sec", now, now))
        conn.execute(
            "INSERT INTO chain_intention_map (chain_uuid_ordinal, intention_uuid_ordinal) "
            "VALUES (?,?)", (cord, iord))
        # walk 2 pass D (2026-12-19): blades PK ordinalized -- the
        # fixture registers each blade uuid into `uuids` first (lockstep,
        # the pass-A/B/C precedent) and INSERTs the ordinal; blade_order's
        # blade side rides with it.
        b1ord = register_uuid(conn, f["blade1"])
        b2ord = register_uuid(conn, f["blade2"])
        conn.execute(
            "INSERT INTO blades (blade_uuid_ordinal, chain_uuid_ordinal, blade_body, created, "
            "updated) VALUES (?,?,?,?,?)", (b1ord, cord,
            "first blade", now, now))
        conn.execute(
            "INSERT INTO blades (blade_uuid_ordinal, chain_uuid_ordinal, blade_body, created, "
            "updated) VALUES (?,?,?,?,?)", (b2ord, cord,
            "second blade", now, now))
        conn.execute(
            "INSERT INTO blade_order (chain_uuid_ordinal, blade_uuid_ordinal, blade_pos) "
            "VALUES (?,?,?)", (cord, b1ord, 0))
        conn.execute(
            "INSERT INTO blade_order (chain_uuid_ordinal, blade_uuid_ordinal, blade_pos) "
            "VALUES (?,?,?)", (cord, b2ord, 1))
        # normalization step 2: the live row carries the register's
        # ORDINAL -- resolve the seeded value's ordinal here.
        kinds = {r["reblade_kind"]: r["reblade_kind_ordinal"]
                 for r in conn.execute(
                     "SELECT reblade_kind_ordinal, reblade_kind "
                     "FROM reblade_kinds")}
        # walk 2 pass F (2026-12-19): reblade endpoints ordinalized --
        # the fixture uses the ordinals already registered for the
        # chain / blades above (lockstep, the pass-A-E precedent)
        conn.execute(
            "INSERT INTO reblades (src_uuid_ordinal, dst_uuid_ordinal, reblade_kind_ordinal, "
            "note, created) VALUES (?,?,?,?,?)",
            (cord, b1ord, kinds["part-of"], "inner", now))
        conn.execute(
            "INSERT INTO reblades (src_uuid_ordinal, dst_uuid_ordinal, reblade_kind_ordinal, "
            "note, created) VALUES (?,?,?,?,?)",
            (b2ord, cord, kinds["source"], "outer", now))
        # open_item_state_ordinal (normalization pass 1): the state VALUE
        # resolves to its register ordinal inline; walk 2 pass A: the
        # uuid registers into `uuids` first (lockstep) and the row
        # INSERTs the ordinal
        conn.execute(
            "INSERT INTO open_items (open_item_uuid_ordinal, open_item_name, open_item_state_ordinal, "
            "open_item_body, created, updated, freeform_current, freeform_due) "
            "VALUES (?,?, (SELECT open_item_state_ordinal FROM open_item_states "
            "WHERE open_item_state=?), ?,?,?,?,?)",
            (register_uuid(conn, f["open_item"]), "A Task", "open", "task body", now, now,
             1, "2026-12-01"))
        # ruling_state_ordinal (normalization pass 2): the state VALUE
        # resolves to its register ordinal inline; walk 2 pass E: the
        # uuid registers into `uuids` first (lockstep) and the row
        # INSERTs the ordinal
        conn.execute(
            "INSERT INTO rulings (ruling_uuid_ordinal, ruling_name, ruling_state_ordinal, ruling_body, created, "
            "updated) VALUES (?,?, (SELECT ruling_state_ordinal FROM ruling_states "
            "WHERE ruling_state=?), ?,?,?)",
            (register_uuid(conn, f["ruling"]), "A Ruling", "active", "ruling body",
             now, now))
        # the source's timeline is just the equip birth write: hand-
        # planted data mints no timeline rows (direct SQL), and the
        # source's timeline is provenance, never imported
        conn.execute(
            "INSERT INTO meta (k, v) VALUES (?,?)", ("saga", "The Mythos"))
        conn.commit()
        return f


class ImportBirth(Base):
    """ImportBirth: import_mythos creates the sidecar eagerly and mints the
    birth frame (the birth event under the NEW key + its 1:1 history_refs
    mirror + the genesis row) inside its single spanning tx (SPEC 3.17);
    the source's timeline is not imported (the mythos carries no history
    layer)."""

    def test_import_mints_the_birth_frame_in_tx(self):
        self.plant()
        path = os.path.join(self.armory, "mythos.json")
        snapshot.write_mythos(self.db_path, self.key, path, "json")
        new_key = new_uuid7()
        dst = os.path.join(self.armory, new_key + ".db")
        result = snapshot.import_mythos(
            dst, new_key, snapshot.parse_mythos(self._read_text(path),
                                                "json"), path)
        # the birth write carries the request's UUIDv7 write id
        self.assertRegex(result["write_id"], UUID7_RE)
        # the sidecar file exists (created eagerly in the import tx)
        self.assertTrue(os.path.isfile(db.sidecar_path(dst)))
        conn = db.connect(dst)
        try:
            # the 1:1 mirror: the main db carries the same single row
            # (subject uuid only -- no op, no created); the source's
            # timeline is NOT imported (the mythos carries no history
            # layer), so the imported db's mirror holds the acquire
            # birth write alone
            self.assertEqual(
                [(r["history_ordinal"], r["write_rank_ordinal"], r["subject_uuid"])
                 for r in conn.execute(
                    "SELECT r.history_ordinal, r.write_rank_ordinal, "
                    "s.uuid AS subject_uuid FROM history_refs r "
                    "JOIN uuids s ON s.uuid_ordinal = "
                    "r.subject_uuid_ordinal")],
                [(1, 1, new_key)])
            self.assertEqual(
                [r["write_id"] for r in conn.execute(
                    "SELECT u.uuid AS write_id FROM history_refs r "
                    "JOIN uuids u ON u.uuid_ordinal = r.write_uuid_ordinal")],
                [result["write_id"]])
        finally:
            conn.close()
        sconn = db.connect(db.sidecar_path(dst))
        try:
            # walk-2 op 3: JOIN-RENDER the write uuid via the sidecar
            # registry
            # walk-2 pass H: op_id -- JOIN-RENDER the token string
            # through the seeded register (value-shaped pins hold).
            # op-qualifier phase 1 (2026-12-24): the qualified
            # rendering -- ` / qualifier` appended when non-empty.
            rev = sconn.execute(
                "SELECT h.history_ordinal, u.uuid AS write_id, "
                "h.write_rank_ordinal, "
                "o.op_class || ' / ' || o.op_action || "
                "CASE WHEN o.op_qualifier <> '' "
                "THEN ' / ' || o.op_qualifier ELSE '' END AS op, "
                "sb.uuid AS subject_uuid FROM history h "
                "JOIN historical_uuids u "
                "ON u.uuid_ordinal = h.write_uuid_ordinal "
                "JOIN historical_ops o "
                "ON o.op_id = h.op_id "
                "JOIN historical_uuids sb "
                "ON sb.uuid_ordinal = h.subject_uuid_ordinal "
                "ORDER BY h.history_ordinal"
            ).fetchall()
            self.assertEqual(
                [(r["history_ordinal"], r["write_rank_ordinal"], r["op"],
                  r["subject_uuid"]) for r in rev],
                [(1, 1, "vambrace / acquire", new_key)])
            self.assertEqual(rev[0]["write_id"], result["write_id"])
            gen2 = sconn.execute(
                "SELECT kind, detail, history_ordinal FROM genesis").fetchall()
            self.assertEqual(
                [(r["kind"], r["detail"], r["history_ordinal"]) for r in gen2],
                [("acquire", path, 1)])
        finally:
            sconn.close()
        # the source's own timeline (the equip birth write) is provenance:
        # its write id never lands in the imported db
        src_sconn = db.connect(db.sidecar_path(self.db_path))
        try:
            # walk-2 op 3: the source's write axis is write_uuid_ordinal
            # -- JOIN-RENDER as strings in the source's own registry
            src_wids = [r["write_id"] for r in src_sconn.execute(
                "SELECT u.uuid AS write_id FROM history h "
                "JOIN historical_uuids u "
                "ON u.uuid_ordinal = h.write_uuid_ordinal").fetchall()]
        finally:
            src_sconn.close()
        self.assertTrue(src_wids)
        imp = db.connect(db.sidecar_path(dst))
        try:
            for wid in src_wids:
                self.assertEqual(imp.execute(
                    "SELECT COUNT(*) c FROM history h "
                    "JOIN historical_uuids u "
                    "ON u.uuid_ordinal = h.write_uuid_ordinal "
                    "WHERE u.uuid = ?",
                    (wid,)).fetchone()["c"], 0)
        finally:
            imp.close()


class ComputeMythos(Base):
    def test_shape_all_six_spaces_and_meta(self):
        f = self.plant()
        p = snapshot.compute_mythos(self.conn, self.key)
        self.assertEqual(list(p), ["exported_at", "key", "saga", "spaces"])
        self.assertRegex(p["exported_at"], ISO_RE)
        self.assertEqual(p["key"], self.key)
        self.assertEqual(p["saga"], "The Mythos")
        self.assertEqual(list(p["spaces"]), list(snapshot.SPACES))
        # the history layer is not a space: no logs/timeline key in
        # SPACES or the payload (the mythos carries no history layer)
        self.assertNotIn("logs", snapshot.SPACES)
        self.assertNotIn("logs", p["spaces"])
        ch = p["spaces"]["chains"]
        self.assertEqual(len(ch), 1)
        ch = ch[0]
        self.assertEqual(set(ch), {"id", "name", "created", "updated",
                                   "intentions"})
        self.assertEqual(ch["id"], f["chain"])
        self.assertEqual(ch["name"], "Alpha")
        self.assertEqual(ch["intentions"], ["Sec"])
        self.assertRegex(ch["created"], ISO_RE)
        blades = p["spaces"]["blades"]
        self.assertEqual([b["id"] for b in blades], [f["blade1"],
                                                     f["blade2"]])
        self.assertEqual([b["pos"] for b in blades], [0, 1])
        self.assertEqual(blades[0]["chain"], "Alpha")
        self.assertEqual(blades[0]["chain_id"], f["chain"])
        self.assertEqual(set(blades[0]), {"id", "chain_id", "chain", "text",
                                          "pos", "created", "updated"})
        self.assertEqual(
            {(r["src_uuid"], r["dst_uuid"], r["kind"])
             for r in p["spaces"]["reblades"]},
            {(f["chain"], f["blade1"], "part-of"),
             (f["blade2"], f["chain"], "source")})
        # the backbone seed rides the equip (user ruling 2026-12-24):
        # the test's own intention is found among the seeded rows
        its = p["spaces"]["intentions"]
        sec = next(it for it in its if it["name"] == "Sec")
        self.assertEqual((sec["name"], sec["no_autolink"]), ("Sec", 0))
        oi = p["spaces"]["open_items"][0]
        self.assertEqual((oi["name"], oi["state"]), ("A Task", "open"))
        self.assertEqual(oi["freeform_current"], 1)
        self.assertEqual(oi["freeform_due"], "2026-12-01")
        self.assertNotIn("freeform_pending", oi)  # NULLs omitted
        ru = p["spaces"]["rulings"][0]
        self.assertEqual(ru["name"], "A Ruling")
        self.assertNotIn("number", ru)  # the column is retired (ruled 2026-12-03)
        self.assertEqual(ru["body"], "ruling body")

    def test_bare_db_omits_saga_and_seeds_the_backbone(self):
        payload, is_error = self.call({"action": "equip"})
        self.assertFalse(is_error, payload)
        key = payload["vambrace"]
        main = os.path.join(self.armory, key + ".db")
        # P1: the sidecar is created eagerly at birth (the birth frame)
        self.assertTrue(os.path.isfile(db.sidecar_path(main)))
        conn = db.connect(main)
        try:
            p = snapshot.compute_mythos(conn, key)
        finally:
            conn.close()
        self.assertEqual(list(p), ["exported_at", "key", "spaces"])
        self.assertNotIn("saga", p)
        # a fresh equip ships the seed set (user ruling 2026-12-24;
        # the pen is NOT a seed -- user ruling 2026-12-25): the
        # intentions space carries the 9 seeded backbone rows (each
        # no_autolink=1); the other five spaces are empty (the birth
        # write is a timeline entry, not a space row)
        for s in snapshot.SPACES:
            if s == "intentions":
                continue
            self.assertEqual(p["spaces"][s], [])
        its = p["spaces"]["intentions"]
        self.assertEqual(sorted(it["name"] for it in its),
                         sorted(verbs.BACKBONE_INTENTIONS))
        self.assertTrue(all(it["no_autolink"] == 1 for it in its))


class Exclusions(Base):
    def test_deflected_writes_and_registers_neither_read_nor_present(self):
        f = self.plant()
        now = db.now_ns()
        self.conn.execute(
            "INSERT INTO deflected_writes (created, op, args, state) "
            "VALUES (?,?,?,?)",
            (now, "chain_put", '{"marker": "DEFLECTED-MARKER"}', "pending"))
        self.conn.execute(
            "INSERT INTO autoexport_registers (root_uuid_ordinal, emit_path, "
            "emit_format, reblade_fidelity, created) "
            "VALUES (?,?,?,?,?)",
            (register_uuid(self.conn, f["chain"]),
             "REGISTERED-EMIT-MARKER.md", "json", "out", now))
        self.conn.commit()
        text = snapshot.render_mythos(
            snapshot.compute_mythos(self.conn, self.key), "json")
        self.assertNotIn("DEFLECTED-MARKER", text)
        self.assertNotIn("REGISTERED-EMIT-MARKER", text)
        self.assertNotIn("deflected", text)
        self.assertNotIn("autoexport", text)


class RoundTrip(Base):
    def test_parse_render_identity_all_four_formats(self):
        self.plant()
        payload = snapshot.compute_mythos(self.conn, self.key)
        for fmt in snapshot.ALLOWED_FORMATS:
            with self.subTest(fmt):
                self.assertEqual(
                    snapshot.parse_mythos(
                        snapshot.render_mythos(payload, fmt), fmt),
                    payload)

    def test_csv_header_and_meta_rows_first(self):
        self.plant()
        text = snapshot.render_mythos(
            snapshot.compute_mythos(self.conn, self.key), "csv")
        lines = text.splitlines()
        self.assertEqual(
            lines[0], "space,uuid,name,src,dst,kind,pos,text,epithet,note,extra")
        self.assertTrue(lines[1].startswith("meta,key," + self.key))
        self.assertTrue(lines[2].startswith("meta,saga,The Mythos"))
        self.assertTrue(lines[3].startswith("meta,exported_at,"))


class EpithetExport(Base):
    """The epithet rides the mythos export in every format (user ruling
    2026-12-28): a blade WITH an epithet renders it alongside the body; a
    blade without renders exactly as it always did."""

    def _label(self, f, blade_key, epithet):
        """Plant an epithet on one of the fixture's blades (direct SQL: the
        register ordinal is DISCOVERED, never hardcoded)."""
        self.conn.execute("INSERT INTO epithets (epithet) VALUES (?)",
                          (epithet,))
        ordinal = self.conn.execute(
            "SELECT epithet_ordinal FROM epithets WHERE epithet = ?",
            (epithet,)).fetchone()["epithet_ordinal"]
        self.conn.execute(
            "UPDATE blades SET blade_epithet_ordinal = ? "
            "WHERE blade_uuid_ordinal = ?",
            (ordinal, register_uuid(self.conn, f[blade_key])))
        self.conn.commit()

    def test_epithet_renders_and_round_trips_in_every_format(self):
        f = self.plant()
        self._label(f, "blade2", "Second Key")
        p = snapshot.compute_mythos(self.conn, self.key)
        blades = p["spaces"]["blades"]
        self.assertNotIn("epithet", blades[0])          # NULLs omitted
        self.assertEqual(blades[1]["epithet"], "Second Key")
        for fmt in snapshot.ALLOWED_FORMATS:
            with self.subTest(fmt):
                text = snapshot.render_mythos(p, fmt)
                self.assertIn("Second Key", text)
                self.assertIn("second blade", text)
                # the codec stays lossless: the label comes back out
                back = snapshot.parse_mythos(text, fmt)
                labelled = [b for b in back["spaces"]["blades"]
                            if b["id"] == f["blade2"]][0]
                self.assertEqual(labelled["epithet"], "Second Key")
                self.assertEqual(back, p)

    def test_md_renders_the_epithet_as_a_field_comment(self):
        f = self.plant()
        self._label(f, "blade2", "Second Key")
        text = snapshot.render_mythos(
            snapshot.compute_mythos(self.conn, self.key), "md")
        self.assertIn("<!-- epithet: Second Key -->", text)
        # the unlabelled blade carries no epithet comment at all
        self.assertEqual(text.count("<!-- epithet:"), 1)

    def test_csv_epithet_column(self):
        f = self.plant()
        self._label(f, "blade2", "Second Key")
        text = snapshot.render_mythos(
            snapshot.compute_mythos(self.conn, self.key), "csv")
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(
            rows[0], ["space", "uuid", "name", "src", "dst", "kind", "pos",
                      "text", "epithet", "note", "extra"])
        blades = [r for r in rows if r and r[0] == "blade"]
        self.assertEqual([r[7] for r in blades], ["first blade", "second blade"])
        # the epithet column: empty for the unlabelled blade (the common case)
        self.assertEqual([r[8] for r in blades], ["", "Second Key"])


class EpithetImport(Base):
    """Epithet restoration on import (user ruling 2026-12-28): the export
    renders the epithet; the acquire import restores it -- the round trip
    is lossless. The epithets register grows verb-assigned on import; the
    change is LIVE-ONLY (the sidecar timeline stays birth-only)."""

    def _label(self, f, blade_key, epithet):
        """Plant an epithet on one of the fixture's blades (direct SQL:
        the register ordinal is DISCOVERED, never hardcoded)."""
        self.conn.execute("INSERT INTO epithets (epithet) VALUES (?)",
                          (epithet,))
        ordinal = self.conn.execute(
            "SELECT epithet_ordinal FROM epithets WHERE epithet = ?",
            (epithet,)).fetchone()["epithet_ordinal"]
        self.conn.execute(
            "UPDATE blades SET blade_epithet_ordinal = ? "
            "WHERE blade_uuid_ordinal = ?",
            (ordinal, register_uuid(self.conn, f[blade_key])))
        self.conn.commit()

    def test_import_restores_the_epithet_every_format(self):
        f = self.plant()
        self._label(f, "blade2", "Second Key")
        p = snapshot.compute_mythos(self.conn, self.key)
        for fmt in snapshot.ALLOWED_FORMATS:
            with self.subTest(fmt):
                new_key = new_uuid7()
                dst = os.path.join(self.armory, new_key + ".db")
                payload = snapshot.parse_mythos(
                    snapshot.render_mythos(p, fmt), fmt)
                snapshot.import_mythos(dst, new_key, payload,
                                       "<in-memory>")
                conn = db.connect(dst)
                try:
                    rows = {r["uuid"]: r["epithet"] for r in conn.execute(
                        "SELECT g.uuid AS uuid, e.epithet AS epithet "
                        "FROM blades b JOIN uuids g "
                        "ON g.uuid_ordinal = b.blade_uuid_ordinal "
                        "LEFT JOIN epithets e "
                        "ON e.epithet_ordinal = b.blade_epithet_ordinal")}
                    # the labelled blade's epithet is restored ...
                    self.assertEqual(rows[f["blade2"]], "Second Key")
                    # ... the unlabelled blade stays NULL (the common case)
                    self.assertIsNone(rows[f["blade1"]])
                    # the register grew verb-assigned on import
                    self.assertEqual(
                        [r["epithet"] for r in conn.execute(
                            "SELECT epithet FROM epithets")],
                        ["Second Key"])
                finally:
                    conn.close()
                # LIVE-ONLY: the sidecar timeline is birth-only (the
                # epithet import writes no history rows)
                sconn = db.connect(db.sidecar_path(dst))
                try:
                    self.assertEqual(
                        sconn.execute("SELECT COUNT(*) c FROM history")
                        .fetchone()["c"], 1)
                finally:
                    sconn.close()

    def test_import_re_export_round_trip_is_lossless(self):
        # export -> import -> export: the second snapshot renders the
        # epithet exactly as the first did
        f = self.plant()
        self._label(f, "blade2", "Second Key")
        first = snapshot.compute_mythos(self.conn, self.key)
        new_key = new_uuid7()
        dst = os.path.join(self.armory, new_key + ".db")
        snapshot.import_mythos(dst, new_key, first, "<in-memory>")
        conn = db.connect(dst)
        try:
            second = snapshot.compute_mythos(conn, new_key)
        finally:
            conn.close()
        self.assertEqual(second["spaces"]["blades"],
                         first["spaces"]["blades"])


class ParseRejections(Base):
    def test_stack_shaped_payload_rejected(self):
        for text, fmt in (
                (json.dumps({
                    "root": {"uuid": new_uuid7(), "space": "chain",
                             "name": "A"},
                    "reblades": [], "stack": {"chains": [], "blades": []},
                    "counts": {"chains": 0, "blades": 0},
                    "reblade_fidelity": "out",
                    "exported_at": "2026-11-27T00:00:00.000Z"}), "json"),
                ("space,uuid,name,src,dst,kind,pos,text,note\n"
                 "chain,c1,Alpha,,,,,,\n"
                 "blade,b1,Alpha,,,0,first,,\n", "csv")):
            with self.subTest(fmt):
                with self.assertRaises(ValueError) as ctx:
                    snapshot.parse_mythos(text, fmt)
                self.assertIn("not a whole-vambrace snapshot",
                              str(ctx.exception))

    def test_legacy_payload_with_logs_key_is_ignored(self):
        # a legacy 7-space payload (carrying a `logs` list) still parses:
        # the key is provenance of an old file -- ignored, never a space
        spaces = {s: [] for s in snapshot.SPACES}
        spaces["logs"] = []
        text = json.dumps({
            "exported_at": "2026-11-27T00:00:00.000Z",
            "key": new_uuid7(),
            "spaces": spaces,
        })
        payload = snapshot.parse_mythos(text, "json")
        self.assertEqual(list(payload["spaces"]), list(snapshot.SPACES))
        self.assertNotIn("logs", payload["spaces"])

    def test_corrupt_input_is_a_clean_error(self):
        with self.assertRaises(ValueError) as ctx:
            snapshot.parse_mythos("this is not json", "json")
        self.assertIn("corrupt json snapshot", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            snapshot.parse_mythos("this is not json", "ndjson")
        self.assertIn("corrupt ndjson snapshot", str(ctx.exception))
        with self.assertRaises(ValueError):
            snapshot.parse_mythos(42, "csv")
        with self.assertRaises(ValueError):
            snapshot.parse_mythos("x", "yaml")
        with self.assertRaises(ValueError):
            snapshot.render_mythos(
                {"exported_at": "2026-11-27T00:00:00.000Z",
                 "key": new_uuid7(),
                 "spaces": {s: [] for s in snapshot.SPACES}}, "yaml")


class WriteMythos(Base):
    def test_atomic_read_only_returns_bytes(self):
        f = self.plant()
        now = db.now_ns()
        self.conn.execute(
            "INSERT INTO autoexport_registers (root_uuid_ordinal, emit_path, "
            "emit_format, reblade_fidelity, last_sig, last_emitted, "
            "created) VALUES (?,?,?,?,?,?,?)",
            (register_uuid(self.conn, f["chain"]),
             "reg.md", "json", "out", "sig-abc", now, now))
        self.conn.commit()
        counts_before = self._counts()
        file_before = self._read_bytes(self.db_path)
        out = os.path.join(self._tmp, "mythos.json")
        n = snapshot.write_mythos(self.db_path, self.key, out, "json")
        self.assertEqual(n, os.path.getsize(out))
        self.assertEqual(n, len(self._read_bytes(out)))
        doc = json.loads(self._read_text(out))
        self.assertEqual(doc["key"], self.key)
        self.assertEqual(doc["saga"], "The Mythos")
        self.assertRegex(doc["exported_at"], ISO_RE)
        self.assertEqual(set(doc["spaces"]), set(snapshot.SPACES))
        self.assertEqual(self._counts(), counts_before)
        self.assertEqual(self._read_bytes(self.db_path), file_before)
        self.assertEqual([x for x in os.listdir(self._tmp)
                          if ".tmp-" in x], [])


class FurnishMythos(Base):
    def _furnish(self, root, emit_path, emit_format="json", **extra):
        args = {"action": "furnish", "vambrace": self.key, "root": root,
                "emit_path": emit_path, "emit_format": emit_format}
        args.update(extra)
        return self.call(args)

    def test_mythos_end_to_end(self):
        self.plant()
        out = os.path.join(self._tmp, "mythos.json")
        file_before = self._read_bytes(self.db_path)
        counts_before = self._counts()
        p, e = self._furnish("mythos", out)
        self.assertFalse(e, p)
        self.assertEqual(list(p), ["root", "emit_path", "emit_format",
                                   "bytes", "exported"])
        self.assertEqual(p["root"], "mythos")
        self.assertEqual(p["emit_path"], out)
        self.assertEqual(p["emit_format"], "json")
        self.assertTrue(p["exported"])
        self.assertEqual(p["bytes"], os.path.getsize(out))
        self.assertNotIn("write_id", p)  # no mutation markers
        doc = json.loads(self._read_text(out))
        self.assertEqual(doc["key"], self.key)
        self.assertEqual(doc["saga"], "The Mythos")
        self.assertRegex(doc["exported_at"], ISO_RE)
        self.assertEqual(set(doc["spaces"]), set(snapshot.SPACES))
        self.assertEqual(len(doc["spaces"]["chains"]), 1)
        self.assertEqual(len(doc["spaces"]["blades"]), 2)
        self.assertEqual(self._counts(), counts_before)
        self.assertEqual(self._read_bytes(self.db_path), file_before)

    def test_mythos_lands_in_all_four_formats(self):
        self.plant()
        payload = snapshot.compute_mythos(self.conn, self.key)
        # exported_at is stamped per render (wall clock) — not comparable
        # across calls; compare the content around it.
        payload.pop("exported_at")
        for fmt in snapshot.ALLOWED_FORMATS:
            with self.subTest(fmt):
                out = os.path.join(self._tmp, "mythos.%s" % fmt)
                p, e = self._furnish("mythos", out, emit_format=fmt)
                self.assertFalse(e, p)
                self.assertEqual(p["bytes"], os.path.getsize(out))
                parsed = snapshot.parse_mythos(self._read_text(out), fmt)
                self.assertRegex(parsed["exported_at"], ISO_RE)
                parsed.pop("exported_at")
                self.assertEqual(parsed, payload)

    def test_mythos_rejects_reblade_fidelity(self):
        self.plant()
        out = os.path.join(self._tmp, "fid.json")
        counts_before = self._counts()
        for mode in ("none", "in", "out", "both"):
            with self.subTest(mode):
                p, e = self._furnish("mythos", out,
                                     reblade_fidelity=mode)
                self.assertTrue(e)
                self.assertEqual(self._code(p), "validation_failed")
                self.assertIn("mythos", p["error"]["message"])
        self.assertFalse(os.path.exists(out))
        self.assertEqual(self._counts(), counts_before)

    def test_garbage_root_is_malformed(self):
        self.plant()
        out = os.path.join(self._tmp, "bad.json")
        p, e = self._furnish("not-a-uuid", out)
        self.assertTrue(e)
        self.assertEqual(self._code(p), "malformed")
        self.assertIn("not-a-uuid", p["error"]["message"])
        self.assertFalse(os.path.exists(out))

    def test_uuid_shaped_unresolved_root_stacks_not_found(self):
        self.plant()
        out = os.path.join(self._tmp, "nf.json")
        p, e = self._furnish(new_uuid7(), out)
        self.assertTrue(e)
        self.assertEqual(self._code(p), "not_found")
        # conform ruling 2026-12-28: the root gate is v7-strict
        # (lowercase-only) -- an uppercase UUID is no longer accepted as
        # UUID-shaped; the malformed gate catches it (Qatena mints
        # lowercase UUIDv7 exclusively, so uppercase never occurs in practice)
        cid = self.conn.execute(
            "SELECT chain_id FROM vChains LIMIT 1").fetchone()["chain_id"]
        p, e = self._furnish(cid.upper(), out)
        self.assertTrue(e)
        self.assertEqual(self._code(p), "malformed")
        self.assertFalse(os.path.exists(out))

    def test_missing_or_empty_root_rejected_as_before(self):
        out = os.path.join(self._tmp, "no-root.json")
        for args in ({}, {"root": ""}, {"root": 42}):
            with self.subTest(args):
                p, e = self.call({
                    "action": "furnish", "vambrace": self.key,
                    "emit_path": out, "emit_format": "json", **args})
                self.assertTrue(e)
                self.assertEqual(self._code(p), "validation_failed")
        self.assertFalse(os.path.exists(out))

    def test_register_autoexport_rejects_mythos(self):
        self.plant()
        out = os.path.join(self._tmp, "reg.json")
        counts_before = self._counts()
        p, e = self.call({
            "action": "register_autoexport", "vambrace": self.key,
            "root": "mythos", "emit_path": out, "emit_format": "json"})
        self.assertTrue(e)
        self.assertEqual(self._code(p), "validation_failed")
        self.assertIn("mythos", p["error"]["message"])
        self.assertFalse(os.path.exists(out))
        self.assertEqual(self._counts(), counts_before)

    def test_stack_mode_via_furnish_keeps_the_old_shape(self):
        f = self.plant()
        out = os.path.join(self._tmp, "stack.json")
        p, e = self._furnish(f["chain"], out)
        self.assertFalse(e, p)
        self.assertEqual(p["root"], f["chain"])
        self.assertEqual(p["root_space"], "chain")
        self.assertEqual(p["reblade_fidelity"], "out")
        self.assertEqual(p["stack"], {"chains": 1, "blades": 2})
        self.assertTrue(p["exported"])
        self.assertRegex(p["exported_at"], ISO_RE)
        self.assertNotIn("write_id", p)
        self.assertNotIn("replaced", p)
        doc = json.loads(self._read_text(out))
        self.assertEqual(doc["root"]["uuid"], f["chain"])
        self.assertEqual(doc["root"]["space"], "chain")


if __name__ == "__main__":
    unittest.main()
