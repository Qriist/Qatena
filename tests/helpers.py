"""Shared fixtures for the Qatena v1 test suite (stdlib unittest only).

Fresh temp-DB fixture per test class (setUp/tearDown, temp dir cleaned up).
Direct SQL is used only for (a) setup of spaces that have no v1 write verb
(open items, rulings — SPEC 3 has none) and (b) asserting storage-level
invariants (blade_order gaplessness, timeline counts) — never to drive
behavior under test.

Timeline helpers (SPEC 3.17, three-id model): the main db carries the
1:1 event mirror `history_refs(history_ordinal, write_id, write_rank_ordinal,
subject_uuid)` (subject uuid only, no op/created); the event identity
(op + subject; Phase 3 condensation dropped the value slots) lives in
the sidecar `<key>.history.db` table `history`. write_id is a UUIDv7
minted once per write request;
write_rank_ordinal is the event's 1-based ordinal within the request;
history_ordinal is the dense per-event PK shared 1:1 by both files.
(Tool RESPONSE keys keep the pre-rename names -- write_index /
history_id / uuid -- via SQL aliases; only the column names changed.)
Walk-2 op 3: the write axis is now write_uuid_ordinal (INTEGER, FK onto
the per-db uuid registries -- `uuids` main / `historical_uuids`
sidecar); the timeline helpers here JOIN-RENDER the uuid string so the
pins stay value-shaped. Walk-2 op 4: the nine family tables + both order
twins now store write_uuid_ordinal (INTEGER, NO FK -- the history-car
rule); their helpers here JOIN-RENDER the uuid string via the sidecar
registry (`historical_uuids`) under the write_id position, so the pins
stay value-shaped (the op 3 precedent). The battery / stress double-anchor
checks compare the ORDINAL columns directly (value equality against the
timeline); the helpers' string shape is for the response-key pins.
"""
import os
import re
import shutil
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from qatena import db, schema                      # noqa: E402
from qatena.verbs import VerbError, execute        # noqa: E402
from qatena.uuid7 import new_uuid7                 # noqa: E402

# Tool-surface ISO-8601 UTC with milliseconds (SPEC 1.2).
ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
UUID7_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def register_uuid(conn, uuid):
    """Register a uuid into the MAIN-db `uuids` registry and return its
    ordinal (walk 2 pass A, 2026-12-19). Mirrors verbs._main_uuid_ordinal's
    registration (INSERT OR IGNORE + lookup) WITHOUT the per-vambrace
    cache -- fixtures register on demand; same spanning tx as the INSERT
    that references the ordinal. Returns the uuid string unchanged for
    call sites that need it back."""
    conn.execute("INSERT OR IGNORE INTO uuids (uuid) VALUES (?)", (uuid,))
    return conn.execute(
        "SELECT uuid_ordinal FROM uuids WHERE uuid = ?",
        (uuid,)).fetchone()["uuid_ordinal"]


class QatenaTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="qatena-test-")
        self.conn = db.connect(os.path.join(self._tmp, "qatena.db"))
        schema.bootstrap(self.conn)

    def tearDown(self):
        try:
            self.conn.close()
        except Exception:
            pass
        shutil.rmtree(self._tmp, ignore_errors=True)

    # -- verb helpers -------------------------------------------------------
    def verb(self, v, **args):
        return execute(self.conn, v, args)

    def expect_error(self, code, v, **args):
        with self.assertRaises(VerbError) as ctx:
            execute(self.conn, v, args)
        self.assertEqual(ctx.exception.code, code)
        return ctx.exception

    # -- storage-level queries ----------------------------------------------
    def positions(self, chain_id):
        # walk 2 pass C: blade_order.chain_id ordinalized -- vBlade_order
        # renders the uuid under the existing key.
        return [r["blade_id"] for r in self.conn.execute(
            "SELECT blade_id FROM vBlade_order WHERE chain_id=? ORDER BY blade_pos", (chain_id,))]

    def assert_gapless(self, chain_id):
        pos = [r["blade_pos"] for r in self.conn.execute(
            "SELECT blade_pos FROM vBlade_order WHERE chain_id=? ORDER BY blade_pos", (chain_id,))]
        self.assertEqual(pos, list(range(len(pos))))

    # -- timeline (SPEC 3.17, three-id model) --------------------------------
    def attach_sidecar(self):
        """Opt-in (SPEC 3.17): create the history sidecar beside the main
        db and ATTACH it as `hist` on the test conn -- the routed-open
        path, so event rows mint from this unit-level conn. Tests that
        don't call it see the bare-conn degradation (no timeline rows
        stored in either file)."""
        sidecar = db.sidecar_path(os.path.join(self._tmp, "qatena.db"))
        sconn = db.connect(sidecar)
        try:
            schema.bootstrap_sidecar(sconn)
        finally:
            sconn.close()
        self.conn.execute("ATTACH DATABASE ? AS hist", (sidecar,))
        self._sidecar = sidecar

    def sidecar_rev_rows(self, uuid=None):
        """The sidecar's event rows as (op, subject) in history_ordinal
        (emission) order -- empty when attach_sidecar was never called
        (the bare-conn degradation). Phase 3 condensation: history is
        IDENTITY-ONLY -- the value slots (field/old/new) are gone, so the
        revision tuple is the (op, uuid) pair the mint side records."""
        rows = self.sidecar_history_rows(uuid)
        return [(r[3], r[4]) for r in rows]

    def sidecar_history_rows(self, uuid=None):
        """The sidecar's event rows as full tuples
        (history_ordinal, write_id, write_rank_ordinal, op, subject_uuid,
        timestamp) in history_ordinal (emission) order -- empty when
        attach_sidecar was never called. Phase 3 condensation: history is
        IDENTITY-ONLY (no field/old_val/new_val columns).
        Tuple POSITIONS are stable across the stage-1 column rename.
        Walk-2 op 3: history stores write_uuid_ordinal (INTEGER, FK onto
        historical_uuids); this helper JOIN-RENDERS the uuid string under
        the write_id position -- the pins stay VALUE-shaped (consumers
        compare against the responses' write_id strings), and the uuid
        filter accepts a uuid string."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # walk-2 pass G: history stores subject_uuid_ordinal (INTEGER, FK
        # onto historical_uuids); this helper JOIN-RENDERS the subject uuid
        # string under the subject_uuid position -- the pins stay VALUE-shaped
        # -- and the uuid filter accepts a uuid string (sidecar registry).
        # walk-2 pass H: history stores op_id (INTEGER, FK onto the
        # seeded historical_ops register); JOIN-RENDER the token string
        # under the op position -- the pins stay VALUE-shaped.
        # op-qualifier phase 1 (2026-12-24): the qualified rendering --
        # ` / qualifier` appended when non-empty (base tokens render
        # exactly as before; qualified rows render three-part).
        sql = ("SELECT h.history_ordinal, u.uuid, h.write_rank_ordinal, "
               "o.op_class || ' / ' || o.op_action || "
               "CASE WHEN o.op_qualifier <> '' "
               "THEN ' / ' || o.op_qualifier ELSE '' END, "
               "s.uuid, h.timestamp "
               "FROM hist.history h "
               "JOIN hist.historical_uuids u "
               "ON u.uuid_ordinal = h.write_uuid_ordinal "
               "JOIN hist.historical_ops o "
               "ON o.op_id = h.op_id "
               "JOIN hist.historical_uuids s "
               "ON s.uuid_ordinal = h.subject_uuid_ordinal")
        if uuid is not None:
            sql += " WHERE s.uuid = ?"
        rows = self.conn.execute(
            sql + " ORDER BY h.history_ordinal",
            (uuid,) if uuid is not None else ()).fetchall()
        return [tuple(r) for r in rows]

    def history_ref_rows(self, write_id=None):
        """The main db's 1:1 mirror as (history_ordinal, write_id,
        write_rank_ordinal, subject_uuid) in history_ordinal order. The mirror
        carries the subject uuid only (no op, no created) -- the event
        detail lives in the sidecar's history. write_id is the request's
        UUIDv7; a zero-event request mints but records no row.
        Walk-2 op 3: history_refs stores write_uuid_ordinal (INTEGER, FK
        onto uuids); this helper JOIN-RENDERS the uuid string under the
        write_id position -- the pins stay VALUE-shaped (consumers filter
        with the responses' write_id strings)."""
        # walk-2 pass G: the subject is stored as subject_uuid_ordinal
        # (INTEGER, FK onto uuids); JOIN-RENDER the uuid string under the
        # subject_uuid position -- the pins stay VALUE-shaped (op 3 precedent).
        sql, args = (
            "SELECT r.history_ordinal, u.uuid, r.write_rank_ordinal, "
            "s.uuid "
            "FROM history_refs r "
            "JOIN uuids u ON u.uuid_ordinal = r.write_uuid_ordinal "
            "JOIN uuids s ON s.uuid_ordinal = r.subject_uuid_ordinal", ())
        if write_id is not None:
            sql, args = sql + " WHERE u.uuid=?", (write_id,)
        return [tuple(r) for r in
                self.conn.execute(
                    sql + " ORDER BY r.history_ordinal", args)]

    def order_snapshot_rows(self, history_id=None, write_id=None, chain_id=None):
        """The sidecar's historical_blade_order rows as
        (history_ordinal, write_id, chain_id, blade_id, blade_pos) in rowid (insertion)
        order -- the append-only post-verb slot-list snapshots. Empty when
        attach_sidecar was never called. Filterable by the anchor
        history_ordinal, the request's write_id, or a chain_id."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # walk-2 op 4: the twin stores write_uuid_ordinal -- JOIN-RENDER
        # the uuid string via the sidecar registry under the write_id
        # slot (consumers pin the responses' write_id strings; the
        # value-shaped pins stay untouched -- the op 3 precedent); the
        # write_id filter accepts a uuid string.
        # walk 2 pass C: the twin's chain_id ordinalized -- the chain
        # endpoint resolves through the SIDECAR registry (a second
        # historical_uuids JOIN), rendered under the existing key.
        # walk 2 pass D: the twin's blade_id ordinalized -- same
        # treatment (a third historical_uuids JOIN).
        sql = ("SELECT t.history_ordinal, u.uuid, c.uuid AS chain_id, "
               "b.uuid AS blade_id, t.blade_pos "
               "FROM hist.historical_blade_order t "
               "JOIN hist.historical_uuids u "
               "ON u.uuid_ordinal = t.write_uuid_ordinal "
               "JOIN hist.historical_uuids c "
               "ON c.uuid_ordinal = t.chain_uuid_ordinal "
               "JOIN hist.historical_uuids b "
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
        sql += " ORDER BY t.rowid"
        return [tuple(r) for r in
                self.conn.execute(sql, args).fetchall()]

    def split_travel_rows(self, history_id=None, write_id=None,
                          new_chain_id=None):
        """The sidecar's historical_split_travel rows as
        (history_ordinal, write_id, new_chain_id, blade_id, travel_rank) in
        rowid (insertion) order -- the M4 split-travel recording (user
        ruling 2026-12-25): ONE row per MOVED blade, travel_rank 1-based in
        the blades[] argument order. The split's travel list -- its only
        non-derivable datum (the source's post-state re-derives on replay).
        Empty when attach_sidecar was never called."""
        if getattr(self, "_sidecar", None) is None:
            return []
        sql = ("SELECT t.history_ordinal, u.uuid, c.uuid AS new_chain_id, "
               "b.uuid AS blade_id, t.travel_rank_ordinal "
               "FROM hist.historical_split_travel t "
               "JOIN hist.historical_uuids u "
               "ON u.uuid_ordinal = t.write_uuid_ordinal "
               "JOIN hist.historical_uuids c "
               "ON c.uuid_ordinal = t.new_chain_uuid_ordinal "
               "JOIN hist.historical_uuids b "
               "ON b.uuid_ordinal = t.blade_uuid_ordinal WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND t.history_ordinal=?"
            args.append(history_id)
        if write_id is not None:
            sql += " AND u.uuid=?"
            args.append(write_id)
        if new_chain_id is not None:
            sql += " AND c.uuid=?"
            args.append(new_chain_id)
        sql += " ORDER BY t.rowid"
        return [tuple(r) for r in
                self.conn.execute(sql, args).fetchall()]

    def blade_insert_rows(self, history_id=None, write_id=None):
        """The sidecar's historical_blade_inserts rows as
        (history_ordinal, write_id, chain_id, blade_id, insert_at_index) in
        rowid (insertion) order -- the mid-chain-insert argument family
        (user ruling 2026-12-26): ONE row per blade_insert/reordered,
        carrying the insert position argument verbatim. The chain/blade
        endpoints JOIN off the historical_blades family row at the same
        history_ordinal. Empty when attach_sidecar was never called."""
        if getattr(self, "_sidecar", None) is None:
            return []
        sql = ("SELECT f.history_ordinal, u.uuid, c.uuid AS chain_id, "
               "b.uuid AS blade_id, f.insert_at_index "
               "FROM hist.historical_blade_inserts f "
               "JOIN hist.historical_blades hb "
               "ON hb.history_ordinal = f.history_ordinal "
               "JOIN hist.historical_uuids u "
               "ON u.uuid_ordinal = f.write_uuid_ordinal "
               "JOIN hist.historical_uuids c "
               "ON c.uuid_ordinal = hb.chain_uuid_ordinal "
               "JOIN hist.historical_uuids b "
               "ON b.uuid_ordinal = hb.blade_uuid_ordinal WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND f.history_ordinal=?"
            args.append(history_id)
        if write_id is not None:
            sql += " AND u.uuid=?"
            args.append(write_id)
        sql += " ORDER BY f.rowid"
        return [tuple(r) for r in
                self.conn.execute(sql, args).fetchall()]

    def ruling_order_snapshot_rows(self, history_id=None, write_id=None,
                                   parent_id=None):
        """The sidecar's historical_ruling_order rows as
        (history_ordinal, write_id, parent_id, ruling_id, ruling_pos) in rowid
        (insertion) order -- the fourth ordering axis (ruled 2026-12-03),
        the ruling twin of order_snapshot_rows. Empty when attach_sidecar
        was never called."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # walk-2 op 4: ordinal storage + registry JOIN-RENDER of the uuid
        # string under the write_id slot (the blade-twin precedent);
        # the write_id filter accepts a uuid string.
        # walk 2 pass E: BOTH endpoint columns are sidecar-space
        # ordinals -- JOIN-RENDER parent_id / ruling_id back to uuid
        # strings (a second + third historical_uuids JOIN, the
        # order_snapshot_rows precedent); the parent_id filter accepts
        # a uuid string.
        sql = ("SELECT t.history_ordinal, u.uuid, p.uuid AS parent_id, "
               "g.uuid AS ruling_id, t.ruling_pos "
               "FROM hist.historical_ruling_order t "
               "JOIN hist.historical_uuids u "
               "ON u.uuid_ordinal = t.write_uuid_ordinal "
               "JOIN hist.historical_uuids p "
               "ON p.uuid_ordinal = t.parent_uuid_ordinal "
               "JOIN hist.historical_uuids g "
               "ON g.uuid_ordinal = t.ruling_uuid_ordinal WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND t.history_ordinal=?"
            args.append(history_id)
        if write_id is not None:
            sql += " AND u.uuid=?"
            args.append(write_id)
        if parent_id is not None:
            sql += " AND p.uuid=?"
            args.append(parent_id)
        sql += " ORDER BY t.rowid"
        return [tuple(r) for r in
                self.conn.execute(sql, args).fetchall()]

    def log_count(self):
        """The stored-write count: DISTINCT write_id over the main
        history_refs (the mirror is 1:1, so the sidecar agrees). A
        zero-event write (no-op) occupies no stored id, so it leaves the
        count flat. On a bare conn (no attach_sidecar) the mirror is
        empty, so the count is always 0.
        Walk-2 op 3: counts the write_uuid_ordinal column directly --
        a pure row-count consumer, ordinal-agnostic (no registry render
        needed; DISTINCT over the ordinal is the same partition)."""
        return self.conn.execute(
            "SELECT COUNT(DISTINCT write_uuid_ordinal) c FROM history_refs"
        ).fetchone()["c"]

    def max_history_id(self):
        """The current max history_ordinal over the sidecar (0 when
        empty): the dense sequence makes it the row count, the pre-call
        capture for post-call row lookups (ruled 2026-12-05: row-level
        sidecar lookups anchor on the event ordinal, never write_id).
        0 on a bare conn (no attach_sidecar) -- the same degradation as
        the row helpers."""
        if getattr(self, "_sidecar", None) is None:
            return 0
        return self.conn.execute(
            "SELECT COALESCE(MAX(history_ordinal), 0) FROM hist.history"
        ).fetchone()[0]

    def open_item_family_rows(self, history_id=None):
        """The sidecar's historical_open_items rows as
        (history_ordinal, open_item_name, state, open_item_body, freeform_current,
        freeform_pending, freeform_total, freeform_next, freeform_last,
        freeform_due, freeform_priority) in rowid (insertion) order --
        the Phase 2 visit 2 family rows (ruled 2026-12-05, wide
        snapshot): the COMPLETE POST-PUT image of the claimed
        open_items row's ten content columns (the recorded datum is the
        state after the verb, not the delta), 1:1 with the claiming
        main row via the history_ordinal PK; cleared columns are NULL as
        stored. The double anchor's second half (the request's
        write_id) is a regular column, read via
        open_item_family_write_ids. Row-level lookups filter on the
        anchor (ruled 2026-12-05). Empty when attach_sidecar was never
        called."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # read through vHistorical_open_items (the `v<Table>` view
        # convention, user ruling 2026-12-19): the sidecar view
        # denormalizes the state ordinal back to the register's TEXT
        # value under its DISAMBIGUATED column name `open_item_state`
        # (the tuple's slot stays value-shaped). Views carry no rowid;
        # ordering by history_ordinal (the family PK) reproduces
        # insertion order -- the reblade-family precedent.
        sql = ("SELECT history_ordinal, open_item_name, open_item_state, open_item_body, "
               "freeform_current, freeform_pending, freeform_total, "
               "freeform_next, freeform_last, freeform_due, "
               "freeform_priority "
               "FROM hist.vHistorical_open_items WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY history_ordinal"
        return [tuple(r) for r in
                self.conn.execute(sql, args).fetchall()]

    def open_item_family_write_ids(self, history_id=None):
        """The family rows' write_id column (the double anchor's second
        half, ruled 2026-12-05) in rowid (insertion) order -- each must
        equal the request that minted its anchor main row."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # walk-2 op 4: the family stores write_uuid_ordinal --
        # JOIN-RENDER the uuid string via the sidecar registry (the
        # pins compare the responses' write_id strings; the ordinal-side
        # anchor equality lives in the battery / stress checks).
        sql = ("SELECT u.uuid FROM hist.historical_open_items f "
               "JOIN hist.historical_uuids u "
               "ON u.uuid_ordinal = f.write_uuid_ordinal WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY f.rowid"
        return [r[0] for r in self.conn.execute(sql, args).fetchall()]

    def intention_family_rows(self, history_id=None):
        """The sidecar's historical_intentions rows as
        (history_ordinal, intention_name, no_autolink) in
        (insertion) order -- the Phase 2 visit 3 family rows (ruled
        2026-12-06, wide snapshot): the COMPLETE POST-PUT image of the
        claimed intentions row's ENTIRE content surface (intention_name
        + no_autolink; the subject uuid rides the anchor row -- "derived
        on the JOIN walk", so the table carries no intention_id), 1:1
        with the claiming main row via the history_ordinal PK. The double
        anchor's second half (the request's write_id) is a regular
        column, read via intention_family_write_ids. Row-level lookups
        filter on the anchor (ruled 2026-12-05). Empty when
        attach_sidecar was never called."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # read through vHistorical_intentions (the `v<Table>` view
        # convention, user ruling 2026-12-19; the blade-pass precedent):
        # the sidecar view denormalizes the name ordinal back to the
        # freeform register's value (freeform_value). Views carry no rowid; the
        # family PK is a rowid alias, so ordering by history_ordinal
        # reproduces insertion order.
        sql = ("SELECT history_ordinal, intention_name, no_autolink "
               "FROM hist.vHistorical_intentions WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY history_ordinal"
        return [tuple(r) for r in
                self.conn.execute(sql, args).fetchall()]

    def intention_family_write_ids(self, history_id=None):
        """The family rows' write_id column (the double anchor's second
        half, ruled 2026-12-05) in rowid (insertion) order -- each must
        equal the request that minted its anchor main row."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # walk-2 op 4: ordinal storage + registry JOIN-RENDER of the uuid
        # string (the open_item-family precedent).
        sql = ("SELECT u.uuid FROM hist.historical_intentions f "
               "JOIN hist.historical_uuids u "
               "ON u.uuid_ordinal = f.write_uuid_ordinal WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY f.rowid"
        return [r[0] for r in self.conn.execute(sql, args).fetchall()]

    def intention_map_rows(self, history_id=None):
        """The sidecar's historical_chain_intention_map rows as
        (history_ordinal, chain_id) in rowid (insertion) order -- the Phase 2
        visit 3 detach family rows (ruled 2026-12-06): the chain
        endpoint of every `intention / detach` event (the subject is the
        INTENTION -- the anchor row's uuid, ruling 2026-12-06 -- so the
        table carries the NON-subject endpoint only), 1:1 with the
        claiming main row via the history_ordinal PK. Row-level lookups
        filter on the anchor (ruled 2026-12-05). Empty when
        attach_sidecar was never called."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # walk 2 pass C: the map family's chain_id ordinalized --
        # JOIN-RENDER the uuid string via the sidecar registry.
        sql = ("SELECT f.history_ordinal, c.uuid AS chain_id "
               "FROM hist.historical_chain_intention_map f "
               "JOIN hist.historical_uuids c "
               "ON c.uuid_ordinal = f.chain_uuid_ordinal WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY f.rowid"
        return [tuple(r) for r in
                self.conn.execute(sql, args).fetchall()]

    def intention_map_write_ids(self, history_id=None):
        """The map rows' write_id column (the double anchor's second
        half, ruled 2026-12-05) in rowid (insertion) order -- each must
        equal the request that minted its anchor main row."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # walk-2 op 4: ordinal storage + registry JOIN-RENDER of the uuid
        # string (the open_item-family precedent).
        sql = ("SELECT u.uuid FROM hist.historical_chain_intention_map f "
               "JOIN hist.historical_uuids u "
               "ON u.uuid_ordinal = f.write_uuid_ordinal WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY f.rowid"
        return [r[0] for r in self.conn.execute(sql, args).fetchall()]

    def intention_moves_rows(self, history_id=None):
        """The sidecar's historical_intention_moves rows as
        (history_ordinal, write_id, chain_id, to_intention_id) in rowid
        (insertion) order -- the `intention / move` family rows (ruled
        2026-12-06): the TWO NON-subject endpoints of every move event
        (the subject -- the SOURCE intention -- rides the anchor row's
        uuid, "derived on the JOIN walk", so the table carries the mover
        chain_id + the destination to_intention_id), 1:1 with the
        claiming main row via the history_ordinal PK. The double anchor's
        second half (the request's write_id) is a regular column, read
        via intention_moves_write_ids. Row-level lookups filter on the
        anchor (ruled 2026-12-05). Empty when attach_sidecar was never
        called."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # walk-2 op 4: the table stores write_uuid_ordinal -- JOIN-RENDER
        # the uuid string under the write_id slot (consumers pin the
        # responses' write_id strings -- the op 3 precedent).
        # walk-2 op 4: the table stores write_uuid_ordinal -- JOIN-RENDER
        # the uuid string under the write_id slot (consumers pin the
        # responses' write_id strings -- the op 3 precedent).
        # walk 2 pass C: BOTH non-subject endpoints ordinalized --
        # chain_uuid_ordinal + to_intention_uuid_ordinal -- each
        # JOIN-RENDERed via the sidecar registry.
        sql = ("SELECT m.history_ordinal, u.uuid, c.uuid AS chain_id, "
               "d.uuid AS to_intention_id "
               "FROM hist.historical_intention_moves m "
               "JOIN hist.historical_uuids u "
               "ON u.uuid_ordinal = m.write_uuid_ordinal "
               "JOIN hist.historical_uuids c "
               "ON c.uuid_ordinal = m.chain_uuid_ordinal "
               "JOIN hist.historical_uuids d "
               "ON d.uuid_ordinal = m.to_intention_uuid_ordinal WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND m.history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY m.rowid"
        return [tuple(r) for r in
                self.conn.execute(sql, args).fetchall()]

    def intention_moves_write_ids(self, history_id=None):
        """The move rows' write_id column (the double anchor's second
        half, ruled 2026-12-05) in rowid (insertion) order -- each must
        equal the request that minted its anchor main row."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # walk-2 op 4: ordinal storage + registry JOIN-RENDER of the uuid
        # string (the open_item-family precedent).
        sql = ("SELECT u.uuid FROM hist.historical_intention_moves f "
               "JOIN hist.historical_uuids u "
               "ON u.uuid_ordinal = f.write_uuid_ordinal WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY f.rowid"
        return [r[0] for r in self.conn.execute(sql, args).fetchall()]

    def chain_header_family_rows(self, history_id=None):
        """The sidecar's historical_chains rows as
        (history_ordinal, name) in rowid (insertion) order -- the Phase 2
        visit 4 family rows (ruled 2026-12-06, wide snapshot): the
        COMPLETE POST-PUT name image of the claimed chains row
        (the subject uuid rides the anchor row -- "derived on the JOIN
        walk", so the table carries no chain_id), 1:1 with the claiming
        main row via the history_ordinal PK. The double anchor's second half
        (the request's write_id) is a regular column, read via
        chain_header_family_write_ids. Row-level lookups filter on the
        anchor (ruled 2026-12-05). Empty when attach_sidecar was never
        called."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # read through vHistorical_chains (the `v<Table>` view
        # convention, user ruling 2026-12-19; the intention-pass
        # precedent): the sidecar view denormalizes the name ordinal
        # back to the freeform register's value (freeform_value). Views carry no
        # rowid; the family PK is a rowid alias, so ordering by
        # history_ordinal reproduces insertion order.
        sql = ("SELECT history_ordinal, chain_name "
               "FROM hist.vHistorical_chains WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY history_ordinal"
        return [tuple(r) for r in
                self.conn.execute(sql, args).fetchall()]

    def chain_header_family_write_ids(self, history_id=None):
        """The family rows' write_id column (the double anchor's second
        half, ruled 2026-12-05) in rowid (insertion) order -- each must
        equal the request that minted its anchor main row."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # walk-2 op 4: ordinal storage + registry JOIN-RENDER of the uuid
        # string (the open_item-family precedent).
        sql = ("SELECT u.uuid FROM hist.historical_chains f "
               "JOIN hist.historical_uuids u "
               "ON u.uuid_ordinal = f.write_uuid_ordinal WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY f.rowid"
        return [r[0] for r in self.conn.execute(sql, args).fetchall()]

    def blade_family_rows(self, history_id=None):
        """The sidecar's historical_blades rows as
        (history_ordinal, chain_id, blade_id, blade_body) in
        rowid (insertion) order -- the Phase 2 visit 5 family rows
        (ruled 2026-12-07, the live blades value-address mirror; the
        `reordered` flag retired by op-qualifier phase 4 -- the
        twin-firing variance rides the op token), 1:1 with the claiming
        main row via the
        history_ordinal PK. The double anchor's second half (the request's
        write_id) is a regular column, read via
        blade_family_write_ids. Row-level lookups filter on the anchor
        (ruled 2026-12-05). Empty when attach_sidecar was never called."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # read through vHistorical_blades (the `v<Table>` view
        # convention, user ruling 2026-12-19; the reblade-pass
        # precedent): the sidecar view denormalizes the body ordinal
        # back to the freeform register's value (freeform_value). Views carry no
        # rowid; the family PK is a rowid alias, so ordering by
        # history_ordinal reproduces insertion order.
        sql = ("SELECT history_ordinal, chain_id, blade_id, blade_body "
               "FROM hist.vHistorical_blades WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY history_ordinal"
        return [tuple(r) for r in
                self.conn.execute(sql, args).fetchall()]

    def blade_family_write_ids(self, history_id=None):
        """The family rows' write_id column (the double anchor's second
        half, ruled 2026-12-05) in rowid (insertion) order -- each must
        equal the request that minted its anchor main row."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # walk-2 op 4: ordinal storage + registry JOIN-RENDER of the uuid
        # string (the open_item-family precedent).
        sql = ("SELECT u.uuid FROM hist.historical_blades f "
               "JOIN hist.historical_uuids u "
               "ON u.uuid_ordinal = f.write_uuid_ordinal WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY f.rowid"
        return [r[0] for r in self.conn.execute(sql, args).fetchall()]

    def reblade_family_rows(self, history_id=None):
        """The sidecar's historical_reblades rows as
        (history_ordinal, reblade_kind, dst_uuid, note) in rowid (insertion) order --
        the Phase 2 visit 6 family rows (ruled 2026-12-09: the FLOOR
        shape for all reblades -- the basic family first, rulings
        ignored this pass), 1:1 with the claiming main row via the
        history_ordinal PK. The subject (src) rides the anchor, never
        repeated; dst_uuid serves both verbs (born / dead endpoint).
        The double anchor's second half (the request's write_id) is a
        regular column, read via reblade_family_write_ids. Row-level
        lookups filter on the anchor (ruled 2026-12-05). Empty when
        attach_sidecar was never called."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # read through vHistorical_reblades (the `v<Table>` view
        # convention, user ruling 2026-12-19): the sidecar view
        # denormalizes the ordinal back to the register's TEXT value.
        # Views carry no rowid; the family PK is a rowid alias, so
        # ordering by history_ordinal reproduces insertion order.
        sql = ("SELECT history_ordinal, reblade_kind, dst_uuid, "
               "note FROM hist.vHistorical_reblades "
               "WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY history_ordinal"
        return [tuple(r) for r in
                self.conn.execute(sql, args).fetchall()]

    def reblade_family_write_ids(self, history_id=None):
        """The family rows' write_id column (the double anchor's second
        half, ruled 2026-12-05) in rowid (insertion) order -- each must
        equal the request that minted its anchor main row."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # walk-2 op 4: ordinal storage + registry JOIN-RENDER of the uuid
        # string (the open_item-family precedent).
        sql = ("SELECT u.uuid FROM hist.historical_reblades f "
               "JOIN hist.historical_uuids u "
               "ON u.uuid_ordinal = f.write_uuid_ordinal WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY f.rowid"
        return [r[0] for r in self.conn.execute(sql, args).fetchall()]

    def ruling_family_rows(self, history_id=None):
        """The sidecar's historical_rulings rows as
        (history_ordinal, name, state, body) in rowid (insertion) order --
        the Phase 2 visit 7 family rows (ruled 2026-12-18, wide
        snapshot, the open_item precedent): the COMPLETE POST-PUT image
        of the ruling's content columns, fed by `ruling / put` CONTENT
        rows ONLY (the fresh mint + the O1 refining row; the edge rows
        -- split clones + the rescue parent-gains -- ride
        historical_reblades with kind='ruled-at', read via
        reblade_family_rows). 1:1 with the claiming main row via the
        history_ordinal PK; the subject rides the anchor, never repeated.
        The double anchor's second half (the request's write_id) is a
        regular column, read via ruling_family_write_ids. Row-level
        lookups filter on the anchor (ruled 2026-12-05). Empty when
        attach_sidecar was never called."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # read through vHistorical_rulings (the `v<Table>` view
        # convention, user ruling 2026-12-19; normalization pass 2):
        # the sidecar view denormalizes the state ordinal back to the
        # register's TEXT value under its DISAMBIGUATED column name
        # `ruling_state` (the tuple's slot stays value-shaped). Views
        # carry no rowid; ordering by history_ordinal (the family PK)
        # reproduces insertion order -- the open_item-family precedent.
        sql = ("SELECT history_ordinal, ruling_name, ruling_state, ruling_body "
               "FROM hist.vHistorical_rulings WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY history_ordinal"
        return [tuple(r) for r in
                self.conn.execute(sql, args).fetchall()]

    def ruling_family_write_ids(self, history_id=None):
        """The family rows' write_id column (the double anchor's second
        half, ruled 2026-12-05) in rowid (insertion) order -- each must
        equal the request that minted its anchor main row."""
        if getattr(self, "_sidecar", None) is None:
            return []
        # walk-2 op 4: ordinal storage + registry JOIN-RENDER of the uuid
        # string (the open_item-family precedent).
        sql = ("SELECT u.uuid FROM hist.historical_rulings f "
               "JOIN hist.historical_uuids u "
               "ON u.uuid_ordinal = f.write_uuid_ordinal WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND history_ordinal=?"
            args.append(history_id)
        sql += " ORDER BY f.rowid"
        return [r[0] for r in self.conn.execute(sql, args).fetchall()]

    def ruling_admin_rows(self, history_id=None, write_id=None):
        """The sidecar's historical_ruling_admin rows as
        (history_ordinal, write_id, parent_id, extra_id) in
        rowid (insertion) order -- the ruling recording redesign's
        parentage-transfer log (ruled 2026-12-20,
        scratch/RULING_RECORDING_SPEC.md): parent = the DEPARTING
        parent (moved-from / detaching), extra = the moved-to parent
        (move) or None (detach). The `reordered` flag retired by
        op-qualifier phase 4 (ruled 2026-12-24): per-parent variance
        lives in the reorder-set PRESENCE; the verb-level aggregate
        rides the op token. NOT 1:1 with history rows (a detach fans
        out to N under
        one anchor); no history_refs mirror -- outside the full-
        bijection subject set. Base-table read with registry
        JOIN-RENDER (the view carries no rowid; ordering by rowid
        reproduces insertion order)."""
        if getattr(self, "_sidecar", None) is None:
            return []
        sql = ("SELECT f.history_ordinal, w.uuid, p.uuid AS parent_id, "
               "e.uuid AS extra_id "
               "FROM hist.historical_ruling_admin f "
               "JOIN hist.historical_uuids w "
               "ON w.uuid_ordinal = f.write_uuid_ordinal "
               "JOIN hist.historical_uuids p "
               "ON p.uuid_ordinal = f.parent_uuid_ordinal "
               "LEFT JOIN hist.historical_uuids e "
               "ON e.uuid_ordinal = f.extra_uuid_ordinal WHERE 1=1")
        args = []
        if history_id is not None:
            sql += " AND f.history_ordinal=?"
            args.append(history_id)
        if write_id is not None:
            sql += " AND w.uuid=?"
            args.append(write_id)
        sql += " ORDER BY f.rowid"
        return [tuple(r) for r in
                self.conn.execute(sql, args).fetchall()]

    def reblades(self, **where):
        # read through vReblades (the `v<Table>` view convention, user
        # ruling 2026-12-19): the view denormalizes the ordinal back to
        # the register's TEXT value under the view's DISAMBIGUATED
        # column name `reblade_kind` (the `kind` kwarg keeps the API's
        # value-level vocabulary; it filters on that column).
        sql = ("SELECT src_uuid, dst_uuid, reblade_kind, note, "
               "created FROM vReblades "
               "WHERE 1=1")
        args = []
        for col in ("src_uuid", "dst_uuid", "kind"):
            if col in where:
                colname = "reblade_kind" if col == "kind" else col
                sql += " AND %s=?" % colname
                args.append(where[col])
        return [tuple(r) for r in self.conn.execute(sql + " ORDER BY 1,2,3", tuple(args))]

    def pkeys(self, **where):
        return {(p[0], p[1], p[2]) for p in self.reblades(**where)}

    def chain_ids(self, name=None):
        # walk 2 pass C (2026-12-19): chains PK ordinalized -- read
        # through vChains (renders the uuid under the existing key).
        sql, args = "SELECT chain_id FROM vChains", ()
        if name is not None:
            sql, args = sql + " WHERE chain_name=?", (name,)
        return [r["chain_id"] for r in self.conn.execute(sql, args)]

    def intention_ids(self, name=None):
        """The intentions ids (name-filtered when supplied; the
        name is UNIQUE COLLATE NOCASE, so a name lookup yields 0 or 1)."""
        sql, args = "SELECT intention_id FROM vIntentions", ()
        if name is not None:
            sql, args = sql + " WHERE intention_name=?", (name,)
        return [r["intention_id"] for r in self.conn.execute(sql, args)]

    def section_names(self, chain_id):
        return [r["name"] for r in self.conn.execute(
            "SELECT s.intention_name AS name FROM vChain_intention_map m JOIN vIntentions s ON s.intention_id=m.intention_id "
            "WHERE m.chain_id=? ORDER BY s.intention_name COLLATE NOCASE", (chain_id,))]

    def section_no_autolink(self, name):
        r = self.conn.execute(
            "SELECT no_autolink FROM intentions WHERE intention_name=?", (name,)).fetchone()
        return r["no_autolink"] if r else None

    # -- direct inserts for spaces with no v1 write verb ---------------------
    def _now(self):
        return db.now_ns()

    def insert_open_item(self, name, state="open", text=None):
        # open_item_state_ordinal (normalization pass 1, 2026-12-19):
        # the direct-SQL fixture resolves the state VALUE to its
        # register ordinal inline (the seed ordinals are deterministic;
        # the subselect keeps the call site value-shaped).
        # walk 2 pass A (2026-12-19): open_item_id ordinalizes -- the
        # direct-SQL fixture registers the uuid into the `uuids` registry
        # first (lockstep, mirroring the mint path) and INSERTs the
        # ordinal; the helper still RETURNS the uuid string (call sites
        # stay value-shaped).
        oid, now = new_uuid7(), self._now()
        oordinal = register_uuid(self.conn, oid)
        self.conn.execute(
            "INSERT INTO open_items (open_item_uuid_ordinal,open_item_name,"
            "open_item_state_ordinal,open_item_body,created,updated) "
            "VALUES (?,?, (SELECT open_item_state_ordinal FROM open_item_states "
            "WHERE open_item_state=?), ?,?,?)",
            (oordinal, name, state, text, now, now))
        return oid

    def insert_ruling(self, name, state="active", body=None):
        # ruling_state_ordinal (normalization pass 2, 2026-12-19):
        # the direct-SQL fixture resolves the state VALUE to its
        # register ordinal inline (the seed ordinals are deterministic;
        # the subselect keeps the call site value-shaped -- the
        # open_item precedent).
        # walk 2 pass E (2026-12-19): ruling_id ordinalizes -- the
        # direct-SQL fixture registers the uuid into the `uuids`
        # registry first (lockstep, mirroring the mint path) and
        # INSERTs the ordinal; the helper still RETURNS the uuid string
        # (call sites stay value-shaped).
        rid, now = new_uuid7(), self._now()
        self.conn.execute(
            "INSERT INTO rulings (ruling_uuid_ordinal,ruling_name,ruling_state_ordinal,ruling_body,created,updated) "
            "VALUES (?,?, (SELECT ruling_state_ordinal FROM ruling_states "
            "WHERE ruling_state=?), ?,?,?)",
            (register_uuid(self.conn, rid), name, state, body, now, now))
        return rid

    def ruling_parents(self, rid):
        """A ruling's live parents (ruling_order slot order, the
        _parent_list twin for tests)."""
        # walk 2 pass E: both sides ordinalize -- the parent renders as
        # the uuid string via the uuids registry; the ruling side is
        # uuid-gated (the _ruling_parents pattern).
        return [r["parent_id"] for r in self.conn.execute(
            "SELECT p.uuid AS parent_id FROM ruling_order o "
            "JOIN uuids p ON p.uuid_ordinal = o.parent_uuid_ordinal "
            "WHERE o.ruling_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "ORDER BY o.ruling_pos, p.uuid", (rid,))]

    def ruling_slots(self, parent_id):
        """A parent's live rulings in slot order (ruling_order ruling_pos)."""
        # walk 2 pass E: the ruling side renders as uuid strings via the
        # uuids registry; the parent is uuid-gated (the _parent_list
        # pattern).
        return [r["ruling_id"] for r in self.conn.execute(
            "SELECT g.uuid AS ruling_id FROM ruling_order o "
            "JOIN uuids g ON g.uuid_ordinal = o.ruling_uuid_ordinal "
            "WHERE o.parent_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "ORDER BY o.ruling_pos", (parent_id,))]

    def insert_section(self, name, no_autolink=0):
        # walk 2 pass B (2026-12-19): intention_id ordinalizes -- the
        # direct-SQL fixture registers the uuid into the `uuids` registry
        # first (lockstep, mirroring the mint path) and INSERTs the
        # ordinal; the helper still RETURNS the uuid string (call sites
        # stay value-shaped).
        sid, now = new_uuid7(), self._now()
        self.conn.execute(
            "INSERT INTO intentions "
            "(intention_uuid_ordinal,intention_name,no_autolink,created,updated) "
            "VALUES (?,?,?,?,?)",
            (register_uuid(self.conn, sid), name, no_autolink, now, now))
        return sid
