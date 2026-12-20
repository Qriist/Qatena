"""The per-vambrace history sidecar <key>.history.db (SPEC 3.17,
three-id model). The sidecar is created eagerly at birth (equip /
acquire seed their one-row genesis frame; a pre-build vambrace gets the
sidecar at its next routed open with NO genesis row), ATTACHed at every
routed open so event rows and the writes they record land or roll back
in ONE spanning BEGIN IMMEDIATE..COMMIT, and travels as a unit through
the waylay / recover / dismantle lifecycle pair (state IS file
location). The armory scan stays structurally blind to it. The event
minting map of SPEC 3.17 — which writes mint which (subject_uuid,
field, old, new) rows, and what never mints. The {genesis, history, trace}
response shape / read-surface keys build on this file.
Unit level: server._call_vambrace + server._call_routed + server
sidecar helpers + qatena.armory against a temp armory dir."""
import json
import os
import shutil
import tempfile
import time
import unittest

from qatena import armory, db, server, verbs
from qatena.uuid7 import new_uuid7

from helpers import ISO_RE, UUID_RE

# Phase 2 visit 4 (the chain family): the chain_put / chain_delete rows
# carry the COMPLETE stamp (put CONFIRMED by the user 2026-12-06 -- the
# deferred pen-birth ruling is recorded, mint-map rows 56/66); the
# post-put name rides historical_chains instead. The chain /
# split driver row is STAMPED COMPLETE (CONFIRMED by the user
# 2026-12-06 after the on-disk verification of the attach-is-intrinsic
# build, mint-map rows 7/8/9 OK; the placeholder field + the new
# chain's uuid still do not ride the row's value slots).
CHAIN_STAMP = "[PHASE 2][COMPLETE]"
CHAIN_DELETE_STAMP = "[PHASE 2][COMPLETE]"  # flipped at the user confirmation
# 2026-12-06 (rows 5/6 OK; cascade verified 15/15)
SPLIT_STAMP = "[PHASE 2][COMPLETE]"  # flipped at the user confirmation
# 2026-12-06 (on-disk verification; rows 7/8/9 OK)
MERGE_STAMP = "[PHASE 2][COMPLETE]"  # flipped at the user confirmation
# 2026-12-07 (the visit's intent pass settled; rows 10/11 OK)
# Phase 2 visit 5 (the blade family): the blade_insert / edit / move /
# delete rows carry the IN_DISCUSSION stamp in the value slots; the
# payload (chain_id + blade_id + blade_body + reordered) rides
# historical_blades, 1:1 with the claiming row (the twin,
# historical_blade_order, fires ONLY for genuine rebuilds -- tail
# appends / deletes / landings write zero twin rows).
BLADE_STAMP = "[PHASE 2][COMPLETE]"
REBLADE_STAMP = "[PHASE 2][COMPLETE]"  # flipped at the user confirmation 2026-12-10


class Base(unittest.TestCase):
    def setUp(self):
        self.armory = tempfile.mkdtemp(prefix="qatena-history-")

    def tearDown(self):
        shutil.rmtree(self.armory, ignore_errors=True)

    # -- vambrace actions ---------------------------------------------------
    def call(self, arguments):
        return server._call_vambrace(self.armory, arguments)

    def equip(self, **extra):
        payload, is_error = self.call(dict({"action": "equip"}, **extra))
        self.assertFalse(is_error, "equip failed: %r" % payload)
        return payload

    def make(self, **extra):
        return self.equip(**extra)["vambrace"]

    def waylay(self, key):
        return self.call({"action": "waylay", "vambrace": key,
                          "emit_path": self.emit_path(),
                          "emit_format": "json"})

    def recover(self, key):
        return self.call({"action": "recover", "vambrace": key})

    def dismantle(self, key):
        return self.call({"action": "dismantle", "vambrace": key})

    def emit_path(self, name="snap.json"):
        return os.path.join(self.armory, name)

    # -- file locations ------------------------------------------------------
    def live_path(self, key):
        return os.path.join(self.armory, key + ".db")

    def sidecar_path(self, key):
        return os.path.join(self.armory, key + ".history.db")

    def waylay_sidecar(self, key):
        return os.path.join(self.armory, armory.WAYLAY_DIR, key + ".history.db")

    # -- direct sidecar reads (storage-level assertions only) ----------------
    def genesis_rows(self, path):
        """(kind, detail, history_ordinal, created) in created order."""
        conn = db.connect(path)
        try:
            return [tuple(r) for r in conn.execute(
                "SELECT kind, detail, history_ordinal, created FROM genesis "
                "ORDER BY created")]
        finally:
            conn.close()

    def rev_rows(self, path):
        """All event rows of a sidecar's `history` table, as
        (subject_uuid, field, old_val, new_val, history_ordinal,
        write_id, write_rank_ordinal, op, timestamp) in history_ordinal
        (emission) order. Tuple POSITIONS are stable across the
        stage-1 column rename."""
        conn = db.connect(path)
        try:
            # walk-2 op 3: history stores write_uuid_ordinal (INTEGER);
            # JOIN-RENDER the uuid string under the write_id position --
            # consumers pin it against the responses' write_id strings
            # (value-shaped pins hold).
            # walk-2 pass G: history stores subject_uuid_ordinal (INTEGER,
            # FK onto historical_uuids); JOIN-RENDER the subject uuid
            # string under the subject_uuid position (sidecar registry).
            # walk-2 pass H: op_id (FK onto the seeded historical_ops
            # register) -- JOIN-RENDER the token string under the op
            # position (value-shaped pins hold).
            return [tuple(r) for r in conn.execute(
                "SELECT s.uuid, h.field, h.old_val, h.new_val, "
                "h.history_ordinal, "
                "u.uuid, h.write_rank_ordinal, "
                "o.op_class || ' / ' || o.op_action, h.timestamp "
                "FROM history h "
                "JOIN historical_uuids u "
                "ON u.uuid_ordinal = h.write_uuid_ordinal "
                "JOIN historical_ops o "
                "ON o.op_id = h.op_id "
                "JOIN historical_uuids s "
                "ON s.uuid_ordinal = h.subject_uuid_ordinal "
                "ORDER BY h.history_ordinal")]
        finally:
            conn.close()

    def order_snapshots(self, key, history_id=None, write_id=None,
                        chain_id=None):
        """The sidecar's historical_blade_order rows as
        (history_ordinal, write_id, chain_id, blade_id, blade_pos) in rowid order
        (the append-only post-verb slot-list snapshots)."""
        conn = db.connect(self.sidecar_path(key))
        try:
            # walk-2 op 4: the twin stores write_uuid_ordinal --
            # JOIN-RENDER the uuid string via the sidecar registry under
            # the write_id slot (the consumers pin the responses'
            # write_id strings -- value-shaped pins hold; the op 3
            # precedent); the write_id filter accepts a uuid string.
            # walk 2 pass D: the twin's blade_id ordinalized --
            # JOIN-RENDER via the sidecar registry (a third JOIN).
            sql = ("SELECT t.history_ordinal, u.uuid, c.uuid AS chain_id, "
                   "b.uuid AS blade_id, t.blade_pos "
                   "FROM historical_blade_order t "
                   "JOIN historical_uuids u "
                   "ON u.uuid_ordinal = t.write_uuid_ordinal "
                   "JOIN historical_uuids c "
                   "ON c.uuid_ordinal = t.chain_uuid_ordinal "
                   "JOIN historical_uuids b "
                   "ON b.uuid_ordinal = t.blade_uuid_ordinal WHERE 1=1")
            args = []
            if history_id is not None:
                sql += " AND t.history_ordinal=?"
                args.append(history_id)
            if write_id is not None:
                sql += " AND u.uuid=?"
                args.append(write_id)
            if chain_id is not None:
                sql += " AND c.uuid=?"
                args.append(chain_id)
            return [tuple(r) for r in
                    conn.execute(sql + " ORDER BY t.rowid", args)]
        finally:
            conn.close()

    # -- P4: routed writes ----------------------------------------------------
    def w(self, key, verb, **args):
        """Drive one routed write; assert success; return the payload."""
        return self.w_args(key, verb, args)

    def w_args(self, key, verb, args):
        """As w, but with a raw args dict (for reserved-word keys)."""
        payload, is_error = server._call_routed(
            self.armory, verb, dict({"vambrace": key}, **args))
        self.assertFalse(is_error, repr(payload))
        return payload

    def rows_for(self, key, uuid):
        """The sidecar's event rows of one entity (all nine columns)."""
        return [r for r in self.rev_rows(self.sidecar_path(key)) if r[0] == uuid]

    def chain_header_family_rows(self, key, history_id=None):
        """The sidecar's historical_chains rows (the visit-4
        chain-family wide snapshot) as (history_ordinal, name) in rowid
        (insertion) order; optionally filtered on the anchor
        history_ordinal."""
        conn = db.connect(self.sidecar_path(key))
        try:
            # read through vHistorical_chains (the `v<Table>` view
            # convention, user ruling 2026-12-19; the blade-pass
            # precedent): the view denormalizes the name ordinal back
            # to the freeform register's TEXT value. Views carry no
            # rowid; the family PK is a rowid alias, so ordering by
            # history_ordinal reproduces insertion order.
            sql = ("SELECT history_ordinal, chain_name "
                   "FROM vHistorical_chains WHERE 1=1")
            args = []
            if history_id is not None:
                sql += " AND history_ordinal=?"
                args.append(history_id)
            return [tuple(r) for r in conn.execute(
                sql + " ORDER BY history_ordinal", args).fetchall()]
        finally:
            conn.close()

    def merge_family_rows(self, key, history_id=None):
        """The sidecar's historical_chain_merges rows (the field-sweep
        gap-fix family, ruled 2026-12-18 option A) as
        (history_ordinal, write_id, into_uuid) in rowid (insertion) order;
        optionally filtered on the anchor history_ordinal. The subject (the
        fold) rides the anchor row's uuid -- the table carries the
        NON-subject payload (the survivor's uuid) only."""
        conn = db.connect(self.sidecar_path(key))
        try:
            # walk-2 op 4: ordinal storage + registry JOIN-RENDER of the
            # uuid string under the write_id slot (the twin precedent).
            sql = ("SELECT m.history_ordinal, u.uuid, i.uuid AS into_uuid "
                   "FROM historical_chain_merges m "
                   "JOIN historical_uuids u "
                   "ON u.uuid_ordinal = m.write_uuid_ordinal "
                   "JOIN historical_uuids i "
                   "ON i.uuid_ordinal = m.into_uuid_ordinal WHERE 1=1")
            args = []
            if history_id is not None:
                sql += " AND history_ordinal=?"
                args.append(history_id)
            return [tuple(r) for r in conn.execute(
                sql + " ORDER BY m.rowid", args).fetchall()]
        finally:
            conn.close()

    def chain_header_family_write_ids(self, key, history_id=None):
        """The family rows' write_id column (the double anchor's
        second half) in rowid (insertion) order."""
        conn = db.connect(self.sidecar_path(key))
        try:
            # walk-2 op 4: ordinal storage + registry JOIN-RENDER of the
            # uuid string (the twin precedent).
            sql = ("SELECT u.uuid FROM historical_chains f "
                   "JOIN historical_uuids u "
                   "ON u.uuid_ordinal = f.write_uuid_ordinal WHERE 1=1")
            args = []
            if history_id is not None:
                sql += " AND history_ordinal=?"
                args.append(history_id)
            return [r[0] for r in conn.execute(
                sql + " ORDER BY f.rowid", args).fetchall()]
        finally:
            conn.close()

    def blade_family_rows(self, key, history_id=None):
        """The sidecar's historical_blades rows (the visit-5
        blade family: the live blades value-address mirror + the
        reordered flag) as (history_ordinal, chain_id, blade_id, blade_body,
        reordered) in rowid (insertion) order; optionally filtered on
        the anchor history_ordinal."""
        conn = db.connect(self.sidecar_path(key))
        try:
            # read through vHistorical_blades (the `v<Table>` view
            # convention, user ruling 2026-12-19; the reblade-pass
            # precedent): the view denormalizes the body ordinal back
            # to the freeform register's TEXT value. Views carry no
            # rowid; the family PK is a rowid alias, so ordering by
            # history_ordinal reproduces insertion order.
            sql = ("SELECT history_ordinal, chain_id, blade_id, blade_body, "
                   "reordered FROM vHistorical_blades WHERE 1=1")
            args = []
            if history_id is not None:
                sql += " AND history_ordinal=?"
                args.append(history_id)
            return [tuple(r) for r in conn.execute(
                sql + " ORDER BY history_ordinal", args).fetchall()]
        finally:
            conn.close()

    def blade_family_write_ids(self, key, history_id=None):
        """The family rows' write_id column (the double anchor's
        second half) in rowid (insertion) order."""
        conn = db.connect(self.sidecar_path(key))
        try:
            # walk-2 op 4: ordinal storage + registry JOIN-RENDER of the
            # uuid string (the twin precedent).
            sql = ("SELECT u.uuid FROM historical_blades f "
                   "JOIN historical_uuids u "
                   "ON u.uuid_ordinal = f.write_uuid_ordinal WHERE 1=1")
            args = []
            if history_id is not None:
                sql += " AND history_ordinal=?"
                args.append(history_id)
            return [r[0] for r in conn.execute(
                sql + " ORDER BY f.rowid", args).fetchall()]
        finally:
            conn.close()

    def reblade_family_rows(self, key, history_id=None):
        """The sidecar's historical_reblades rows (the visit-6 reblade
        family: the FLOOR shape for all reblades -- the basic family
        first, rulings ignored this pass) as (history_ordinal,
        reblade_kind, dst_uuid, note) in rowid (insertion) order; optionally filtered
        on the anchor history_ordinal."""
        conn = db.connect(self.sidecar_path(key))
        try:
            # read through vHistorical_reblades (the `v<Table>` view
            # convention, user ruling 2026-12-19): the view denormalizes
            # the ordinal back to the register's TEXT value. Views carry
            # no rowid; the family PK is a rowid alias, so ordering by
            # history_ordinal reproduces insertion order.
            sql = ("SELECT history_ordinal, reblade_kind, dst_uuid, "
                   "note FROM vHistorical_reblades "
                   "WHERE 1=1")
            args = []
            if history_id is not None:
                sql += " AND history_ordinal=?"
                args.append(history_id)
            return [tuple(r) for r in conn.execute(
                sql + " ORDER BY history_ordinal", args).fetchall()]
        finally:
            conn.close()

    def reblade_family_write_ids(self, key, history_id=None):
        """The family rows' write_id column (the double anchor's
        second half) in rowid (insertion) order."""
        conn = db.connect(self.sidecar_path(key))
        try:
            # walk-2 op 4: ordinal storage + registry JOIN-RENDER of the
            # uuid string (the twin precedent).
            sql = ("SELECT u.uuid FROM historical_reblades f "
                   "JOIN historical_uuids u "
                   "ON u.uuid_ordinal = f.write_uuid_ordinal WHERE 1=1")
            args = []
            if history_id is not None:
                sql += " AND history_ordinal=?"
                args.append(history_id)
            return [r[0] for r in conn.execute(
                sql + " ORDER BY f.rowid", args).fetchall()]
        finally:
            conn.close()

    # -- P5: routed reads ----------------------------------------------------
    def r(self, key, verb, **args):
        """Drive one routed read; return (payload, is_error)."""
        return server._call_routed(self.armory, verb,
                                   dict({"vambrace": key}, **args))

    def log_rows(self, key):
        """The main db's stored-write count (read-only assertions):
        DISTINCT write over history_refs (the 1:1 event mirror).
        Walk-2 op 3: counts write_uuid_ordinal directly -- pure count,
        ordinal-agnostic."""
        conn = db.connect(self.live_path(key))
        try:
            return conn.execute(
                "SELECT COUNT(DISTINCT write_uuid_ordinal) c FROM history_refs"
            ).fetchone()["c"]
        finally:
            conn.close()


class Birth(Base):
    """Sidecar creation is eager: equip and acquire seed the one-row
    genesis frame; a pre-build vambrace gets the sidecar at open with an
    EMPTY genesis table (no false birth claim)."""

    def test_equip_seeds_the_genesis_frame(self):
        key = self.make()
        self.assertTrue(os.path.isfile(self.sidecar_path(key)))
        rows = self.genesis_rows(self.sidecar_path(key))
        self.assertEqual(len(rows), 1)
        kind, detail, history_id, created = rows[0]
        self.assertEqual(kind, "equip")
        self.assertIsNone(detail)
        self.assertEqual(history_id, 1)  # the birth event
        self.assertIsInstance(created, int)
        self.assertGreater(created, 0)
        # the birth write: the self-key mirror row (history_ordinal 1)
        # + the birth event row (op 'vambrace / equip'; Phase 2 visit 1:
        # the value slots carry the spin-out stamp, the payload rides in
        # historical_vambrace_ops)
        conn = db.connect(self.live_path(key))
        try:
            # walk-2 op 3: JOIN-RENDER the uuid string under write_id
            # (compared against the sidecar's rendered write_id below)
            # walk-2 pass G: subject_uuid_ordinal -- render via the main
            # registry (uuids).
            ref = conn.execute(
                "SELECT u.uuid AS write_id, s.uuid AS subject_uuid "
                "FROM history_refs r "
                "JOIN uuids u ON u.uuid_ordinal = r.write_uuid_ordinal "
                "JOIN uuids s ON s.uuid_ordinal = r.subject_uuid_ordinal "
                "WHERE r.history_ordinal = 1").fetchone()
            self.assertEqual(ref["subject_uuid"], key)
        finally:
            conn.close()
        birth = self.rev_rows(self.sidecar_path(key))
        self.assertEqual(len(birth), 1)
        (uuid, field, old, new, row_history_id, row_write_id,
         row_write_index, op, row_created) = birth[0]
        self.assertEqual(uuid, key)
        # Phase 2 visit 1: the spun-out op's value slots carry the
        # stamp (the payload rides in historical_vambrace_ops)
        self.assertEqual(field, "[PHASE 2][COMPLETE]")
        self.assertEqual(old, "[PHASE 2][COMPLETE]")
        self.assertEqual(new, "[PHASE 2][COMPLETE]")
        self.assertEqual(row_history_id, 1)
        # the 1:1 mirror: the same write_id as the main db's ref
        self.assertEqual(row_write_id, ref["write_id"])
        self.assertEqual(row_write_index, 1)
        self.assertIsInstance(row_created, int)
        self.assertEqual(op, "vambrace / equip")

    def test_equip_sidecar_schema_is_complete(self):
        key = self.make()
        conn = db.connect(self.sidecar_path(key))
        try:
            names = {r["name"] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN "
                "('table', 'index')")}
            self.assertIn("genesis", names)
            self.assertIn("history", names)
            self.assertIn("idx_history_subject_uuid", names)
            self.assertIn("idx_history_write_uuid_ordinal", names)
            self.assertNotIn("revisions", names)
        finally:
            conn.close()

    def test_prebuild_vambrace_gets_sidecar_at_open(self):
        key = self.make()
        os.remove(self.sidecar_path(key))  # simulate a pre-build vambrace
        payload, is_error = server._call_routed(
            self.armory, "chain_put",
            {"vambrace": key, "name": "A"})
        self.assertFalse(is_error, repr(payload))
        self.assertTrue(os.path.isfile(self.sidecar_path(key)))
        self.assertEqual(self.genesis_rows(self.sidecar_path(key)), [])
        # the write mints its event row into the fresh sidecar; the
        # lost sidecar broke the 1:1 mirror (a declared consequence of
        # the loss itself), but the dense sequence continues from the
        # MAIN axis: the birth event held history_ordinal 1, so this
        # row is 2
        rows = self.rev_rows(self.sidecar_path(key))
        self.assertEqual(
            [r[:4] for r in rows],
            [(payload["chain_id"], CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP)])
        # the post-put name rides the family table (visit 4)
        self.assertEqual(
            [r[1] for r in self.chain_header_family_rows(key)], ["A"])
        self.assertEqual([r[4] for r in rows], [2])
        self.assertEqual([r[6] for r in rows], [1])  # write_rank_ordinal 1
        # the write itself still landed
        conn = db.connect(self.live_path(key))
        try:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) c FROM chains").fetchone()["c"], 1)
        finally:
            conn.close()


class Span(Base):
    """The attached sidecar participates in the ONE spanning
    BEGIN IMMEDIATE..COMMIT with the main db: one failure rolls back
    both files, one COMMIT writes both (plain SQLite multi-database
    transaction semantics; no recovery machinery)."""

    def _attached(self, key):
        path = self.live_path(key)
        conn = db.connect(path)
        server._attach_history(conn, path)
        return conn

    def _write_span(self, key):
        conn = self._attached(key)
        conn.execute("BEGIN IMMEDIATE")
        wid, uuid = new_uuid7(), new_uuid7()
        # walk-2 op 3: both timeline files store write_uuid_ordinal
        # (FK-enforced onto the per-db registries) -- register the
        # write uuid into BOTH registries first (lockstep, as the
        # server does), then insert the assigned ordinals.
        conn.execute("INSERT INTO uuids (uuid) VALUES (?)", (wid,))
        woid_main = conn.execute(
            "SELECT uuid_ordinal FROM uuids WHERE uuid = ?", (wid,)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO hist.historical_uuids (uuid) VALUES (?)", (wid,))
        woid_hist = conn.execute(
            "SELECT uuid_ordinal FROM hist.historical_uuids WHERE uuid = ?",
            (wid,)).fetchone()[0]
        # walk-2 pass G: subject is stored as subject_uuid_ordinal --
        # register the subject into BOTH registries (lockstep, op 3
        # precedent) and insert the per-file assigned ordinals.
        conn.execute("INSERT INTO uuids (uuid) VALUES (?)", (uuid,))
        soid_main = conn.execute(
            "SELECT uuid_ordinal FROM uuids WHERE uuid = ?",
            (uuid,)).fetchone()[0]
        conn.execute(
            "INSERT INTO hist.historical_uuids (uuid) VALUES (?)", (uuid,))
        soid_hist = conn.execute(
            "SELECT uuid_ordinal FROM hist.historical_uuids WHERE uuid = ?",
            (uuid,)).fetchone()[0]
        conn.execute(
            "INSERT INTO history_refs (history_ordinal, write_uuid_ordinal, "
            "write_rank_ordinal, "
            "subject_uuid_ordinal) VALUES (2, ?, 1, ?)",
            (woid_main, soid_main))
        # walk-2 pass H: op_id (FK onto the seeded historical_ops
        # register) -- resolve a real token at INSERT time. The span
        # test never reads the op value (row counts only), so any
        # registered token carries it; 'chain / put' is as good as any.
        conn.execute(
            "INSERT INTO hist.history (history_ordinal, write_uuid_ordinal, "
            "write_rank_ordinal, "
            "op_id, subject_uuid_ordinal, field, old_val, new_val, timestamp) "
            "VALUES (2, ?, 1, "
            "(SELECT op_id FROM hist.historical_ops WHERE op_class='chain' "
            "AND op_action='put'), ?, 'text', NULL, 'x', ?)",
            (woid_hist, soid_hist, db.now_ns()))
        return conn

    def test_rollback_covers_both_files(self):
        key = self.make()
        conn = self._write_span(key)
        try:
            conn.execute("ROLLBACK")
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) c FROM history_refs").fetchone()["c"], 1)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) c FROM hist.history").fetchone()["c"], 1)
        finally:
            conn.close()

    def test_commit_covers_both_files(self):
        key = self.make()
        conn = self._write_span(key)
        try:
            conn.execute("COMMIT")
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) c FROM history_refs").fetchone()["c"], 2)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) c FROM hist.history").fetchone()["c"], 2)
        finally:
            conn.close()


class AcquireGenesis(Base):
    """acquire's genesis row points at the mythos source path; the
    source's timeline is NOT imported (the mythos carries no history
    layer), so the acquire birth event is history_id 1 (self-key
    mirror row + birth event row + genesis row)."""

    def test_acquire_seeds_genesis_with_source_and_birth(self):
        src = self.make()
        payload, is_error = server._call_routed(
            self.armory, "chain_put", {"vambrace": src, "name": "A"})
        self.assertFalse(is_error, repr(payload))
        emit = self.emit_path("mythos.json")
        payload, is_error = self.call({
            "action": "furnish", "vambrace": src, "root": "mythos",
            "emit_path": emit, "emit_format": "json"})
        self.assertFalse(is_error, repr(payload))

        payload, is_error = self.call(
            {"action": "acquire", "path": emit, "format": "json"})
        self.assertFalse(is_error, repr(payload))
        key = payload["key"]
        self.assertNotEqual(key, src)

        rows = self.genesis_rows(self.sidecar_path(key))
        self.assertEqual(len(rows), 1)
        kind, detail, history_id, created = rows[0]
        self.assertEqual(kind, "acquire")
        self.assertEqual(detail, emit)   # the mythos source path
        self.assertIsInstance(created, int)
        # the source's timeline is not imported: the birth event is
        # history_ordinal 1, self-key mirror row
        self.assertEqual(history_id, 1)
        conn = db.connect(self.live_path(key))
        try:
            self.assertEqual(
                [r["subject_uuid"] for r in conn.execute(
                    "SELECT s.uuid AS subject_uuid FROM history_refs r "
                    "JOIN uuids s ON s.uuid_ordinal = "
                    "r.subject_uuid_ordinal "
                    "WHERE r.history_ordinal = 1")],
                [key])
        finally:
            conn.close()


class Lifecycle(Base):
    """The sidecar travels as a unit with the main db: waylay moves
    both, recover restores both, dismantle request 3 deletes both.
    The armory scan stays structurally blind to the sidecar file."""

    def test_armory_scan_ignores_the_sidecar(self):
        key = self.make()
        payload, is_error = server._call_routed(
            self.armory, "chain_put", {"vambrace": key, "name": "A"})
        self.assertFalse(is_error, repr(payload))
        self.assertTrue(os.path.isfile(self.sidecar_path(key)))
        live, waylaid = armory.list_vambraces(self.armory)
        self.assertEqual(live, [key])
        self.assertEqual(waylaid, [])

    def test_waylay_moves_the_pair(self):
        key = self.make()
        payload, is_error = self.waylay(key)
        self.assertFalse(is_error, repr(payload))
        self.assertFalse(os.path.exists(self.live_path(key)))
        self.assertFalse(os.path.exists(self.sidecar_path(key)))
        self.assertTrue(os.path.isfile(
            os.path.join(self.armory, armory.WAYLAY_DIR, key + ".db")))
        self.assertTrue(os.path.isfile(self.waylay_sidecar(key)))
        # the genesis frame survives the move intact
        rows = self.genesis_rows(self.waylay_sidecar(key))
        self.assertEqual((rows[0][0], rows[0][1], rows[0][2]),
                         ("equip", None, 1))  # the birth event
        live, waylaid = armory.list_vambraces(self.armory)
        self.assertEqual(live, [])
        self.assertEqual(waylaid, [key])

    def test_recover_restores_the_pair(self):
        key = self.make()
        self.assertFalse(self.waylay(key)[1])
        payload, is_error = self.recover(key)
        self.assertFalse(is_error, repr(payload))
        self.assertTrue(os.path.isfile(self.live_path(key)))
        self.assertTrue(os.path.isfile(self.sidecar_path(key)))
        self.assertFalse(os.path.exists(self.waylay_sidecar(key)))
        rows = self.genesis_rows(self.sidecar_path(key))
        self.assertEqual((rows[0][0], rows[0][1], rows[0][2]),
                         ("equip", None, 1))  # the birth event
        live, waylaid = armory.list_vambraces(self.armory)
        self.assertEqual(live, [key])
        self.assertEqual(waylaid, [])

    def test_dismantle_request_three_deletes_the_pair(self):
        key = self.make(saga="The Forge")
        self.assertFalse(self.waylay(key)[1])
        for i in (1, 2, 3):
            payload, is_error = self.dismantle(key)
            self.assertFalse(is_error, repr(payload))
            self.assertEqual(payload["dismantled"], i == 3)
        self.assertFalse(os.path.exists(
            os.path.join(self.armory, armory.WAYLAY_DIR, key + ".db")))
        self.assertFalse(os.path.exists(self.waylay_sidecar(key)))
        ledger = armory.read_ledger(self.armory)[0]
        self.assertEqual(ledger["waylays"], {})
        self.assertEqual(ledger["sagas"], {})

    def test_waylay_without_sidecar_moves_only_the_main(self):
        key = self.make()
        os.remove(self.sidecar_path(key))  # pre-build waylay: none yet
        payload, is_error = self.waylay(key)
        self.assertFalse(is_error, repr(payload))
        self.assertTrue(os.path.isfile(
            os.path.join(self.armory, armory.WAYLAY_DIR, key + ".db")))
        self.assertFalse(os.path.exists(self.waylay_sidecar(key)))
        self.assertFalse(self.recover(key)[1])
        # back to life as a pre-build vambrace: the next open recreates it
        payload, is_error = server._call_routed(
            self.armory, "chain_put", {"vambrace": key, "name": "A"})
        self.assertFalse(is_error, repr(payload))
        self.assertTrue(os.path.isfile(self.sidecar_path(key)))
        self.assertEqual(self.genesis_rows(self.sidecar_path(key)), [])


class BladeMinting(Base):
    """SPEC 3.17 blade rows (visit 5, ruled 2026-12-07): each of the
    four blade ops claims ONE STAMPED history row; the payload (chain,
    blade, text, reordered) rides historical_blades, 1:1 with the
    claiming row. A no-op edit mints nothing; the twin
    (historical_blade_order) fires ONLY for genuine rebuilds."""

    def test_insert_mints_one_stamped_row_and_the_family_row(self):
        key = self.make()
        chain = self.w(key, "chain_put", name="A")["chain_id"]
        bid = self.w(key, "blade_insert", chain=chain, text="one")["blade"]["blade_id"]
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, bid)],
            [(bid, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP)])
        # the payload rides the family table (double anchor); the tail
        # append leaves reordered=0
        hid = self.rows_for(key, bid)[0][4]
        self.assertEqual(
            self.blade_family_rows(key, history_id=hid),
            [(hid, chain, bid, "one", 0)])
        self.assertEqual(self.blade_family_write_ids(key, history_id=hid),
                         [self.rows_for(key, bid)[0][5]])
        # the twin gates on genuine rebuilds: a tail append changes no
        # order -> ZERO twin rows
        self.assertEqual(self.order_snapshots(key), [])

    def test_edit_mints_stamped_rows_and_noop_mints_nothing(self):
        key = self.make()
        chain = self.w(key, "chain_put", name="A")["chain_id"]
        bid = self.w(key, "blade_insert", chain=chain, text="one")["blade"]["blade_id"]
        self.w(key, "blade_edit", blade_id=bid, text="two")
        # both rows stamped (visit 5): insert + the real text change;
        # the post-texts ride the family table (both reordered=0 --
        # neither edit touches the order)
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, bid)],
            [(bid, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP),
             (bid, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP)])
        self.assertEqual(
            self.blade_family_rows(key),
            [(self.rows_for(key, bid)[0][4], chain, bid, "one", 0),
             (self.rows_for(key, bid)[1][4], chain, bid, "two", 0)])
        before = self.rev_rows(self.sidecar_path(key))
        self.w(key, "blade_edit", blade_id=bid, text="two")  # no-op write
        self.assertEqual(self.rev_rows(self.sidecar_path(key)), before)

    def test_delete_mints_one_stamped_row_and_row_survives(self):
        key = self.make()
        chain = self.w(key, "chain_put", name="A")["chain_id"]
        bid = self.w(key, "blade_insert", chain=chain, text="one")["blade"]["blade_id"]
        self.w(key, "blade_delete", blade_id=bid)
        conn = db.connect(self.live_path(key))
        try:
            self.assertIsNone(conn.execute(
                "SELECT 1 FROM vBlades WHERE blade_id = ?", (bid,)).fetchone())
        finally:
            conn.close()
        # both rows stamped (visit 5): the forensic text no longer
        # rides the delete row -- the DYING text rides the family table
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, bid)],
            [(bid, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP),
             (bid, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP)])
        self.assertEqual(
            self.blade_family_rows(key),
            [(self.rows_for(key, bid)[0][4], chain, bid, "one", 0),
             (self.rows_for(key, bid)[1][4], chain, bid, "one", 0)])
        # the blade WAS at its chain's tail -> tail delete changes no
        # order -> ZERO twin rows
        self.assertEqual(self.order_snapshots(key), [])

    def test_move_mints_the_travel_row(self):
        key = self.make()
        a = self.w(key, "chain_put", name="A")["chain_id"]
        b = self.w(key, "chain_put", name="B")["chain_id"]
        bid = self.w(key, "blade_insert", chain=a, text="one")["blade"]["blade_id"]
        res = self.w(key, "blade_move", blade_id=bid, to_chain=b, index=0)
        # both rows stamped (visit 5): the travel's payload (DESTINATION
        # chain, blade, text, reordered) rides the family table. The
        # blade departed from its SOURCE TAIL and landed at index 0 of
        # the EMPTY destination -- tail->tail: no existing blade's slot
        # shifted, so ZERO twin rows (the source ends the verb EMPTY;
        # the emptying is visible in the main history)
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, bid)],
            [(bid, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP),
             (bid, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP)])
        rows = self.rows_for(key, bid)
        anchor = rows[1][4]
        self.assertEqual(
            self.blade_family_rows(key, history_id=anchor),
            [(anchor, b, bid, "one", 0)])
        self.assertEqual(self.blade_family_write_ids(key, history_id=anchor),
                         [res["write_id"]])
        self.assertEqual(self.order_snapshots(key), [])

    def test_same_chain_move_mints_the_o1_row(self):
        key = self.make()
        a = self.w(key, "chain_put", name="A")["chain_id"]
        b = self.w(key, "blade_insert", chain=a, text="one")["blade"]["blade_id"]
        c = self.w(key, "blade_insert", chain=a, text="two")["blade"]["blade_id"]
        res = self.w(key, "blade_move", blade_id=c, index=0)
        # same-chain reposition: ONE stamped row (the O1 shape's value
        # slots no longer ride the row; the family payload carries
        # reordered=1 -- every same-chain move is post-J1 a genuine
        # rebuild), the anchor for the touched chain's snapshot
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, c)],
            [(c, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP),
             (c, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP)])
        anchor = self.rows_for(key, c)[1][4]
        self.assertEqual(
            self.blade_family_rows(key, history_id=anchor),
            [(anchor, a, c, "two", 1)])
        self.assertEqual(self.blade_family_write_ids(key, history_id=anchor),
                         [res["write_id"]])
        self.assertEqual(
            self.order_snapshots(key, history_id=anchor),
            [(anchor, res["write_id"], a, c, 0),
             (anchor, res["write_id"], a, b, 1)])

    def test_same_chain_move_positionally_identical_is_true_noop(self):
        # 2026-12-01 ruling: a same-chain move to the blade's current
        # position changes no disk state -- ZERO history rows, ZERO
        # historical_blade_order rows, ZERO history_refs rows, and no
        # `updated` bump on the blade or the chain header. The write_id
        # is minted-but-unrecorded and still returned (the zero-event
        # shape of the no-op chain_put / identical-text blade_edit).
        key = self.make()
        a = self.w(key, "chain_put", name="A")["chain_id"]
        b = self.w(key, "blade_insert", chain=a, text="one")["blade"]["blade_id"]
        c = self.w(key, "blade_insert", chain=a, text="two")["blade"]["blade_id"]
        conn = db.connect(self.live_path(key))
        try:
            blade_updated = conn.execute(
                "SELECT updated FROM vBlades WHERE blade_id = ?",
                (c,)).fetchone()[0]
            header_updated = conn.execute(
                "SELECT updated FROM vChains WHERE chain_id = ?",
                (a,)).fetchone()[0]
            refs = conn.execute(
                "SELECT COUNT(*) FROM history_refs").fetchone()[0]
        finally:
            conn.close()
        hconn = db.connect(self.sidecar_path(key))
        try:
            hbo = hconn.execute(
                "SELECT COUNT(*) FROM historical_blade_order").fetchone()[0]
        finally:
            hconn.close()
        before = self.rev_rows(self.sidecar_path(key))

        # explicit index == the current index (c is at 1)
        res = self.w(key, "blade_move", blade_id=c, index=1)
        self.assertEqual(
            res["blade"], {"blade_id": c, "pos": 1, "text": "two", "chain_id": a})
        self.assertIn("write_id", res)
        # omitted index == end: c is already at the end
        res = self.w(key, "blade_move", blade_id=c, to_chain=a)
        self.assertEqual(
            res["blade"], {"blade_id": c, "pos": 1, "text": "two", "chain_id": a})
        self.assertIn("write_id", res)

        # zero rows everywhere
        self.assertEqual(self.rev_rows(self.sidecar_path(key)), before)
        conn = db.connect(self.live_path(key))
        try:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM history_refs").fetchone()[0], refs)
            self.assertEqual(conn.execute(
                "SELECT updated FROM vBlades WHERE blade_id = ?",
                (c,)).fetchone()[0], blade_updated)
            self.assertEqual(conn.execute(
                "SELECT updated FROM vChains WHERE chain_id = ?",
                (a,)).fetchone()[0], header_updated)
        finally:
            conn.close()
        hconn = db.connect(self.sidecar_path(key))
        try:
            self.assertEqual(hconn.execute(
                "SELECT COUNT(*) FROM historical_blade_order").fetchone()[0],
                hbo)
        finally:
            hconn.close()


class ChainMinting(Base):
    """SPEC 3.17 chain-header rows + the intention ride-alongs: the
    chain_put primary is STAMPED (visit 4; put/delete confirmed) -- its
    post-put name rides historical_chains; the
    supplied intentions mint ride-alongs under their own uuids (a fresh
    entity -> `intention / put`; a refining-variable-only change -> one
    O1 event on the entity; each newly mapped membership -> an
    `intention / attach` ride-along, the hook, ruled 2026-12-06); split
    mints the ride-along puts + attach ride-alongs + the driver; merge
    mints the driver only (the fold's header claims the verb, ruling
    2026-12-01 22:21); delete mints ONE stamped row (op + uuid only;
    ZERO family rows -- the visit-2 precedent) that survives the
    entity (the forensic surface)."""

    def test_creation_mints_name_and_each_intention(self):
        key = self.make()
        res = self.w(key, "chain_put", name="A",
                     intentions=[{"name": "alpha"},
                                 {"name": "beta", "no_autolink": 1}])
        # the ride-along entity mints AND the attach ride-alongs (the map
        # inserts, the hook, ruled 2026-12-06) live under the INTENTIONS'
        # uuids, so the chain's own rows are just the primary header row
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, res["chain_id"])],
            [(res["chain_id"], CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP)])
        # the post-put name rides the family table (double anchor)
        self.assertEqual(
            [r[1] for r in self.chain_header_family_rows(key)], ["A"])
        self.assertEqual(
            self.chain_header_family_write_ids(key), [res["write_id"]])

    def test_rename_mints_name_change(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        self.w(key, "chain_put", chain_id=cid, name="B")
        # both rows stamped (visit 4): the birth AND the rename's
        # post-image; the names ride the family table
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, cid)],
            [(cid, CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP),
             (cid, CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP)])
        self.assertEqual(
            [r[1] for r in self.chain_header_family_rows(key)],
            ["A", "B"])

    def test_membership_add_and_remove(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A",
                     intentions=[{"name": "alpha"}, {"name": "beta"}])["chain_id"]
        self.w(key, "chain_put", chain_id=cid, intentions=[{"name": "gamma"}])
        self.w(key, "intention", action="detach", name="alpha", chain=cid)
        # the map add is a ride-along: each newly mapped membership
        # claims an `intention / attach` row UNDER THE INTENTION (the
        # hook, 2026-12-06); the header birth claims a row under the
        # CHAIN; the detach claims its membership-event row UNDER THE
        # INTENTION (the subject, ruling 2026-12-06) -- the intention
        # rows stamped by the visit-3 spin-out (the chain endpoint
        # rides the map table); the CHAIN row stamped by visit 4
        conn = db.connect(self.live_path(key))
        try:
            sid = conn.execute(
                "SELECT intention_id FROM vIntentions WHERE intention_name = 'alpha'"
            ).fetchone()["intention_id"]
        finally:
            conn.close()
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, cid)],
            [(cid, CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP)])
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, sid)],
            [(sid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"),
             (sid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"),
             (sid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]")])   # the attach ride-along + the detach; beta unchanged

    def test_no_autolink_change_mints_the_entity_o1_row(self):
        # a no_autolink-only change adds no membership (add-only): the
        # CHAIN mints nothing AND the re-issued attach is a no-op (the
        # map already exists -- the same guard as everywhere), but the
        # modified entity row (refining-variable-only) claims exactly
        # ONE event, O1 shape (identity field, old == new) with the
        # family op `intention / put` -- all three rows under sid carry
        # the visit-3 stamp (the payloads ride historical_intentions)
        key = self.make()
        cid = self.w(key, "chain_put", name="A",
                     intentions=[{"name": "alpha"}])["chain_id"]
        conn = db.connect(self.live_path(key))
        try:
            sid = conn.execute(
                "SELECT intention_id FROM vIntentions WHERE intention_name = 'alpha'"
            ).fetchone()["intention_id"]
        finally:
            conn.close()
        before = self.rows_for(key, cid)
        self.w(key, "chain_put", chain_id=cid,
               intentions=[{"name": "alpha", "no_autolink": 1}])
        self.assertEqual(self.rows_for(key, cid), before)
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, sid)],
            [(sid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"),
             (sid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]"),
             (sid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        conn = db.connect(self.live_path(key))
        try:
            self.assertEqual(conn.execute(
                "SELECT no_autolink FROM vIntentions WHERE intention_id = ?",
                (sid,)).fetchone()["no_autolink"], 1)
        finally:
            conn.close()

    def test_split_mints_the_four_phase_shape(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        b1 = self.w(key, "blade_insert", chain=cid, text="one")["blade"]["blade_id"]
        b2 = self.w(key, "blade_insert", chain=cid, text="two")["blade"]["blade_id"]
        res = self.w(key, "chain_split", source=cid, name="B",
                     blades=[b1], intentions=[{"name": "alpha"}])
        nid = res["new"]["chain_id"]
        conn = db.connect(self.live_path(key))
        try:
            sid = conn.execute(
                "SELECT intention_id FROM vIntentions WHERE intention_name = 'alpha'"
            ).fetchone()["intention_id"]
        finally:
            conn.close()
        # the ride-along: the supplied intention entity ONLY (family
        # `intention / put`) under the intention's own uuid. The map
        # phase is INTRINSIC (user ruling 2026-12-06: the split's
        # membership duplication is verb-inherent, like chain_merge's
        # map union -- disk-only, NO attach rows). The new chain's
        # header birth mints NO history row (unclaimed), but its name
        # rides the chain-header family table on the driver's
        # history_ordinal (user ruling 2026-12-07: a standard header, no
        # specialized table); the map inserts, the travel, and the
        # traveler autolinks are disk-only consequences (ruled
        # 2026-12-02: one verb = one history_id; everything inherent to
        # the split mints no row).
        self.assertEqual([r[:4] for r in self.rows_for(key, sid)],
                         [(sid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]")])
        self.assertEqual([r[:4] for r in self.rows_for(key, nid)], [])
        self.assertEqual([r[:4] for r in self.rows_for(key, cid)],
                         [(cid, CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP),
                          (cid, SPLIT_STAMP, SPLIT_STAMP, SPLIT_STAMP)])
        # the split's blade travels are disk-only (bypass the blade
        # family table -- the split twin stays as-is); the blades'
        # earlier insert rows stand stamped (visit 5)
        self.assertEqual([r[:4] for r in self.rows_for(key, b1)],
                         [(b1, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP)])
        self.assertEqual([r[:4] for r in self.rows_for(key, b2)],
                         [(b2, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP)])
        # the write's ops: the ride-along `intention / put` and the
        # `chain / split` driver (the family-op rows are gone, ruled
        # 2026-12-02; the split's map phase is intrinsic -- NO attach
        # rows, ruled 2026-12-06)
        self.assertEqual([r[:4] for r in self.rows_for(key, nid)], [])
        # the traveler claims NO blade / move row (the travel is
        # disk-only; the filter is op-based -- the visit-5 stamp
        # degenerated the value slots)
        self.assertEqual(
            [(r[0], r[7]) for r in self.rows_for(key, b1)
             if r[7] == "blade / move"],
            [])
        # the snapshot: anchored on the DRIVER row, both touched chains'
        # complete post-verb slot lists (the source lost b1, the new
        # chain holds it)
        # the driver is identified by its OP: the stamp degenerated the
        # value slots, so field no longer distinguishes it from the birth
        driver = [r for r in self.rows_for(key, cid)
                  if r[7] == "chain / split"][0]
        self.assertEqual(
            self.order_snapshots(key, history_id=driver[4]),
            [(driver[4], res["write_id"], cid, b2, 0),
             (driver[4], res["write_id"], nid, b1, 0)])
        # the family payload (user ruling 2026-12-07): the new chain's
        # name rides historical_chains on the DRIVER's
        # history_ordinal (the double anchor's write_id included) -- a
        # standard header birth, no specialized table
        self.assertEqual(
            self.chain_header_family_rows(key, history_id=driver[4]),
            [(driver[4], "B")])
        self.assertEqual(
            self.chain_header_family_write_ids(key, history_id=driver[4]),
            [res["write_id"]])

    def test_split_mints_no_rows_for_inherited_memberships(self):
        # 2026-12-01 ruling (inheritance + additions) fixed the map
        # SHAPE; user ruling 2026-12-06 settled the CLAIM: the split's
        # intention attaches are INTRINSIC (the membership duplication
        # is verb-inherent, like chain_merge's map union -- disk-only,
        # NO attach rows). The new chain claims no rows of its own; the
        # write's rows are the ride-along puts and the driver.
        key = self.make()
        cid = self.w(key, "chain_put", name="A",
                     intentions=[{"name": "fruit"}])["chain_id"]
        b1 = self.w(key, "blade_insert", chain=cid, text="one")["blade"]["blade_id"]
        res = self.w(key, "chain_split", source=cid, name="B",
                     blades=[b1], intentions=[{"name": "alpha"}])
        nid = res["new"]["chain_id"]
        sid = self.w(key, "intention", action="put", name="alpha")["intention_id"]
        # the new chain claims nothing of its own
        self.assertEqual([r[:4] for r in self.rows_for(key, nid)], [])
        # the ride-alongs live under the intention's own uuid -- the
        # entity put ONLY (the map inserts mint nothing)
        self.assertEqual([r[:4] for r in self.rows_for(key, sid)],
                         [(sid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
                           "[PHASE 2][COMPLETE]")])
        # the source keeps its membership untouched: its own rows are the
        # header birth plus the split's driver row (the map inserts are
        # disk-only -- intrinsic, ruled 2026-12-06)
        self.assertEqual([r[:4] for r in self.rows_for(key, cid)],
                         [(cid, CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP),
                          (cid, SPLIT_STAMP, SPLIT_STAMP, SPLIT_STAMP)])

    def test_split_mints_own_intention_name_refs(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        b1 = self.w(key, "blade_insert", chain=cid, text="the one opens")["blade"]["blade_id"]
        b2 = self.w(key, "blade_insert", chain=cid, text="nothing here")["blade"]["blade_id"]
        res = self.w(key, "chain_split", source=cid, name="B",
                     blades=[b1, b2],
                     intentions=[{"name": "One"},
                                 {"name": "Flagged", "no_autolink": 1}])
        conn = db.connect(self.live_path(key))
        try:
            sid = conn.execute(
                "SELECT intention_id FROM vIntentions WHERE intention_name = 'One'"
            ).fetchone()["intention_id"]
        finally:
            conn.close()
        # the traveling blade whose text exactly matches a SUPPLIED split
        # intention (word-boundary exact; no_autolink excluded; only the
        # split's OWN intentions) gets the name-ref on DISK -- but NO
        # history rows (the autolink consequence, ruled 2026-12-02):
        # each blade's row set is exactly its ONE stamped insert row
        # (the field-based name-ref filter degenerated with the visit-5
        # stamp -- the exact row-set pin carries the intent)
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, b1)],
            [(b1, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP)])
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, b2)],
            [(b2, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP)])
        conn = db.connect(self.live_path(key))
        try:
            self.assertEqual(
                [(r["src_uuid"], r["dst_uuid"]) for r in conn.execute(
                    "SELECT src_uuid, dst_uuid FROM vReblades "
                    "WHERE reblade_kind = 'name-ref'")],
                [(b1, sid)])
        finally:
            conn.close()

    def test_merge_mints_only_the_driver(self):
        key = self.make()
        va = self.w(key, "chain_put", name="A")["chain_id"]
        vb = self.w(key, "chain_put", name="B")["chain_id"]
        b = self.w(key, "blade_insert", chain=vb, text="one")["blade"]["blade_id"]
        res = self.w(key, "chain_merge", into=va, fold=vb)
        # The driver mints FIRST and CLAIMS the dissolved header (ruling
        # 2026-12-01 22:21: the header death IS the chain_merge -- the
        # replay unit is the verb, so the record carries the verb's
        # identity + both parameters). Everything else in the merge --
        # blade travels, map union, reblade retargets -- is disk-only,
        # re-derived on replay (ruled 2026-12-02). The value slots carry
        # the in-process stamp (the visit opened 2026-12-06: the
        # placeholder field + the fold->survivor value no longer ride
        # the row); the driver is identified by its OP.
        self.assertEqual([r[:4] for r in self.rows_for(key, vb)],
                         [(vb, CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP),
                          (vb, MERGE_STAMP, MERGE_STAMP, MERGE_STAMP)])
        self.assertEqual([r[7] for r in self.rows_for(key, vb)
                          if r[7] == "chain / merge"], ["chain / merge"])
        self.assertEqual([r[:4] for r in self.rows_for(key, va)],
                         [(va, CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP)])
        # the fold's blade claims no merge row (the travels are
        # disk-only); its earlier insert row stands stamped (visit 5)
        self.assertEqual([r[:4] for r in self.rows_for(key, b)],
                         [(b, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP)])
        # MERGE TWIN-EXEMPT (user ruling 2026-12-07): the append is
        # intrinsic -- the replay unit is the verb itself (a full
        # automatic append deterministic from into/fold), so the merge
        # writes NO historical_blade_order rows under its driver (this
        # supersedes the as-is did_ids-conditional survivor snapshot)
        driver = [r for r in self.rows_for(key, vb)
                  if r[7] == "chain / merge"][0]
        self.assertEqual(
            self.order_snapshots(key, history_id=driver[4]), [])
        # FAMILY PAYLOAD (field-sweep gap-fix, user ruling 2026-12-18,
        # option A): the driver remains the merge's ONLY history row,
        # but the `into` parameter (the survivor's uuid -- the
        # pre-stamp value-slot carrier died with the COMPLETE flip;
        # the merge is twin-exempt; the ruling-order twin fires only
        # on a relink change) rides historical_chain_merges, keyed on
        # the driver's history_ordinal and double-anchored on the request's
        # write_id. The subject (the fold) rides the anchor row's uuid
        # -- never repeated. No history_refs mirror (family-table
        # precedent: outside the full-bijection subject set).
        self.assertEqual(
            self.merge_family_rows(key, history_id=driver[4]),
            [(driver[4], res["write_id"], va)])
        # exactly ONE family row for the whole vambrace's single merge
        self.assertEqual(len(self.merge_family_rows(key)), 1)

    def test_delete_mints_one_stamped_event(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        b1 = self.w(key, "blade_insert", chain=cid, text="one")["blade"]["blade_id"]
        b2 = self.w(key, "blade_insert", chain=cid, text="two")["blade"]["blade_id"]
        self.w(key, "chain_delete", chain_id=cid)
        # forensic surface: read the sidecar AFTER the deletion — the
        # row survives the entity (it never cascades). SUBJECT ROW ONLY
        # (ruling 2026-12-01 18:11, "cascades ride on the verb"): the
        # deleted blades claim no rows -- modified-but-unclaimed,
        # re-derived on replay from verb + subject + state. The chain's
        # two rows: the birth and the delete, BOTH stamped COMPLETE
        # (visit 4, rows 5/6 confirmed); delete mints ZERO family
        # rows (the visit-2 precedent #5 -- replay re-fires the delete
        # by uuid).
        self.assertEqual([r[:4] for r in self.rows_for(key, cid)],
                         [(cid, CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP),
                          (cid, CHAIN_DELETE_STAMP, CHAIN_DELETE_STAMP,
                           CHAIN_DELETE_STAMP)])
        self.assertEqual(
            [r[1] for r in self.chain_header_family_rows(key)],
            ["A"])  # the birth's row only; delete adds none
        # the cascade-deleted blades claim NO rows (cascades ride on
        # the verb); their earlier insert rows stand stamped (visit 5)
        self.assertEqual([r[:4] for r in self.rows_for(key, b1)],
                         [(b1, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP)])
        self.assertEqual([r[:4] for r in self.rows_for(key, b2)],
                         [(b2, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP)])
        conn = db.connect(self.live_path(key))
        try:
            self.assertIsNone(conn.execute(
                "SELECT 1 FROM vChains WHERE chain_id = ?", (cid,)).fetchone())
            self.assertIsNone(conn.execute(
                "SELECT 1 FROM vBlades WHERE blade_id = ?", (b1,)).fetchone())
        finally:
            conn.close()


class IntentionMoveMinting(Base):
    """intention / move rows (ruled 2026-12-06): ONE stamped
    `intention / move` row per moved chain, SUBJECT = the SOURCE
    intention (the two non-subject endpoints -- the mover chain_id + the
    destination to_intention_id -- ride historical_intention_moves; the
    family rows mint no history_refs mirror of their own, the anchor
    row's subject mirror is the 1:1 invariant). A fresh to_intention
    NAME mints as an `intention / put` ride-along emitted BEFORE the
    move rows (a reference is never emitted before its referent), its
    family payload riding historical_intentions. A true no-op
    (to == from) mints nothing."""

    def moves(self, key):
        """The sidecar's historical_intention_moves rows as
        (history_ordinal, write_id, chain_id, to_intention_id) in rowid order."""
        conn = db.connect(self.sidecar_path(key))
        try:
            # walk-2 op 4: ordinal storage + registry JOIN-RENDER of the
            # uuid string under the write_id slot (the twin precedent).
            return [tuple(r) for r in conn.execute(
                "SELECT m.history_ordinal, u.uuid, c.uuid AS chain_id, "
                "d.uuid AS to_intention_id "
                "FROM historical_intention_moves m "
                "JOIN historical_uuids u "
                "ON u.uuid_ordinal = m.write_uuid_ordinal "
                "JOIN historical_uuids c "
                "ON c.uuid_ordinal = m.chain_uuid_ordinal "
                "JOIN historical_uuids d "
                "ON d.uuid_ordinal = m.to_intention_uuid_ordinal "
                "ORDER BY m.rowid")]
        finally:
            conn.close()

    def test_single_move_row_family_and_double_anchor(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A",
                     intentions=[{"name": "alpha"}])["chain_id"]
        mid = self.w(key, "intention", action="put", name="mint")["intention_id"]
        conn = db.connect(self.live_path(key))
        try:
            sid = conn.execute(
                "SELECT intention_id FROM vIntentions WHERE intention_name = 'alpha'"
            ).fetchone()["intention_id"]
        finally:
            conn.close()
        res = self.w(key, "intention", action="move", name="alpha",
                     chain=cid, to_intention="mint")
        self.assertEqual(res["moved"], 1)
        # the move row: subject = the SOURCE intention, stamped (the
        # visit-3 family carries the stamp in the value slots)
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, sid)
             if r[7] == "intention / move"],
            [(sid, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]")])
        # the family row: the mover + the destination, double-anchored
        # on the claiming row's history_ordinal + the request's write_id
        move_row = [r for r in self.rows_for(key, sid)
                    if r[7] == "intention / move"][0]
        self.assertEqual(
            self.moves(key),
            [(move_row[4], res["write_id"], cid, mid)])

    def test_fresh_destination_put_ride_along_precedes_move(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A",
                     intentions=[{"name": "alpha"}])["chain_id"]
        res = self.w(key, "intention", action="move", name="alpha",
                     chain=cid, to_intention="fresh")
        self.assertEqual(res["moved"], 1)
        conn = db.connect(self.live_path(key))
        try:
            ids = dict(conn.execute(
                "SELECT intention_name, intention_id FROM vIntentions").fetchall())
        finally:
            conn.close()
        sid, fid = ids["alpha"], ids["fresh"]
        rows = self.rev_rows(self.sidecar_path(key))
        put = [r for r in rows if r[0] == fid]
        move = [r for r in rows if r[0] == sid
                and r[7] == "intention / move"]
        self.assertEqual(len(put), 1)
        self.assertEqual(len(move), 1)
        # emission order: the put ride-along (LOWER history_ordinal)
        # precedes the move row; the write spans both (write_rank_ordinal 1, 2)
        self.assertEqual(put[0][7], "intention / put")
        self.assertLess(put[0][4], move[0][4])
        refs = [r for r in rows if r[5] == res["write_id"]]
        self.assertEqual([r[6] for r in refs], [1, 2])
        # the family split: the put's payload rides
        # historical_intentions, the move's endpoints ride
        # historical_intention_moves
        conn = db.connect(self.sidecar_path(key))
        try:
            # read through vHistorical_intentions (the `v<Table>` view
            # convention, user ruling 2026-12-19; the blade-pass
            # precedent): the view denormalizes the name ordinal back
            # to the freeform register's TEXT value
            fam = [tuple(r) for r in conn.execute(
                "SELECT history_ordinal, intention_name, no_autolink FROM "
                "vHistorical_intentions WHERE history_ordinal = ?",
                (put[0][4],))]
        finally:
            conn.close()
        self.assertEqual(fam, [(put[0][4], "fresh", 0)])
        self.assertEqual(
            self.moves(key),
            [(move[0][4], res["write_id"], cid, fid)])

    def test_batch_move_spans_write_index_under_one_write_id(self):
        key = self.make()
        a = self.w(key, "chain_put", name="A",
                   intentions=[{"name": "alpha"}])["chain_id"]
        b = self.w(key, "chain_put", name="B",
                   intentions=[{"name": "alpha"}])["chain_id"]
        mid = self.w(key, "intention", action="put", name="mint")["intention_id"]
        res = self.w(key, "intention", action="move", name="alpha",
                     chain=[a, b], to_intention="mint")
        self.assertEqual(res["moved"], 2)
        conn = db.connect(self.live_path(key))
        try:
            sid = conn.execute(
                "SELECT intention_id FROM vIntentions WHERE intention_name = 'alpha'"
            ).fetchone()["intention_id"]
        finally:
            conn.close()
        rows = self.moves(key)
        self.assertEqual({r[2] for r in rows}, {a, b})
        self.assertTrue(all(r[3] == mid for r in rows))
        self.assertEqual({r[1] for r in rows}, {res["write_id"]})
        refs = [r for r in self.rev_rows(self.sidecar_path(key))
                if r[5] == res["write_id"]]
        self.assertEqual(sorted(r[6] for r in refs), [1, 2])
        self.assertEqual({r[0] for r in refs}, {sid})

    def test_to_eq_from_mints_nothing(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A",
                     intentions=[{"name": "alpha"}])["chain_id"]
        before = self.rev_rows(self.sidecar_path(key))
        res = self.w(key, "intention", action="move", name="alpha",
                     chain=cid, to_intention="alpha")
        self.assertEqual(res["moved"], 0)
        # a true no-op: zero events, no family rows
        self.assertEqual(self.rev_rows(self.sidecar_path(key)), before)
        self.assertEqual(self.moves(key), [])


class OpenItemMinting(Base):
    """SPEC 3.17 open_item rows (per-row grain): a modified open_items
    row mints exactly ONE event, whatever the optional fields carry.
    Phase 2 visit 2 (ruled 2026-12-05): the put's value slots carry
    the spin-out stamp -- the payload lives in the sidecar's
    historical_open_items, one row per claiming put (the complete
    post-put image of the row's ten content columns, 1:1 with the
    main row's history_ordinal); a no-op put: nothing; a
    delete: one STAMPED row (the delete token joins the
    family's stamping lifecycle, ruled 2026-12-05; no family
    rows). The full 2^10 optional-field
    permutation (incl. the family-row counts) is covered in
    tests/test_open_item.py::RowGrainPermutation."""

    def test_creation_mints_exactly_one_row_event(self):
        key = self.make()
        res = self.w_args(key, "open_item", {
            "action": "put", "name": "buy milk", "state": "shelved",
            "text": "do it", "current": 1, "pending": 2, "total": 3,
            "next": "a", "last": "b", "due": "2026-12-01",
            "priority": "low"})
        oid = res["open_item_id"]
        # row grain: a mint is ONE modified row -> exactly ONE event,
        # whatever the optional fields carry -- Phase 2 visit 2: the
        # value slots carry the spin-out stamp (the wide-snapshot
        # payload lives in historical_open_items)
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, oid)],
            [(oid, "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]")])

    def test_creation_with_default_state_mints_only_the_name_row(self):
        key = self.make()
        oid = self.w(key, "open_item", action="put", name="A")["open_item_id"]
        # the state default applies on the row; the put's value slots
        # carry the Phase 2 spin-out stamp
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, oid)],
            [(oid, "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]")])

    def test_rename_state_and_text_changes(self):
        key = self.make()
        oid = self.w(key, "open_item", action="put", name="A")["open_item_id"]
        self.w(key, "open_item", action="put", open_item_id=oid, name="B",
               state="shelved", text="t")
        # the rename + field changes are ONE row event -- the value
        # slots carry the Phase 2 spin-out stamp
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, oid)],
            [(oid, "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]"),
             (oid, "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]")])

    def test_update_mints_one_row_event_whatever_the_columns(self):
        key = self.make()
        oid = self.w(key, "open_item", action="put", name="A",
                     current=1, total=2)["open_item_id"]
        self.w_args(key, "open_item",
                    {"action": "put", "open_item_id": oid, "current": 2, "next": "x"})
        # a non-rename update is ONE row event -- the value slots
        # carry the Phase 2 spin-out stamp (the wide-snapshot
        # payload lives in historical_open_items)
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, oid)],
            [(oid, "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]"),
             (oid, "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]")])

    def test_clearing_fields_mints_the_row_event(self):
        key = self.make()
        oid = self.w(key, "open_item", action="put", name="A",
                     text="t", current=1)["open_item_id"]
        self.w(key, "open_item", action="put", open_item_id=oid,
               text=None, current=None)
        # clearing is a row modification: ONE row event -- the value
        # slots carry the Phase 2 spin-out stamp (the wide-snapshot
        # payload, NULLs as stored, lives in
        # historical_open_items)
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, oid)],
            [(oid, "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]"),
             (oid, "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]")])

    def test_delete_mints_one_stamped_event(self):
        key = self.make()
        oid = self.w(key, "open_item", action="put", name="A",
                     state="shelved", text="t", current=5)["open_item_id"]
        self.w(key, "open_item", action="delete", open_item_id=oid)
        # the deleted row is ONE event -- STAMPED like the mint's put
        # (the delete token joins the family's stamping lifecycle,
        # ruled 2026-12-05; no family rows)
        self.assertEqual(
            [r[:4] for r in self.rows_for(key, oid)],
            [(oid, "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]"),
             (oid, "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]")])


class NeverMints(Base):
    """SPEC 3.17: failed writes mint nothing (history records what
    LANDED — the rolled-back rows never appear), and the deflected_write
    clear verb is machine bookkeeping (no timeline rows). Reblades are
    FIRST-CLASS events (kind IS the field; visit 6 spun the payload out):
    add mints ONE stamped row under the src + ONE historical_reblades
    family row (kind, dst, the note); remove mints the stamped row +
    the family row (kind, dst, note NULL -- ruled 2026-12-09)."""

    def test_reblade_put_and_remove_mint_the_src_kind_rows(self):
        key = self.make()
        a = self.w(key, "chain_put", name="A")["chain_id"]
        b = self.w(key, "chain_put", name="B")["chain_id"]
        self.w(key, "reblade_put", src=a, dst=b, kind="see", note="n")
        self.w(key, "reblade_delete", src=a, dst=b, kind="see")
        after = self.rev_rows(self.sidecar_path(key))
        # the birth frame + the two stamped chain rows (visit 4) +
        # the reblade pair,
        # in emission order (the kind + dst + note ride the family
        # table; the row carries op + uuid only)
        self.assertEqual(
            [r[:4] for r in after],
            [(key, "[PHASE 2][COMPLETE]", "[PHASE 2][COMPLETE]",
              "[PHASE 2][COMPLETE]"),
             (a, CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP),
             (b, CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP),
             (a, REBLADE_STAMP, REBLADE_STAMP, REBLADE_STAMP),
             (a, REBLADE_STAMP, REBLADE_STAMP, REBLADE_STAMP)])
        # the family rows (visit 6): the kind + dst + the note ride
        # historical_reblades; remove's note is NULL (ruled
        # 2026-12-09 -- replay doesn't care)
        add_hid, rem_hid = after[3][4], after[4][4]
        self.assertEqual(
            self.reblade_family_rows(key, history_id=add_hid),
            [(add_hid, "see", b, "n")])
        self.assertEqual(
            self.reblade_family_rows(key, history_id=rem_hid),
            [(rem_hid, "see", b, None)])

    def test_failed_batch_mints_no_new_rows(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        bid = self.w(key, "blade_insert", chain=cid, text="one")["blade"]["blade_id"]
        before = self.rev_rows(self.sidecar_path(key))
        # the first op would mint a row; the second fails (duplicate
        # name) and the WHOLE transaction — revision rows included —
        # rolls back. (The deflected cache row is existing behavior.)
        payload, is_error = server._call_routed(self.armory, "batch", {
            "vambrace": key, "ops": [
                {"op": "blade_insert", "args": {"chain": cid, "text": "two"}},
                {"op": "chain_split",
                 "args": {"source": cid, "name": "A", "blades": [bid]}},
            ]})
        self.assertTrue(is_error, repr(payload))
        self.assertEqual(self.rev_rows(self.sidecar_path(key)), before)

    def test_deflected_write_clear_mints_nothing(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        before = self.rev_rows(self.sidecar_path(key))
        payload, is_error = server._call_routed(self.armory, "chain_split", {
            "vambrace": key, "source": cid, "name": "A", "blades": []})
        self.assertTrue(is_error, repr(payload))
        conn = db.connect(self.live_path(key))
        try:
            dw_id = conn.execute(
                "SELECT deflected_write_ordinal FROM deflected_writes WHERE state = 'pending'"
            ).fetchone()["deflected_write_ordinal"]
        finally:
            conn.close()
        self.assertIsNotNone(dw_id)
        self.w(key, "deflected_write", action="clear", id=dw_id)
        self.assertEqual(self.rev_rows(self.sidecar_path(key)), before)


class BatchMinting(Base):
    """SPEC 3.17 batch events: per-op rows exactly as the standalone
    ops, ALL sharing the batch's single write_id (each row's op is the
    op's own verb); all rows of one write share the write's single
    created (one spanning tx, one now)."""

    def _assert_rows_share_the_write_created(self, key, rows):
        """All rows of one write share the write's single created (one
        spanning tx, one now): the row's created == its write_id's
        created."""
        by_write = {}
        for r in rows:
            by_write.setdefault(r[5], set()).add(r[8])
        for write_id, createds in by_write.items():
            self.assertEqual(len(createds), 1, (write_id, createds))

    def test_revision_rows_share_the_write_created(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        self.w(key, "blade_insert", chain=cid, text="one")
        self._assert_rows_share_the_write_created(
            key, self.rev_rows(self.sidecar_path(key)))

    def test_batch_rows_share_the_single_write_id(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        bid = self.w(key, "blade_insert", chain=cid, text="one")["blade"]["blade_id"]
        res = self.w(key, "batch", ops=[
            {"op": "blade_insert", "args": {"chain": cid, "text": "two"}},
            {"op": "blade_edit", "args": {"blade_id": bid, "text": "three"}},
            {"op": "chain_put", "args": {"chain_id": cid, "name": "B"}},
        ])
        write_id = res["write_id"]
        # one write_id per request: every per-op result carries it
        self.assertTrue(all(o["write_id"] == write_id for o in res["ops"]))
        b2 = res["ops"][0]["blade"]["blade_id"]
        rows = [r for r in self.rev_rows(self.sidecar_path(key))
                if r[5] == write_id]
        # the blade rows stamped (visit 5: the payloads ride
        # historical_blades); the chain row stamped (visit 4)
        self.assertEqual(sorted(r[:4] for r in rows), sorted([
            (b2, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP),
            (bid, BLADE_STAMP, BLADE_STAMP, BLADE_STAMP),
            (cid, CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP),
        ]))
        # every row of the batch carries the batch's one write_id, with
        # write_rank_ordinal 1..3 in dispatch order, and each op's own recorded
        # token as the event's op (not the literal "batch")
        self.assertTrue(all(r[5] == write_id for r in rows))
        self.assertEqual(sorted(r[6] for r in rows), [1, 2, 3])
        self.assertEqual(sorted(r[7] for r in rows),
                         sorted(["blade / insert", "blade / edit", "chain / put"]))
        self._assert_rows_share_the_write_created(key, rows)


class HistoryResponse(Base):
    """P5: the routed `history` response -- the exact
    {genesis, history, trace} shape (SPEC 3.17 response shape):
    self-describing history rows (no join, no body), the trace
    deepened with each request's rows, the window-honest count
    branch, and the emit branch."""

    def test_response_shape_and_genesis_frame(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        payload, is_error = self.r(key, "history", id=cid)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(sorted(payload), ["genesis", "history", "trace"])
        frames = payload["genesis"]
        self.assertEqual(len(frames), 1)
        self.assertEqual(sorted(frames[0]),
                         ["created", "detail", "history_id", "kind"])
        self.assertEqual(frames[0]["kind"], "equip")
        self.assertIsNone(frames[0]["detail"])
        self.assertEqual(frames[0]["history_id"], 1)  # the birth event
        self.assertRegex(frames[0]["created"], ISO_RE)

    def test_history_rows_are_self_describing(self):
        key = self.make()
        first = self.w(key, "chain_put", name="A")
        cid = first["chain_id"]
        second = self.w(key, "chain_put", chain_id=cid, name="B")
        payload, is_error = self.r(key, "history", id=cid)
        self.assertFalse(is_error, repr(payload))
        rows = payload["history"]
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(sorted(row),
                             ["created", "field", "history_id", "new",
                              "old", "op", "write_id", "write_index"])
            self.assertRegex(row["created"], ISO_RE)
        newest, oldest = rows
        # op = the write's op carried on the row; no join, no body
        self.assertEqual(
            (newest["field"], newest["old"], newest["new"],
             newest["op"], newest["write_id"], newest["write_index"],
             newest["history_id"]),
            (CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP,
             "chain / put", second["write_id"], 1, 3))
        self.assertEqual(
            (oldest["field"], oldest["old"], oldest["new"],
             oldest["op"], oldest["write_id"], oldest["write_index"],
             oldest["history_id"]),
            (CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP,
             "chain / put", first["write_id"], 1, 2))

    def test_history_newest_first_and_limit_governs_the_page_only(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        self.w(key, "chain_put", chain_id=cid, name="B")
        self.w(key, "chain_put", chain_id=cid, name="C")
        payload, is_error = self.r(key, "history", id=cid)
        self.assertFalse(is_error, repr(payload))
        # the rows are stamped (visit 4) and read identically -- the
        # ordering pin moves to the emission history_id (newest first)
        self.assertEqual(
            [r["history_id"] for r in payload["history"]], [4, 3, 2])
        payload, is_error = self.r(key, "history", id=cid, limit=2)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(
            [r["history_id"] for r in payload["history"]], [4, 3])
        # the sidecar still holds all 3 rows for the entity — the limit
        # governs the page, not the store (the sidecar's birth row is
        # keyed to the vambrace itself, not the entity)
        self.assertEqual(len(self.rows_for(key, cid)), 3)

    def test_trace_full_row_shape_and_trace_only_gap(self):
        key = self.make()
        b = self.w(key, "chain_put", name="B")["chain_id"]
        a = self.w(key, "chain_put", name="A")["chain_id"]
        # reblades are first-class events: the pointer write mints its
        # own stamped row under the SRC uuid (the kind + dst ride
        # historical_reblades), so it sits in the window and joins the
        # trace with its rows
        self.w(key, "reblade_put", src=a, dst=b, kind="see")
        self.w(key, "chain_put", chain_id=a, name="C")
        payload, is_error = self.r(key, "history", id=a)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(
            [(r["field"], r["old"], r["new"]) for r in payload["history"]],
            [(CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP),
             (REBLADE_STAMP, REBLADE_STAMP, REBLADE_STAMP),
             (CHAIN_STAMP, CHAIN_STAMP, CHAIN_STAMP)])
        # a non-empty page -> the trace window is the page's created
        # range: every touching write inside it, newest first
        self.assertEqual(
            [t["ops"] for t in payload["trace"]],
            [["chain / put"], ["reblade / put"], ["chain / put"]])
        for row in payload["trace"]:
            self.assertEqual(sorted(row),
                             ["created", "ops", "rows", "write_id"])
            self.assertRegex(row["created"], ISO_RE)
            self.assertRegex(row["write_id"], UUID_RE)
            for r in row["rows"]:
                self.assertEqual(sorted(r),
                                 ["created", "field", "new", "old",
                                  "op", "uuid"])
        # seen from b: no row of the reblade write belongs to b (the
        # event is keyed to the src) -> the page is the chain's own name
        # row and the trace is that one write
        payload, is_error = self.r(key, "history", id=b)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(
            [(r["old"], r["new"]) for r in payload["history"]],
            [(CHAIN_STAMP, CHAIN_STAMP)])
        self.assertEqual([t["ops"] for t in payload["trace"]],
                         [["chain / put"]])
        # a gap entry (a refs row with no sidecar rows): the default-20
        # window (empty page) keeps it, ops [] / created NULL / rows []
        ghost = new_uuid7()
        conn = db.connect(self.live_path(key))
        try:
            # walk-2 op 3: history_refs stores write_uuid_ordinal (FK
            # onto uuids) -- register the ghost in the MAIN registry only
            # (the gap is the missing SIDECAR rows; the reader renders
            # the uuid string back from the main registry).
            conn.execute("INSERT INTO uuids (uuid) VALUES (?)", (ghost,))
            woid = conn.execute(
                "SELECT uuid_ordinal FROM uuids WHERE uuid = ?",
                (ghost,)).fetchone()[0]
            # walk-2 pass G: subject_uuid_ordinal -- the ghost was
            # registered above (main registry), so the ordinal resolves.
            conn.execute("INSERT INTO history_refs "
                         "(history_ordinal, write_uuid_ordinal, "
                         "write_rank_ordinal, "
                         "subject_uuid_ordinal) "
                         "VALUES (9999, ?, 1, ?)", (woid, woid))
        finally:
            conn.close()
        payload, is_error = self.r(key, "history", id=ghost)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload["history"], [])
        self.assertEqual(len(payload["trace"]), 1)
        gap = payload["trace"][0]
        self.assertEqual(gap["write_id"], ghost)
        self.assertEqual(gap["ops"], [])
        self.assertIsNone(gap["created"])
        self.assertEqual(gap["rows"], [])

    def test_trace_window_excludes_writes_newer_than_the_page(self):
        """The trace window is [oldest page row's write created, newest
        page row's write created] (SPEC 3.17): a write newer than the
        newest history row is outside the chain's window; the same write
        IS inside the blade's own window."""
        key = self.make()
        first = self.w(key, "chain_put", name="A")
        a = first["chain_id"]
        time.sleep(0.002)
        second = self.w(key, "chain_put", chain_id=a, name="B")
        time.sleep(0.002)
        third = self.w(key, "blade_insert", chain=a, text="one")
        bid = third["blade"]["blade_id"]
        payload, is_error = self.r(key, "history", id=a)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(
            [t["write_id"] for t in payload["trace"]],
            [second["write_id"], first["write_id"]])
        self.assertEqual(
            [t["ops"] for t in payload["trace"]],
            [["chain / put"], ["chain / put"]])
        # the same blade_insert write, seen from the blade: in its window
        payload, is_error = self.r(key, "history", id=bid)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(
            [t["write_id"] for t in payload["trace"]],
            [third["write_id"]])
        self.assertEqual(payload["trace"][0]["ops"], ["blade / insert"])

    def test_trace_window_follows_the_history_page(self):
        key = self.make()
        first = self.w(key, "chain_put", name="A")
        cid = first["chain_id"]
        time.sleep(0.002)
        second = self.w(key, "chain_put", chain_id=cid, name="B")
        time.sleep(0.002)
        third = self.w(key, "chain_put", chain_id=cid, name="C")
        # default page spans all 3 rows -> all 3 touching writes
        payload, is_error = self.r(key, "history", id=cid)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(
            [t["write_id"] for t in payload["trace"]],
            [third["write_id"], second["write_id"], first["write_id"]])
        # limit=1: window = the single newest row's write created ->
        # exactly that one write
        payload, is_error = self.r(key, "history", id=cid, limit=1)
        self.assertFalse(is_error, repr(payload))
        # stamped rows (visit 4) read identically -- pin the emission
        # history_id instead (the newest row)
        self.assertEqual(
            [r["history_id"] for r in payload["history"]], [4])
        self.assertEqual(
            [t["write_id"] for t in payload["trace"]],
            [third["write_id"]])

    def test_count_branch_never_counts_the_genesis_frame(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        self.w(key, "chain_put", chain_id=cid, name="B")
        payload, is_error = self.r(key, "history", id=cid, count=True)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload, {"count": 2, "total": 2})
        payload, is_error = self.r(key, "history", id=cid, count=True,
                                   limit=1)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload, {"count": 1, "total": 2})

    def test_rows_are_plain_where_no_orphan_exclusion(self):
        # orphan exclusion died with the logs join (the spanning tx over
        # both files makes a crash-zombie structurally impossible): the
        # page is a plain WHERE r.subject_uuid = ? — a hand-inserted row with an
        # unresolvable write_id is still shown
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        self.w(key, "chain_put", chain_id=cid, name="B")
        conn = db.connect(self.sidecar_path(key))
        try:
            # walk-2 op 3: sidecar history stores write_uuid_ordinal
            # (FK onto historical_uuids) -- register the row's write uuid
            # in the sidecar registry. The orphan property is unchanged:
            # the write has NO main refs mirror, and the page shows the
            # row regardless (the exclusion join died with logs).
            owid = new_uuid7()
            conn.execute(
                "INSERT INTO historical_uuids (uuid) VALUES (?)", (owid,))
            woid = conn.execute(
                "SELECT uuid_ordinal FROM historical_uuids WHERE uuid = ?",
                (owid,)).fetchone()[0]
            # walk-2 pass G: subject_uuid_ordinal -- the sidecar history's
            # subject resolves through the SIDECAR registry; cid was
            # registered there by the real writes' mint path (resolve,
            # registering on demand if somehow absent).
            conn.execute(
                "INSERT OR IGNORE INTO historical_uuids (uuid) VALUES (?)",
                (cid,))
            soid = conn.execute(
                "SELECT uuid_ordinal FROM historical_uuids WHERE uuid = ?",
                (cid,)).fetchone()[0]
            # walk-2 pass H: op_id -- resolve the token through the
            # seeded register at INSERT time.
            conn.execute(
                "INSERT INTO history (history_ordinal, write_uuid_ordinal, "
                "write_rank_ordinal, "
                "op_id, subject_uuid_ordinal, field, old_val, new_val, "
                "timestamp) "
                "VALUES (999999, ?, 1, "
                "(SELECT op_id FROM historical_ops WHERE op_class='chain' "
                "AND op_action='put'), ?, 'name', 'B', "
                "'ORPHAN', ?)",
                (woid, soid, db.now_ns()))
        finally:
            conn.close()
        payload, is_error = self.r(key, "history", id=cid)
        self.assertFalse(is_error, repr(payload))
        # the two real rows are stamped (visit 4) and read identically
        # -- pin the emission history_ids instead (birth 2, rename 3,
        # the hand-inserted orphan 999999)
        self.assertEqual(
            {r["history_id"] for r in payload["history"]},
            {2, 3, 999999})
        payload, is_error = self.r(key, "history", id=cid, count=True)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload, {"count": 3, "total": 3})

    def test_emit_json_receipt_and_bare_payload(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        self.w(key, "chain_put", chain_id=cid, name="B")
        out = self.emit_path("history.json")
        plain, is_error = self.r(key, "history", id=cid)
        self.assertFalse(is_error, repr(plain))
        payload, is_error = self.r(key, "history", id=cid, emit_path=out,
                                   emit_format="json")
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(sorted(payload),
                         ["bytes", "count", "emit_format", "emit_path",
                          "emitted", "truncated"])
        self.assertIs(payload["emitted"], True)
        self.assertEqual(payload["emit_path"], out)
        self.assertEqual(payload["emit_format"], "json")
        self.assertEqual(payload["count"], 2)
        self.assertEqual(payload["bytes"], os.path.getsize(out))
        self.assertFalse(payload["truncated"])
        # the file carries exactly what the plain call would have
        self.assertEqual(json.load(open(out, encoding="utf-8")), plain)

    def test_emit_json_truncated_with_explicit_cutting_limit(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        self.w(key, "chain_put", chain_id=cid, name="B")
        self.w(key, "chain_put", chain_id=cid, name="C")
        out = self.emit_path("history-cut.json")
        payload, is_error = self.r(key, "history", id=cid, emit_path=out,
                                   emit_format="json", limit=1)
        self.assertFalse(is_error, repr(payload))
        self.assertTrue(payload["truncated"])
        self.assertEqual(payload["count"], 1)
        doc = json.load(open(out, encoding="utf-8"))
        self.assertEqual(len(doc["history"]), 1)
        # a limit that does not cut leaves truncated False
        out = self.emit_path("history-full.json")
        payload, is_error = self.r(key, "history", id=cid, emit_path=out,
                                   emit_format="json", limit=3)
        self.assertFalse(is_error, repr(payload))
        self.assertFalse(payload["truncated"])
        self.assertEqual(payload["count"], 3)

    def test_history_on_the_vambraces_own_key_shows_the_birth(self):
        key = self.make()
        payload, is_error = self.r(key, "history", id=key)
        self.assertFalse(is_error, repr(payload))
        rows = payload["history"]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        # Phase 2 visit 1: the spun-out op's value slots carry the
        # stamp (the payload rides in historical_vambrace_ops)
        self.assertEqual(row["field"], "[PHASE 2][COMPLETE]")
        self.assertEqual(row["old"], "[PHASE 2][COMPLETE]")
        self.assertEqual(row["new"], "[PHASE 2][COMPLETE]")
        self.assertEqual(row["op"], "vambrace / equip")
        self.assertRegex(row["created"], ISO_RE)
        # the genesis array carries the birth frame at history_id 1
        self.assertEqual(len(payload["genesis"]), 1)
        self.assertEqual(payload["genesis"][0]["kind"], "equip")
        self.assertEqual(payload["genesis"][0]["history_id"], 1)


class ReadSurface(Base):
    """P5: the read-surface keys (count / emit_path / emit_format) on
    the six read verbs — exact response shapes (SPEC 3.17 read-surface
    keys)."""

    def test_get_count_branch(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        for i in range(3):
            self.w(key, "blade_insert", chain=cid, text="line %d" % i)
        payload, is_error = self.r(key, "get", id=cid, count=True)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload, {"count": 3, "total": 3})
        bid = self.w(key, "blade_insert", chain=cid,
                     text="more")["blade"]["blade_id"]
        payload, is_error = self.r(key, "get", id=bid, count=True)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload, {"count": 1, "total": 1})
        payload, is_error = self.r(key, "get", id=new_uuid7(), count=True)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload, {"count": 0, "total": 0})

    def test_list_count_branch_is_window_honest(self):
        key = self.make()
        for i in range(7):
            self.w(key, "chain_put", name="L%d" % i)
        payload, is_error = self.r(key, "list", space="chain", count=True)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload, {"count": 7, "total": 7})
        payload, is_error = self.r(key, "list", space="chain", count=True,
                                   limit=3)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload, {"count": 3, "total": 7})
        payload, is_error = self.r(key, "list", space="chain", count=True,
                                   limit=3, offset=5)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload, {"count": 2, "total": 7})

    def test_search_count_branch(self):
        key = self.make()
        for i in range(4):
            self.w(key, "chain_put", name="S%d" % i)
        args = {"probes": ["s0", "s1", "s2"], "spaces": ["chain"]}
        payload, is_error = self.r(key, "search", count=True, **args)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload, {"count": 3, "total": 3})
        payload, is_error = self.r(key, "search", count=True, limit=2,
                                   **args)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload, {"count": 2, "total": 3})

    def test_reblades_of_and_follow_count_branches(self):
        key = self.make()
        a = self.w(key, "chain_put", name="A")["chain_id"]
        b = self.w(key, "chain_put", name="B")["chain_id"]
        self.w(key, "reblade_put", src=a, dst=b, kind="see")
        payload, is_error = self.r(key, "reblades_of", id=a, count=True)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload, {"count": 1, "total": 1})
        payload, is_error = self.r(key, "follow", **{"from": a,
                                                     "count": True})
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload, {"count": 2, "total": 2})

    def test_emit_get_json_bare_payload(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        self.w(key, "blade_insert", chain=cid, text="one")
        out = self.emit_path("get.json")
        plain, is_error = self.r(key, "get", id=cid)
        self.assertFalse(is_error, repr(plain))
        payload, is_error = self.r(key, "get", id=cid, emit_path=out,
                                   emit_format="json")
        self.assertFalse(is_error, repr(payload))
        self.assertIs(payload["emitted"], True)
        self.assertEqual(payload["emit_format"], "json")
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["bytes"], os.path.getsize(out))
        self.assertFalse(payload["truncated"])
        doc = json.load(open(out, encoding="utf-8"))
        self.assertEqual(doc, plain)           # bare payload, no envelope
        self.assertNotIn("exported_at", doc)

    def test_emit_search_ndjson_one_line_per_record(self):
        key = self.make()
        for i in range(3):
            self.w(key, "chain_put", name="N%d" % i)
        args = {"probes": ["n0", "n1", "n2"], "spaces": ["chain"]}
        out = self.emit_path("search.ndjson")
        plain, is_error = self.r(key, "search", **args)
        self.assertFalse(is_error, repr(plain))
        payload, is_error = self.r(key, "search", emit_path=out,
                                   emit_format="ndjson", **args)
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload["count"], 3)
        self.assertFalse(payload["truncated"])
        lines = [l for l in open(out, encoding="utf-8").read().splitlines()
                 if l]
        self.assertEqual(len(lines), 3)
        self.assertEqual([json.loads(l) for l in lines], plain["hits"])

    def test_emit_receipt_truncated_flag(self):
        key = self.make()
        for i in range(3):
            self.w(key, "chain_put", name="N%d" % i)
        args = {"probes": ["n0", "n1", "n2"], "spaces": ["chain"],
                "emit_format": "ndjson"}
        out = self.emit_path("cut.ndjson")
        payload, is_error = self.r(key, "search",
                                   **dict(args, emit_path=out, limit=1))
        self.assertFalse(is_error, repr(payload))
        self.assertTrue(payload["truncated"])
        self.assertEqual(payload["count"], 1)
        out = self.emit_path("nocut.ndjson")
        payload, is_error = self.r(key, "search",
                                   **dict(args, emit_path=out, limit=9))
        self.assertFalse(is_error, repr(payload))
        self.assertFalse(payload["truncated"])
        self.assertEqual(payload["count"], 3)

    def test_emit_list_ndjson_one_line_per_record(self):
        key = self.make()
        for i in range(3):
            self.w(key, "chain_put", name="N%d" % i)
        out = self.emit_path("list.ndjson")
        payload, is_error = self.r(key, "list", space="chain",
                                   emit_path=out, emit_format="ndjson")
        self.assertFalse(is_error, repr(payload))
        self.assertEqual(payload["emitted"], True)
        self.assertEqual(payload["emit_path"], out)
        self.assertEqual(payload["emit_format"], "ndjson")
        self.assertEqual(payload["count"], 3)
        self.assertTrue(payload["bytes"] > 0)
        self.assertFalse(payload["truncated"])
        # the bare payload: one ndjson record per line, exactly the items
        plain = self.r(key, "list", space="chain")[0]["items"]
        lines = open(out, encoding="utf-8").read().splitlines()
        self.assertEqual(len(lines), 3)
        for line, item in zip(lines, plain):
            self.assertEqual(json.loads(line), item)

    def test_read_surface_validation(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        out = self.emit_path("x.json")
        cases = [
            ("get", dict(id=cid, count=True, emit_path=out,
                         emit_format="json")),
            ("history", dict(id=cid, count=True, emit_path=out,
                             emit_format="json")),
            ("get", dict(id=cid, emit_format="json")),
            ("history", dict(id=cid, emit_format="json")),
            ("get", dict(id=cid, emit_path=os.path.join(
                self.armory, "no-such-dir", "x.json"),
                emit_format="json")),
        ]
        for verb, extra in cases:
            payload, is_error = self.r(key, verb, **extra)
            self.assertTrue(is_error, (verb, extra, payload))
            self.assertEqual(payload["error"]["code"], "validation_failed",
                             (verb, extra, payload))

    def test_emit_is_read_only_against_the_armory(self):
        key = self.make()
        cid = self.w(key, "chain_put", name="A")["chain_id"]
        self.w(key, "blade_insert", chain=cid, text="one")
        before = self.log_rows(key)
        self.r(key, "history", id=cid, emit_path=self.emit_path("h.json"),
               emit_format="json")
        self.r(key, "get", id=cid, emit_path=self.emit_path("g.json"),
               emit_format="json")
        self.r(key, "search", probes=["one"],
               emit_path=self.emit_path("s.ndjson"), emit_format="ndjson")
        self.assertEqual(self.log_rows(key), before)


class FamilyDispatch(Base):
    """The flush dispatch's safety net (user ruling 2026-12-06): a
    family payload recorded for an op the dispatch does not route
    RAISES loudly -- no silent default flinging opaque data at the
    wrong table. The precedent: the rename token fell through to
    the open_items branch (a 12-vs-2 bindings error, caught only
    because the stress battery happened to mint a rename row)."""

    def test_unrouted_family_payload_raises(self):
        key = self.make()
        conn = db.connect(self.live_path(key))
        try:
            conn.execute(
                "ATTACH DATABASE ? AS hist", (self.sidecar_path(key),))
            # ruling / put became ROUTED with visit 7 (the content rows
            # ride historical_rulings, the edge rows historical_reblades);
            # reblade / put became ROUTED with visit 6, the blade family
            # with visit 5, chain / put with visit 4. The sample rotates
            # to `ruling / delete` -- the next token in the same family
            # that BY DESIGN never routes a family payload (visit-2
            # precedent #5: the delete mints ZERO family rows, so any
            # payload recorded for it is unroutable)
            tx = verbs._Tx(db.now_ns(), "ruling / delete")
            tx.revisions.append(
                ("ruling / delete", "00000000-0000-7000-8000-000000000001",
                 "name", "X", None))
            tx.families[0] = ("fake",)
            verbs._begin(conn)
            try:
                with self.assertRaises(RuntimeError):
                    verbs._mint_events(
                        conn,
                        "00000000-0000-7000-8000-000000000002", tx)
            finally:
                verbs._rollback(conn)
        finally:
            conn.close()
        # the raise left nothing behind: no history row for the uuid
        self.assertEqual(
            self.rows_for(key, "00000000-0000-7000-8000-000000000001"), [])


if __name__ == "__main__":
    unittest.main()
