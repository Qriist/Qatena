"""Schema bootstrap, seeded registers, UUIDv7 format/ordering (SPEC 1.1, 2)."""
import os
import shutil
import sqlite3
import tempfile
import time
import unittest

from qatena import db, schema
from qatena.uuid7 import new_uuid7
from helpers import QatenaTestCase, UUID7_RE


class Bootstrap(QatenaTestCase):
    def test_bootstrap_idempotent(self):
        schema.bootstrap(self.conn)
        schema.bootstrap(self.conn)  # second run: no error
        tables = {r["name"] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        expected = {
            "chains", "intentions", "chain_intention_map", "blades",
            "blade_order", "ruling_order", "reblades", "reblade_kinds",
            "history_refs",
            "open_item_states", "open_items", "ruling_states", "rulings",
            "autoexport_registers", "deflected_writes", "meta"}
        self.assertTrue(expected.issubset(tables))
        # the timeline lives in the sidecar file; the main db carries only
        # the 1:1 event mirror -- no `logs` table anywhere (SPEC 3.17)
        self.assertNotIn("logs", tables)
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(history_refs)")}
        self.assertEqual(
            list(cols),
            ["history_ordinal", "write_uuid_ordinal", "write_rank_ordinal",
             "subject_uuid_ordinal"])
        self.assertEqual(cols["write_uuid_ordinal"], "INTEGER")
        self.assertEqual(cols["write_rank_ordinal"], "INTEGER")
        # walk-2 pass G: the subject is a registry ordinal (FK uuids)
        self.assertEqual(cols["subject_uuid_ordinal"], "INTEGER")
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(history_refs)")}
        self.assertEqual(notnull["write_uuid_ordinal"], 1)
        self.assertEqual(notnull["write_rank_ordinal"], 1)
        self.assertEqual(notnull["subject_uuid_ordinal"], 1)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) c FROM chains").fetchone()["c"], 0)

    def test_deflected_writes_columns(self):
        # 2026-12-18 naming pass (digit-based ordinals): the dense id
        # column is deflected_write_ordinal -- NOT a UUID, never a
        # reblade endpoint; the API/render term stays "id" (deferred pass)
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(deflected_writes)")}
        self.assertEqual(
            list(cols),
            ["deflected_write_ordinal", "created", "group_id", "op",
             "args", "error", "state", "cleared_at"])
        self.assertEqual(cols["deflected_write_ordinal"], "INTEGER")

    def test_ruling_order_columns(self):
        # the fourth ordering axis (ruled 2026-12-03): the main-db slot
        # table, essentially identical to blade_order -- the parent is
        # polymorphic (chain / blade / open_item / intention), so NO FK
        # on the parent side (the uuids registry is the shared
        # namespace)
        # walk 2 pass E (2026-12-19): BOTH sides ordinalize; item 16
        # (2026-12-20): the ruling side's FK is ON DELETE CASCADE (the
        # slot rows belong to the ruling -- declarative; the verbs still
        # sweep the slots before a ruling row dies, so it never fires);
        # the parent side stays FK-less (polymorphic)
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(ruling_order)")}
        self.assertEqual(list(cols), ["parent_uuid_ordinal",
                                      "ruling_uuid_ordinal", "ruling_pos"])
        self.assertEqual(cols["parent_uuid_ordinal"], "INTEGER")
        self.assertEqual(cols["ruling_uuid_ordinal"], "INTEGER")
        self.assertEqual(cols["ruling_pos"], "INTEGER")
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(ruling_order)")}
        self.assertEqual(notnull["parent_uuid_ordinal"], 1)
        self.assertEqual(notnull["ruling_uuid_ordinal"], 1)
        self.assertEqual(notnull["ruling_pos"], 1)
        # the PK is (parent_uuid_ordinal, ruling_pos); the
        # (parent_uuid_ordinal, ruling_uuid_ordinal) pair is unique; the
        # ONLY FK is the ruling side's onto rulings (ON DELETE CASCADE)
        pk = [(r["name"], r["pk"]) for r in self.conn.execute(
            "PRAGMA table_info(ruling_order)") if r["pk"]]
        self.assertEqual(pk, [("parent_uuid_ordinal", 1), ("ruling_pos", 2)])
        fks = [tuple(r[k] for k in ("table", "from", "to", "on_delete",
                                    "on_update"))
               for r in self.conn.execute(
                   "PRAGMA foreign_key_list(ruling_order)")]
        self.assertEqual(fks, [("rulings", "ruling_uuid_ordinal",
                                "ruling_uuid_ordinal", "CASCADE",
                                "NO ACTION")])
        # the PK and the UNIQUE constraint materialize as the two
        # auto-indexes; no user-defined indexes (PRAGMA takes no bound
        # parameters: the name is from this connection's own index_list)
        got = {tuple(r["name"] for r in self.conn.execute(
                     f"PRAGMA index_info({i['name']})"))
               for i in self.conn.execute("PRAGMA index_list(ruling_order)")}
        self.assertEqual(got, {("parent_uuid_ordinal", "ruling_pos"),
                               ("parent_uuid_ordinal", "ruling_uuid_ordinal")})
        user_idx = [r["name"] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' "
            "AND tbl_name = 'ruling_order' AND name NOT LIKE 'sqlite_%'")]
        self.assertEqual(user_idx, [])

    def test_reblades_columns(self):
        # walk 2 pass F (2026-12-19): BOTH endpoint sides ordinalize --
        # each FKs onto the uuids registry (the shared namespace,
        # polymorphic endpoints); the kind side keeps its register FK
        # (normalization step 2); the PK is the triple of ordinals
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(reblades)")}
        self.assertEqual(
            list(cols),
            ["src_uuid_ordinal", "dst_uuid_ordinal", "reblade_kind_ordinal",
             "note", "created"])
        self.assertEqual(cols["src_uuid_ordinal"], "INTEGER")
        self.assertEqual(cols["dst_uuid_ordinal"], "INTEGER")
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(reblades)")}
        self.assertEqual(notnull["src_uuid_ordinal"], 1)
        self.assertEqual(notnull["dst_uuid_ordinal"], 1)
        pk = [(r["name"], r["pk"]) for r in self.conn.execute(
            "PRAGMA table_info(reblades)") if r["pk"]]
        self.assertEqual(
            pk,
            [("src_uuid_ordinal", 1), ("dst_uuid_ordinal", 2),
             ("reblade_kind_ordinal", 3)])
        fks = {r["from"]: (r["table"], r["to"]) for r in self.conn.execute(
            "PRAGMA foreign_key_list(reblades)")}
        self.assertEqual(fks, {
            "src_uuid_ordinal": ("uuids", "uuid_ordinal"),
            "dst_uuid_ordinal": ("uuids", "uuid_ordinal"),
            "reblade_kind_ordinal": ("reblade_kinds", "reblade_kind_ordinal")})


class SeededRegisters(QatenaTestCase):
    def test_reblade_kinds_exact(self):
        got = {r["reblade_kind"] for r in self.conn.execute(
            "SELECT reblade_kind FROM reblade_kinds")}
        self.assertEqual(
            got, {"name-ref", "supersedes", "part-of", "source", "see",
                  "conflict", "depends-on", "ruled-at"})

    def test_open_item_states_exact(self):
        got = {r["open_item_state"] for r in self.conn.execute("SELECT open_item_state FROM open_item_states")}
        self.assertEqual(got, {"open", "shelved", "resolved"})

    def test_ruling_states_exact(self):
        got = {r["ruling_state"] for r in self.conn.execute("SELECT ruling_state FROM ruling_states")}
        self.assertEqual(got, {"active", "corrected", "deferred", "final", "obsolete", "proposed", "rejected", "retracted", "superseded"})

    def test_registers_dense(self):
        # standing rule 2026-12-24 (NEVER hard-code a seeded ordinal):
        # the auto-assignment's DENSITY property, discovered not
        # written (max ordinal == count). NOTE: the kind/state seeds'
        # statement order is the registers' SEMANTIC order (not
        # alphabetical) -- the ordinals are internal (every consumer
        # resolves value->ordinal), so density is the property; the
        # twin's identical assignment follows structurally (the seeds
        # are the same statements in the same order).
        for table, col in (("reblade_kinds", "reblade_kind"),
                           ("open_item_states", "open_item_state"),
                           ("ruling_states", "ruling_state")):
            ord_col = col + "_ordinal"
            rows = [tuple(r) for r in self.conn.execute(
                f"SELECT {ord_col}, {col} FROM {table} ORDER BY {ord_col}")]
            self.assertEqual(rows[-1][0], len(rows),
                             f"{table}: not dense (max ordinal != count)")

    def test_uuids_placeholder_columns(self):
        # the live uuid registry (walk 2's uuid leg; born 2026-12-19 as
        # placeholder parity with the sidecar's historical_uuids --
        # user word): same shape, born empty, nothing writes it yet
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(uuids)")}
        self.assertEqual(list(cols), ["uuid_ordinal", "uuid"])
        self.assertEqual(cols["uuid_ordinal"], "INTEGER")
        self.assertEqual(cols["uuid"], "TEXT")
        pk = [r["name"] for r in self.conn.execute(
            "PRAGMA table_info(uuids)") if r["pk"]]
        self.assertEqual(pk, ["uuid_ordinal"])
        n = self.conn.execute("SELECT COUNT(*) FROM uuids").fetchone()[0]
        self.assertEqual(n, 0)


class Uuid7(QatenaTestCase):
    def test_format(self):
        for _ in range(25):
            u = new_uuid7()
            self.assertEqual(len(u), 36)
            self.assertRegex(u, UUID7_RE)
            self.assertEqual(u[14], "7")      # version nibble
            self.assertIn(u[19], "89ab")      # variant nibble

    def test_ordered_2ms_apart(self):
        # Only cross-generation ordering at a 2ms gap is asserted (not
        # within-millisecond ordering, which the layout does not guarantee).
        a = new_uuid7()
        time.sleep(0.002)
        b = new_uuid7()
        self.assertLess(a, b)


class OpenItemsFreeform(QatenaTestCase):
    """open_items freeform tracking columns (SPEC non-core DDL + bootstrap
    migration for pre-freeform vambraces)."""

    FREEFORM = (
        ("freeform_current", "INTEGER"),
        ("freeform_pending", "INTEGER"),
        ("freeform_total", "INTEGER"),
        ("freeform_next", "TEXT"),
        ("freeform_last", "TEXT"),
        ("freeform_due", "TEXT"),
        ("freeform_priority", "TEXT"),
    )

    # Pre-change open_items DDL, verbatim from git show HEAD:qatena/schema.py
    # (HEAD 7227558, before the freeform columns landed); the name column
    # re-points to `open_item_name` and the register FK to
    # `open_item_state` (the 2026-12-18 name-family rename) and the body column
# to `open_item_body` (the 2026-12-18 body-family rename) so the
    # post-migration table matches the live shape the migrations target
    # (the entity-PK `id` stays -- that rename deliberately has no
    # migration machinery). The state column re-points to
    # `open_item_state_ordinal` + the register-ordinal FK (the
    # 2026-12-19 normalization pass 1 -- the fixture registers are
    # already ordinal-shaped; the freeform migration never touches the
    # state column, the re-point keeps the fixture live-shape-
    # consistent per the established precedent)
    LEGACY_OPEN_ITEMS = """CREATE TABLE open_items (
  id      TEXT(36) NOT NULL PRIMARY KEY,
  open_item_name    TEXT    NOT NULL UNIQUE COLLATE NOCASE,
  open_item_state_ordinal INTEGER NOT NULL
    REFERENCES open_item_states(open_item_state_ordinal),
  open_item_body TEXT,
  created INTEGER NOT NULL,
  updated INTEGER NOT NULL
)"""

    def _columns(self, conn):
        return {r["name"]: r["type"] for r in conn.execute(
            "PRAGMA table_info(open_items)")}

    def test_fresh_vambrace_freeform_columns(self):
        cols = self._columns(self.conn)
        for name, decl in self.FREEFORM:
            self.assertEqual(cols.get(name), decl)

    def test_insert_without_freeform_defaults_null(self):
        self.insert_open_item("Task One")  # helper omits the seven columns
        row = self.conn.execute(
            "SELECT freeform_current, freeform_pending, freeform_total, "
            "freeform_next, freeform_last, freeform_due, "
            "freeform_priority FROM open_items").fetchone()
        self.assertEqual(
            tuple(row), (None, None, None, None, None, None, None))

    def test_legacy_db_migrates_in_place(self):
        # A db whose open_items predates the freeform columns: bootstrap
        # must add all seven in place, and a second run must no-op.
        con = db.connect(os.path.join(self._tmp, "legacy.db"))
        # the register is created in the LIVE shape (ordinal PK, the
        # 2026-12-18 normalization); bootstrap's seed INSERT is
        # ordinal-free (standing rule 2026-12-24), so the fixture's
        # seed rows are too -- the rowid auto-assigns the same dense
        # ordinals; the old name-PK register shape predates
        # the normalization and carries no migration machinery (no
        # installed base -- re-emit policy)
        con.execute(
            "CREATE TABLE open_item_states ("
            "open_item_state_ordinal INTEGER PRIMARY KEY, "
            "open_item_state TEXT NOT NULL UNIQUE)")
        con.execute(
            "INSERT INTO open_item_states (open_item_state) "
            "VALUES ('open'), ('shelved'), ('resolved')")
        con.execute(self.LEGACY_OPEN_ITEMS)
        self.assertEqual(
            [c for c in self._columns(con)],
            ["id", "open_item_name", "open_item_state_ordinal",
             "open_item_body", "created", "updated"])
        schema.bootstrap(con)
        cols = self._columns(con)
        for name, decl in self.FREEFORM:
            self.assertEqual(cols.get(name), decl)
        schema.bootstrap(con)  # second run: idempotent, no error
        self.assertEqual(self._columns(con), cols)
        con.close()

    def test_post_five_db_gains_due_priority(self):
        # A db migrated at the five-column point: it has the original five
        # freeform columns but not due/priority; bootstrap must add the
        # two in place, and a second run must no-op.
        con = db.connect(os.path.join(self._tmp, "post_five.db"))
        # the register in the LIVE shape (ordinal PK) -- see the
        # sibling test's comment (ordinal-free seed rows: standing
        # rule 2026-12-24)
        con.execute(
            "CREATE TABLE open_item_states ("
            "open_item_state_ordinal INTEGER PRIMARY KEY, "
            "open_item_state TEXT NOT NULL UNIQUE)")
        con.execute(
            "INSERT INTO open_item_states (open_item_state) "
            "VALUES ('open'), ('shelved'), ('resolved')")
        con.execute(self.LEGACY_OPEN_ITEMS)
        for name, decl in self.FREEFORM[:5]:
            con.execute(
                "ALTER TABLE open_items ADD COLUMN %s %s DEFAULT NULL"
                % (name, decl))
        cols = self._columns(con)
        self.assertNotIn("freeform_due", cols)
        self.assertNotIn("freeform_priority", cols)
        schema.bootstrap(con)
        cols = self._columns(con)
        for name, decl in self.FREEFORM:
            self.assertEqual(cols.get(name), decl)
        schema.bootstrap(con)  # second run: idempotent, no error
        self.assertEqual(self._columns(con), cols)
        con.close()


class ChainIntentionsNoAutolink(QatenaTestCase):
    """intentions.no_autolink (SPEC 5 item 2): the fresh DDL carries
    the column, and bootstrap migrates pre-flag vambraces in place."""

    # Pre-flag DDL from git show 945299d:qatena/schema.py, table name
    # re-pointed to `intentions` (the 2026-12-18 rename); the PK
    # re-points to `intention_uuid_ordinal` (walk 2 pass B, 2026-12-19:
    # the entity-PK ordinalization has no migration machinery -- no
    # installed base, re-emit policy -- so the fixture takes the CURRENT
    # shape per the orientation's LEGACY-fixture precedent; the
    # denormalized vIntentions view must resolve against the table or
    # the orientation-drop ALTER fails on the view dependency) and the
    # name column re-points to `intention_name` (the 2026-12-18
    # name-family rename) so the post-migration table matches the live
    # shape the migrations target
    LEGACY_INTENTIONS = """CREATE TABLE intentions (
  intention_uuid_ordinal INTEGER NOT NULL PRIMARY KEY,
  intention_name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  orientation TEXT    NOT NULL CHECK (orientation IN ('W', 'B')),
  created     INTEGER NOT NULL,
  updated     INTEGER NOT NULL
)"""

    def _columns(self, conn):
        return {r["name"]: r["type"] for r in conn.execute(
            "PRAGMA table_info(intentions)")}

    def test_fresh_vambrace_has_column_default_zero(self):
        cols = self._columns(self.conn)
        self.assertEqual(cols.get("no_autolink"), "INTEGER")
        self.assertNotIn("orientation", cols)
        self.insert_section("X")
        self.assertEqual(self.section_no_autolink("X"), 0)

    def test_legacy_db_migrates_in_place(self):
        # A db whose intentions predates the flag: bootstrap adds the
        # column in place, existing rows default to 0, and a second run no-ops.
        # The legacy table also carries the excised orientation column
        # (pre-2026-12-05 shape): bootstrap drops it in place too.
        con = db.connect(os.path.join(self._tmp, "legacy.db"))
        con.execute(self.LEGACY_INTENTIONS)
        now = time.time_ns()
        con.execute(
            "INSERT INTO intentions "
            "(intention_uuid_ordinal, intention_name, orientation, created, updated) "
            "VALUES (1, 'Old', 'B', ?, ?)",
            (now, now))
        self.assertNotIn("no_autolink", self._columns(con))
        self.assertIn("orientation", self._columns(con))
        schema.bootstrap(con)
        cols = self._columns(con)
        self.assertEqual(cols.get("no_autolink"), "INTEGER")
        self.assertNotIn("orientation", cols)
        self.assertEqual(con.execute(
            "SELECT no_autolink FROM intentions").fetchone()[0], 0)
        schema.bootstrap(con)  # second run: idempotent, no error
        self.assertEqual(self._columns(con), cols)
        con.close()


class OpenItemBodyOptional(QatenaTestCase):
    """The open item body (text) is OPTIONAL (SPEC freeform note, user-directed):
    a pure tracking row (name + state + freeform fields, no body) is a legitimate
    shape, so a single incremental freeform update never has to re-supply a
    massive body that tracks a single number."""

    def test_text_column_is_nullable(self):
        cols = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(open_items)")}
        self.assertEqual(cols["open_item_body"], 0)

    def test_bodyless_item_round_trips(self):
        oid = self.insert_open_item("Counter", text=None)
        # The use case: one incremental freeform update, no body involved.
        # walk 2 pass A: uuid-addressed WHERE on the live table is an
        # unqualified subselect onto the ordinal registry
        self.conn.execute(
            "UPDATE open_items SET freeform_current=? WHERE open_item_uuid_ordinal="
            "(SELECT uuid_ordinal FROM uuids WHERE uuid=?)", (7, oid))
        self.conn.commit()
        got = self.verb("get", id=oid)
        self.assertEqual(got["name"], "Counter")
        self.assertIsNone(got["text"])
        self.assertEqual(got["freeform_current"], 7)
        rec = [r for r in self.verb("list", space="open_item")["items"] if r["open_item_id"] == oid][0]
        self.assertIsNone(rec["text"])
        hits = [h for h in self.verb("search", probes=["Counter"])["hits"] if h["id"] == oid]
        self.assertEqual([h["space"] for h in hits], ["open_item"])


class SidecarDdl(unittest.TestCase):
    """The per-vambrace history sidecar DDL (SPEC 3.17, three-id model):
    the `history` event table (history_ordinal + write_id +
    write_rank_ordinal per event, no `id`/`log_id` anywhere) and the genesis
    kind CHECK
    accepting the three birth kinds (the regenesis row itself is minted
    only by the deferred rewind)."""

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="qatena-schemasc-")
        self.conn = db.connect(os.path.join(self._tmp, "k.history.db"))
        schema.bootstrap_sidecar(self.conn)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_history_columns(self):
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(history)")}
        # Phase 3 condensation: IDENTITY-ONLY -- the field / old_val /
        # new_val value slots are DROPPED
        self.assertEqual(
            list(cols),
            ["history_ordinal", "write_uuid_ordinal", "write_rank_ordinal",
             "op_id", "subject_uuid_ordinal", "timestamp"])
        self.assertEqual(cols["write_uuid_ordinal"], "INTEGER")
        self.assertEqual(cols["write_rank_ordinal"], "INTEGER")
        # walk-2 pass G: the subject is a registry ordinal (FK
        # historical_uuids)
        self.assertEqual(cols["subject_uuid_ordinal"], "INTEGER")
        # walk-2 pass H: the op is a register ordinal (FK
        # historical_ops) -- the timeline-FK shape
        self.assertEqual(cols["op_id"], "INTEGER")
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'history'").fetchone()["sql"]
        self.assertIn("REFERENCES historical_ops(op_id)", sql)
        self.assertNotIn("id", cols)
        self.assertNotIn("log_id", cols)
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(history)")}
        self.assertEqual(notnull["write_uuid_ordinal"], 1)
        self.assertEqual(notnull["write_rank_ordinal"], 1)
        self.assertEqual(notnull["op_id"], 1)
        self.assertEqual(notnull["subject_uuid_ordinal"], 1)
        self.assertNotIn("field", cols)
        self.assertNotIn("old_val", cols)
        self.assertNotIn("new_val", cols)
        self.assertEqual(notnull["timestamp"], 1)

    def test_history_indexes_kept(self):
        names = {r["name"] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'")}
        self.assertIn("idx_history_subject_uuid", names)
        self.assertIn("idx_history_write_uuid_ordinal", names)
        # the event table is the ONLY revision-shaped table: the retired
        # names are gone from the sidecar too
        self.assertNotIn("revisions", {r["name"] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")})

    # Pre-rename history DDL (the 2026-12-06 rename's before-shape),
    # verbatim: the event table carried `created`; the index referenced it.
    LEGACY_HISTORY_DDL = """CREATE TABLE history (
  history_id  INTEGER PRIMARY KEY,
  write_id    TEXT(36) NOT NULL,
  write_index INTEGER NOT NULL,
  op          TEXT NOT NULL,
  uuid        TEXT(36) NOT NULL,
  field       TEXT NOT NULL,
  old_val     TEXT,
  new_val     TEXT,
  created     INTEGER NOT NULL
)"""
    LEGACY_HISTORY_INDEX = (
        "CREATE INDEX idx_history_uuid ON history (uuid, field, created)")

    def test_legacy_sidecar_renames_created_to_timestamp(self):
        # A sidecar whose history table predates the 2026-12-06 rename:
        # migrate_history_timestamp renames the column in place, carrying
        # the stored values AND the index reference along; a second run
        # no-ops. genesis keeps its own `created` (not touched here).
        con = db.connect(os.path.join(self._tmp, "legacy.history.db"))
        con.execute(self.LEGACY_HISTORY_DDL)
        con.execute(self.LEGACY_HISTORY_INDEX)
        con.execute(
            "INSERT INTO history (history_id, write_id, write_index, op, "
            "uuid, field, old_val, new_val, created) "
            "VALUES (1, 'w', 1, 'chain / put', 'u', 'name', NULL, 'A', 123)")
        cols = {r["name"] for r in con.execute("PRAGMA table_info(history)")}
        self.assertIn("created", cols)
        self.assertNotIn("timestamp", cols)
        schema.migrate_history_timestamp(con, "")
        cols = {r["name"] for r in con.execute("PRAGMA table_info(history)")}
        self.assertNotIn("created", cols)
        self.assertIn("timestamp", cols)
        # the stored value traveled with the rename
        self.assertEqual(
            con.execute(
                "SELECT timestamp FROM history WHERE history_id = 1"
            ).fetchone()[0], 123)
        # RENAME COLUMN rewrote the index reference
        idx_sql = con.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' "
            "AND name = 'idx_history_uuid'").fetchone()["sql"]
        self.assertIn("timestamp", idx_sql)
        self.assertNotIn("created", idx_sql)
        # second run: idempotent, no error
        schema.migrate_history_timestamp(con, "")
        con.close()

    def test_genesis_columns(self):
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(genesis)")}
        self.assertEqual(list(cols), ["kind", "detail", "history_ordinal", "created"])
        self.assertNotIn("log_id", cols)
        self.assertNotIn("id", cols)

    def test_genesis_check_accepts_the_three_birth_kinds(self):
        for kind in ("equip", "acquire", "regenesis"):
            self.conn.execute(
                "INSERT INTO genesis (kind, detail, history_ordinal, created) "
                "VALUES (?, NULL, 1, 1)", (kind,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO genesis (kind, detail, history_ordinal, created) "
                "VALUES ('wibble', NULL, 1, 1)")

    def test_historical_blade_moves_columns(self):
        # the move-landing family (user ruling 2026-12-26): ONE row per
        # blade_move -- the destination chain + the RESOLVED landing
        # index. PK+FK on history_ordinal (the 1:1 table is
        # self-describing -- the historical_blade_inserts precedent).
        # The blade rides the anchor row's subject; the source chain
        # re-derives from the live data at replay. The blade-order twin
        # (historical_blade_order) is DROPPED in the same ruling.
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_blade_moves)")}
        self.assertEqual(
            list(cols), ["history_ordinal",
                         "dst_chain_uuid_ordinal", "move_at_index"])
        self.assertEqual(cols["history_ordinal"], "INTEGER")
        self.assertEqual(cols["dst_chain_uuid_ordinal"], "INTEGER")
        self.assertEqual(cols["move_at_index"], "INTEGER")
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(historical_blade_moves)")}
        # history_ordinal reports notnull=0: a bare INTEGER PRIMARY KEY
        # (the rowid alias) -- the historical_blades DDL precedent; PK
        # uniqueness carries the constraint
        self.assertEqual(notnull["history_ordinal"], 0)
        self.assertEqual(notnull["dst_chain_uuid_ordinal"], 1)
        self.assertEqual(notnull["move_at_index"], 1)
        pk = [r["name"] for r in self.conn.execute(
            "PRAGMA table_info(historical_blade_moves)") if r["pk"]]
        self.assertEqual(pk, ["history_ordinal"])
        fk = [r for r in self.conn.execute(
            "PRAGMA foreign_key_list(historical_blade_moves)")]
        self.assertEqual([(r[2], r[3], r[4]) for r in fk],
                         [("history", "history_ordinal", "history_ordinal")])
        # the denormalized view renders the dst chain + the anchor's
        # subject (the blade) as uuid strings + the index as-is
        view = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'view' "
            "AND name = 'vHistorical_blade_moves'").fetchone()
        self.assertIsNotNone(view)
        # the blade-order twin is GONE (dropped, user ruling 2026-12-26)
        gone = self.conn.execute(
            "SELECT name FROM sqlite_master "
            "WHERE name IN ('historical_blade_order', "
            "'vHistorical_blade_order')").fetchone()
        self.assertIsNone(gone)

    def test_historical_blade_inserts_columns(self):
        # the mid-chain-insert argument family (user ruling 2026-12-26):
        # ONE row per reordered blade_insert -- the insert position
        # argument verbatim. PK+FK on history_ordinal (the 1:1 table is
        # self-describing -- the historical_blades precedent); the
        # chain/blade endpoints are NOT repeated (they JOIN off the
        # historical_blades family row at the same history_ordinal).
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_blade_inserts)")}
        self.assertEqual(
            list(cols), ["history_ordinal",
                         "insert_at_index"])
        self.assertEqual(cols["history_ordinal"], "INTEGER")
        self.assertEqual(cols["insert_at_index"], "INTEGER")
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(historical_blade_inserts)")}
        # history_ordinal reports notnull=0: a bare INTEGER PRIMARY KEY
        # (the rowid alias) -- the historical_blades DDL precedent; PK
        # uniqueness carries the constraint
        self.assertEqual(notnull["history_ordinal"], 0)
        self.assertEqual(notnull["insert_at_index"], 1)
        pk = [r["name"] for r in self.conn.execute(
            "PRAGMA table_info(historical_blade_inserts)") if r["pk"]]
        self.assertEqual(pk, ["history_ordinal"])
        fk = [r for r in self.conn.execute(
            "PRAGMA foreign_key_list(historical_blade_inserts)")]
        self.assertEqual([(r[2], r[3], r[4]) for r in fk],
                         [("history", "history_ordinal", "history_ordinal")])
        # the denormalized view renders the family row's endpoints as uuid
        # strings + the argument as-is (view convention, the x_id ruling)
        view = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'view' "
            "AND name = 'vHistorical_blade_inserts'").fetchone()
        self.assertIsNotNone(view)

    def test_historical_ruling_order_dropped(self):
        # the ruling-order twin is RETIRED AND DROPPED (user ruling
        # 2026-12-26, pass 5): the multi-pass ruling build retired its
        # faces per verb (put -> admin; move/detach/delete reorder sets
        # retired); ZERO writers remained -- the table + its view are
        # gone. The LIVE ruling_order + its slot mechanics are
        # unaffected (the fourth ordering axis lives on the live side).
        gone = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE name IN "
            "('historical_ruling_order', 'vHistorical_ruling_order')"
        ).fetchall()
        self.assertEqual(gone, [])

    def test_historical_vambrace_ops_columns(self):
        # the vambrace-ops family table (Phase 2 visit 1, ruled
        # 2026-12-05): one row per claiming history row of the vambrace
        # ops (equip / acquire / the saga rows; regenesis when the
        # deferred rewind lands) -- WIDE, new-value-only columns
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_vambrace_ops)")}
        self.assertEqual(
            list(cols), ["history_ordinal", "source_uuid", "saga"])
        self.assertEqual(cols["history_ordinal"], "INTEGER")
        self.assertEqual(cols["source_uuid"], "TEXT")
        self.assertEqual(cols["saga"], "TEXT")

    def test_historical_vambrace_ops_pk_and_fk(self):
        # history_ordinal is the PK (1:1 with the claiming history row) and
        # the DDL carries the FK onto the sidecar's history
        pk = [r["name"] for r in self.conn.execute(
            "PRAGMA table_info(historical_vambrace_ops)") if r["pk"]]
        self.assertEqual(pk, ["history_ordinal"])
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_vambrace_ops'").fetchone()["sql"]
        self.assertIn("REFERENCES history(history_ordinal)", sql)

    def test_historical_intentions_columns(self):
        # the intention-entity family table (Phase 2 visit 3, ruled
        # 2026-12-06): the wide snapshot -- intention_name + no_autolink are the
        # row's ENTIRE content surface; the subject uuid rides the
        # anchor row ("derived on the JOIN walk"), so no intention_id.
        # The name moved to an ordinal (content normalization walk 1,
        # pass 3, ruled 2026-12-19): intention_name ->
        # intention_name_ordinal riding the existing historical_freeform
        # register; NO FK -- the history-car rule
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_intentions)")}
        # the write_uuid_ordinal column DROPPED (user ruling
        # 2026-12-27): write_id derives off the anchor history row
        self.assertEqual(
            list(cols),
            ["history_ordinal", "intention_name_ordinal",
             "no_autolink"])
        self.assertEqual(cols["intention_name_ordinal"], "INTEGER")
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(historical_intentions)")}
        self.assertEqual(notnull["intention_name_ordinal"], 1)
        self.assertEqual(notnull["no_autolink"], 1)
        # intention_name_ordinal carries NO FK (verb-aware -- the
        # history-car rule)
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_intentions'").fetchone()["sql"]
        self.assertNotIn("REFERENCES historical_freeform", sql)
        self.assertNotIn("REFERENCES historical_uuids", sql)

    def test_historical_intentions_pk_and_fk(self):
        # history_ordinal is the PK (1:1 with the claiming history row) and
        # the DDL carries the FK onto the sidecar's history
        pk = [r["name"] for r in self.conn.execute(
            "PRAGMA table_info(historical_intentions)") if r["pk"]]
        self.assertEqual(pk, ["history_ordinal"])
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_intentions'").fetchone()["sql"]
        self.assertIn("REFERENCES history(history_ordinal)", sql)

    def test_historical_chain_intention_map_columns(self):
        # the membership-event family table (Phase 2 visit 3, the detach
        # visit): the chain endpoint of every `intention / detach` row
        # (the subject is the INTENTION -- the anchor's uuid, ruling
        # 2026-12-06 -- so the table carries the NON-subject endpoint
        # only; the user-penned DDL minus intention_id)
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_chain_intention_map)")}
        # the write_uuid_ordinal column DROPPED (user ruling
        # 2026-12-27): write_id derives off the anchor history row
        self.assertEqual(
            list(cols), ["history_ordinal",
                         "chain_uuid_ordinal"])
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(historical_chain_intention_map)")}
        self.assertEqual(notnull["chain_uuid_ordinal"], 1)

    def test_historical_chain_intention_map_pk_and_fk(self):
        pk = [r["name"] for r in self.conn.execute(
            "PRAGMA table_info(historical_chain_intention_map)") if r["pk"]]
        self.assertEqual(pk, ["history_ordinal"])
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_chain_intention_map'").fetchone()["sql"]
        self.assertIn("REFERENCES history(history_ordinal)", sql)

    def test_historical_chains_columns(self):
        # the chain-header family table (Phase 2 visit 4, ruled
        # 2026-12-06): the WIDE SNAPSHOT -- the post-put name is the
        # row's ENTIRE content surface; the subject uuid rides the
        # anchor row ("derived on the JOIN walk"), so no chain_id.
        # The name moved to an ordinal (content normalization walk 1,
        # pass 4, ruled 2026-12-19): chain_name ->
        # chain_name_ordinal riding the existing historical_freeform
        # register; NO FK -- the history-car rule
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_chains)")}
        # the write_uuid_ordinal column DROPPED (user ruling
        # 2026-12-27): write_id derives off the anchor history row
        self.assertEqual(list(cols),
                         ["history_ordinal",
                          "chain_name_ordinal"])
        self.assertEqual(cols["chain_name_ordinal"], "INTEGER")
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(historical_chains)")}
        self.assertEqual(notnull["chain_name_ordinal"], 1)
        # chain_name_ordinal carries NO FK (verb-aware -- the
        # history-car rule)
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_chains'").fetchone()["sql"]
        self.assertNotIn("REFERENCES historical_freeform", sql)
        self.assertNotIn("REFERENCES historical_uuids", sql)

    def test_historical_chains_pk_and_fk(self):
        # history_ordinal is the PK (1:1 with the claiming history row) and
        # the DDL carries the FK onto the sidecar's history
        pk = [r["name"] for r in self.conn.execute(
            "PRAGMA table_info(historical_chains)") if r["pk"]]
        self.assertEqual(pk, ["history_ordinal"])
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_chains'").fetchone()["sql"]
        self.assertIn("REFERENCES history(history_ordinal)", sql)

    def test_historical_blades_columns(self):
        # the blade family table (Phase 2 visit 5, ruled 2026-12-07):
        # the live blades value-address mirror -- the endpoints; every
        # claiming blade history row gets
        # exactly one family row. The body moved to an ordinal
        # (content normalization walk 1, pass 2, ruled 2026-12-19):
        # blade_body -> blade_body_ordinal riding the existing
        # historical_freeform register; NO FK -- the history-car rule.
        # The `reordered` flag is RETIRED (op-qualifier phase 4, ruled
        # 2026-12-24): the twin-firing variance rides the op token.
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_blades)")}
        # the write_uuid_ordinal column DROPPED (user ruling
        # 2026-12-27): write_id derives off the anchor history row
        # walk 2 pass D (2026-12-19): the blade side ordinalized --
        # blade_uuid_ordinal, NO FK (the history-car rule)
        self.assertEqual(
            list(cols),
            ["history_ordinal", "chain_uuid_ordinal",
             "blade_uuid_ordinal",
             "blade_body_ordinal",
             "blade_epithet_ordinal"])
        self.assertEqual(cols["chain_uuid_ordinal"], "INTEGER")
        self.assertEqual(cols["blade_uuid_ordinal"], "INTEGER")
        self.assertEqual(cols["blade_body_ordinal"], "INTEGER")
        # the epithet post-image (user ruling 2026-12-28)
        self.assertEqual(cols["blade_epithet_ordinal"], "INTEGER")
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(historical_blades)")}
        self.assertEqual(notnull["chain_uuid_ordinal"], 1)
        self.assertEqual(notnull["blade_uuid_ordinal"], 1)
        self.assertEqual(notnull["blade_body_ordinal"], 1)
        # NULLable -- NULL is the ABSENT sentinel
        self.assertEqual(notnull["blade_epithet_ordinal"], 0)
        # blade_body_ordinal carries NO FK (verb-aware -- the
        # history-car rule)
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_blades'").fetchone()["sql"]
        self.assertNotIn("REFERENCES historical_freeform", sql)
        self.assertNotIn("REFERENCES historical_uuids", sql)

    def test_historical_blades_pk_and_fk(self):
        # history_ordinal is the PK (1:1 with the claiming history row) and
        # the DDL carries the FK onto the sidecar's history
        pk = [r["name"] for r in self.conn.execute(
            "PRAGMA table_info(historical_blades)") if r["pk"]]
        self.assertEqual(pk, ["history_ordinal"])
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_blades'").fetchone()["sql"]
        self.assertIn("REFERENCES history(history_ordinal)", sql)

    def test_historical_reblades_columns(self):
        # the reblade family table (Phase 2 visit 6, ruled 2026-12-09):
        # the FLOOR shape for all reblades -- the kind ordinal (the field,
        # moved off the row; normalization step 2, ruled 2026-12-18:
        # the row carries reblade_kind_ordinal, FK onto the sidecar's
        # self-contained register) + the non-subject endpoint (the
        # subject = src rides the anchor) + the polymorphic note ordinal
        # (content normalization walk 1, pass 1, ruled 2026-12-19:
        # note -> note_ordinal; reblade rows point at historical_freeform,
        # moved ruled-at rows at historical_uuids; NO FK -- the
        # history-car rule); every claiming reblade history row gets
        # exactly one family row
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_reblades)")}
        # the write_uuid_ordinal column DROPPED (user ruling
        # 2026-12-27): write_id derives off the anchor history row
        self.assertEqual(
            list(cols),
            ["history_ordinal", "reblade_kind_ordinal",
             "dst_uuid_ordinal", "note_ordinal"])
        self.assertEqual(cols["reblade_kind_ordinal"], "INTEGER")
        # walk 2 pass F (2026-12-19): the dst endpoint ordinalizes --
        # INTEGER, NO FK (the history-car rule; the sidecar resolves via
        # the sidecar registry at the dispatch boundary)
        self.assertEqual(cols["dst_uuid_ordinal"], "INTEGER")
        self.assertEqual(cols["note_ordinal"], "INTEGER")
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(historical_reblades)")}
        self.assertEqual(notnull["reblade_kind_ordinal"], 1)
        self.assertEqual(notnull["dst_uuid_ordinal"], 1)
        self.assertEqual(notnull["note_ordinal"], 0)
        # the FK onto the sidecar's OWN kinds register (the
        # self-contained-lookup pattern); note_ordinal carries NO FK
        # (polymorphic + verb-aware -- the history-car rule)
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_reblades'").fetchone()["sql"]
        self.assertIn(
            "REFERENCES historical_reblade_kinds(reblade_kind_ordinal)", sql)
        self.assertNotIn("REFERENCES historical_freeform", sql)
        self.assertNotIn("REFERENCES historical_uuids", sql)

    def test_historical_freeform_columns(self):
        # the freeform register (content normalization walk 1, pass 1,
        # ruled 2026-12-19; STRICT+ANY re-pointed the same day,
        # user-ratified): ONE raw register for everything the user
        # passes; born empty (no seeds); deliberate FK-less shape
        # (the history-car rule). The value column is ANY (no
        # affinity -- values store AS-IS with their SQLite storage
        # class; NULL prohibited by NOT NULL) on a STRICT table, with
        # storage-class-sensitive uniqueness via the expression index.
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_freeform)")}
        self.assertEqual(list(cols),
                         ["freeform_ordinal", "freeform_value"])
        self.assertEqual(cols["freeform_ordinal"], "INTEGER")
        self.assertEqual(cols["freeform_value"], "ANY")
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(historical_freeform)")}
        self.assertEqual(notnull["freeform_value"], 1)
        pk = [r["name"] for r in self.conn.execute(
            "PRAGMA table_info(historical_freeform)") if r["pk"]]
        self.assertEqual(pk, ["freeform_ordinal"])
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_freeform'").fetchone()["sql"]
        self.assertNotIn("REFERENCES", sql)
        # STRICT table (user-ratified 2026-12-19): the DDL carries the
        # STRICT suffix -- values of a foreign storage class in the ANY
        # column are rejected, not coerced
        self.assertIn("STRICT", sql)
        # the storage-class-sensitive uniqueness index exists
        idx = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'index' "
            "AND name = 'ux_historical_freeform_value'").fetchone()
        self.assertIsNotNone(idx)
        self.assertIn("typeof(freeform_value)", idx["sql"])
        # born empty -- no seeds
        n = self.conn.execute(
            "SELECT COUNT(*) FROM historical_freeform").fetchone()[0]
        self.assertEqual(n, 0)

    def test_historical_freeform_strict_any_behavior(self):
        # the STRICT+ANY register's behavior (user-ratified 2026-12-19):
        # values store AS-IS (no affinity coercion); uniqueness is
        # STORAGE-CLASS-SENSITIVE -- INTEGER 5 / REAL 5.0 / TEXT '5' are
        # DISTINCT registrations; within a class, normal equality
        # (re-registration of the same class+value is a no-op via the
        # resolver's INSERT OR IGNORE shape)
        ins = ("INSERT OR IGNORE INTO historical_freeform "
               "(freeform_value) VALUES (?)")
        self.conn.execute(ins, (5,))       # INTEGER
        self.conn.execute(ins, (5.0,))     # REAL -- distinct
        self.conn.execute(ins, ("5",))     # TEXT -- distinct
        self.conn.execute(ins, (5,))       # duplicate class+value -- no-op
        self.conn.execute(ins, ("5",))     # duplicate -- no-op
        got = [(r["freeform_ordinal"], r["freeform_value"])
               for r in self.conn.execute(
                   "SELECT freeform_ordinal, freeform_value "
                   "FROM historical_freeform ORDER BY freeform_ordinal")]
        self.assertEqual(len(got), 3)
        # the stored classes survive AS-IS (ANY = no affinity)
        classes = [r["t"] for r in self.conn.execute(
            "SELECT typeof(freeform_value) AS t FROM historical_freeform "
            "ORDER BY freeform_ordinal")]
        self.assertEqual(classes, ["integer", "real", "text"])
        # the registration lookup the resolver mirrors: typeof()-gated
        hit = self.conn.execute(
            "SELECT freeform_ordinal FROM historical_freeform "
            "WHERE typeof(freeform_value) = 'text' "
            "AND freeform_value = '5'").fetchone()
        self.assertIsNotNone(hit)
        self.assertEqual(hit["freeform_ordinal"], got[2][0])

    def test_historical_uuids_columns(self):
        # the uuid registry (content normalization walk 1, pass 1;
        # born for the move-note datum, walk 2 extends it): deliberate
        # FK-less shape (the history-car rule)
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_uuids)")}
        self.assertEqual(list(cols), ["uuid_ordinal", "uuid"])
        self.assertEqual(cols["uuid_ordinal"], "INTEGER")
        self.assertEqual(cols["uuid"], "TEXT")
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(historical_uuids)")}
        self.assertEqual(notnull["uuid"], 1)
        pk = [r["name"] for r in self.conn.execute(
            "PRAGMA table_info(historical_uuids)") if r["pk"]]
        self.assertEqual(pk, ["uuid_ordinal"])
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_uuids'").fetchone()["sql"]
        self.assertNotIn("REFERENCES", sql)
        # born empty -- no seeds
        n = self.conn.execute(
            "SELECT COUNT(*) FROM historical_uuids").fetchone()[0]
        self.assertEqual(n, 0)

    def test_historical_reblade_kinds_columns_and_seed(self):
        # the sidecar's self-contained kinds register (normalization
        # step 2, ruled 2026-12-18): same 8 seeds / ordinals as the
        # live register, seeded directly at bootstrap
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_reblade_kinds)")}
        self.assertEqual(list(cols),
                         ["reblade_kind_ordinal", "reblade_kind"])
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(historical_reblade_kinds)")}
        self.assertEqual(notnull["reblade_kind"], 1)
        # membership, ORDER-FREE (standing rule 2026-12-24 + the
        # order-irrelevance clarification: the ordinals are INTERNAL;
        # a seed reorder changes only the assignment)
        got = {r["reblade_kind"] for r in self.conn.execute(
            "SELECT reblade_kind FROM historical_reblade_kinds")}
        self.assertEqual(got, {"name-ref", "supersedes", "part-of", "source",
                               "see", "conflict", "depends-on", "ruled-at"})

    def test_historical_ops_columns_and_seed(self):
        # the sidecar's self-contained op register (walk-2 pass H):
        # seeded at bootstrap over the CLOSED verb vocabulary with
        # AUTO-ASSIGNED dense ordinals (phase 3 seed surgery: the INSERT
        # carries values only -- the rowid numbers in statement order);
        # history.op_id FKs onto it
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_ops)")}
        self.assertEqual(list(cols),
                         ["op_id", "op_class", "op_action", "op_qualifier"])
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(historical_ops)")}
        self.assertEqual(notnull["op_class"], 1)
        self.assertEqual(notnull["op_action"], 1)
        self.assertEqual(notnull["op_qualifier"], 1)
        pk = [r["name"] for r in self.conn.execute(
            "PRAGMA table_info(historical_ops)") if r["pk"]]
        self.assertEqual(pk, ["op_id"])
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_ops'").fetchone()["sql"]
        self.assertIn("UNIQUE (op_class, op_action, op_qualifier)", sql)
        n = self.conn.execute(
            "SELECT COUNT(*) FROM historical_ops").fetchone()[0]
        self.assertEqual(n, 28)
        # membership, ORDER-FREE (standing rule 2026-12-24 + the
        # order-irrelevance clarification, same day: the ordinals are
        # INTERNAL -- nothing cares about the ordinal or the sort; a
        # seed reorder changes only the assignment, never
        # correctness). The full closed vocabulary as a SET -- it
        # subsumes the dropped-base pins (phase 3 + phase 4 surgeries:
        # the base ruling/put + the ordering verbs' bases are absent;
        # blade / delete's + blade / move's + ruling / move's +
        # ruling / detach's + ruling / delete's bases are RESTORED --
        # user rulings 2026-12-26)
        # and the qualified pins
        got = {(r["op_class"], r["op_action"], r["op_qualifier"])
               for r in self.conn.execute(
                   "SELECT op_class, op_action, op_qualifier "
                   "FROM historical_ops")}
        self.assertEqual(got, {
            ("blade", "delete", ""),
            ("blade", "edit", ""),
            ("blade", "insert", "reordered"), ("blade", "insert", "simple"),
            ("blade", "move", ""),
            ("chain", "delete", ""), ("chain", "merge", ""),
            ("chain", "put", ""), ("chain", "split", ""),
            ("intention", "attach", ""), ("intention", "delete", ""),
            ("intention", "detach", ""), ("intention", "move", ""),
            ("intention", "put", ""), ("intention", "rename", ""),
            ("open_item", "delete", ""), ("open_item", "put", ""),
            ("reblade", "delete", ""), ("reblade", "put", ""),
            ("ruling", "delete", ""),
            ("ruling", "detach", ""),
            ("ruling", "move", ""),
            ("ruling", "put", "body"), ("ruling", "put", "full"),
            ("ruling", "put", "parent"),
            ("vambrace", "acquire", ""), ("vambrace", "equip", ""),
            ("vambrace", "saga", "")})

    def test_sidecar_registers_dense(self):
        # standing rule 2026-12-24 (NEVER hard-code a seeded ordinal)
        # + the order-irrelevance clarification (same day): the
        # ordinals are INTERNAL -- nothing cares about the ordinal or
        # the sort. The one order-independent property the seeds
        # guarantee: DENSITY (max ordinal == count). Membership is
        # pinned value-shaped elsewhere; a seed reorder changes only
        # the assignment, never correctness.
        for table, ord_col, val_cols in (
                ("historical_reblade_kinds", "reblade_kind_ordinal",
                 ("reblade_kind",)),
                ("historical_open_item_states", "open_item_state_ordinal",
                 ("open_item_state",)),
                ("historical_ruling_states", "ruling_state_ordinal",
                 ("ruling_state",)),
                ("historical_ops", "op_id",
                 ("op_class", "op_action", "op_qualifier"))):
            cols = ", ".join([ord_col] + list(val_cols))
            rows = [tuple(r) for r in self.conn.execute(
                f"SELECT {cols} FROM {table} ORDER BY {ord_col}")]
            self.assertEqual(rows[-1][0], len(rows),
                             f"{table}: not dense (max ordinal != count)")

    def test_historical_reblades_pk_and_fk(self):
        # history_ordinal is the PK (1:1 with the claiming history row) and
        # the DDL carries the FK onto the sidecar's history
        pk = [r["name"] for r in self.conn.execute(
            "PRAGMA table_info(historical_reblades)") if r["pk"]]
        self.assertEqual(pk, ["history_ordinal"])
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_reblades'").fetchone()["sql"]
        self.assertIn("REFERENCES history(history_ordinal)", sql)

    def test_historical_rulings_columns(self):
        # the ruling family table (Phase 2 visit 7, ruled 2026-12-18):
        # the WIDE SNAPSHOT (the open_item precedent) of the ruling's
        # content surface -- fed by `ruling / put` CONTENT rows ONLY
        # (the ruled-at edge payloads ride historical_reblades, F5
        # UNIFIED); every claiming content history row gets exactly
        # one family row. Content normalization walk 1 pass 6 (ruled
        # 2026-12-19): the name + body ride the STRICT+ANY
        # historical_freeform via verb-aware ordinals
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_rulings)")}
        # the write_uuid_ordinal column DROPPED (user ruling
        # 2026-12-27): write_id derives off the anchor history row
        self.assertEqual(
            list(cols),
            ["history_ordinal", "ruling_name_ordinal",
             "ruling_state_ordinal", "ruling_body_ordinal"])
        self.assertEqual(cols["ruling_name_ordinal"], "INTEGER")
        self.assertEqual(cols["ruling_state_ordinal"], "INTEGER")
        self.assertEqual(cols["ruling_body_ordinal"], "INTEGER")
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(historical_rulings)")}
        self.assertEqual(notnull["ruling_name_ordinal"], 1)
        self.assertEqual(notnull["ruling_state_ordinal"], 1)
        self.assertEqual(notnull["ruling_body_ordinal"], 0)
        # the FK onto the sidecar's OWN states register (the
        # self-contained-lookup pattern; normalization pass 2,
        # ruled 2026-12-19); the name + body ordinals carry NO FK
        # (verb-aware freeform -- the history-car rule)
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_rulings'").fetchone()["sql"]
        self.assertIn(
            "REFERENCES historical_ruling_states(ruling_state_ordinal)", sql)
        self.assertNotIn("REFERENCES historical_freeform", sql)

    def test_historical_ruling_states_columns_and_seed(self):
        # the sidecar's self-contained states register (normalization
        # pass 2, ruled 2026-12-19): same 4 seeds / ordinals as the
        # live register, seeded directly at bootstrap
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_ruling_states)")}
        self.assertEqual(list(cols),
                         ["ruling_state_ordinal", "ruling_state"])
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(historical_ruling_states)")}
        self.assertEqual(notnull["ruling_state"], 1)
        # membership, ORDER-FREE (standing rule 2026-12-24 + the
        # order-irrelevance clarification: the ordinals are INTERNAL)
        got = {r["ruling_state"] for r in self.conn.execute(
            "SELECT ruling_state FROM historical_ruling_states")}
        self.assertEqual(got, {"active", "corrected", "deferred", "final", "obsolete", "proposed", "rejected", "retracted", "superseded"})

    def test_historical_rulings_pk_and_fk(self):
        # history_ordinal is the PK (1:1 with the claiming history row) and
        # the DDL carries the FK onto the sidecar's history
        pk = [r["name"] for r in self.conn.execute(
            "PRAGMA table_info(historical_rulings)") if r["pk"]]
        self.assertEqual(pk, ["history_ordinal"])
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_rulings'").fetchone()["sql"]
        self.assertIn("REFERENCES history(history_ordinal)", sql)

    def test_historical_chain_merges_columns(self):
        # the merge family table (field sweep gap-fix, ruled 2026-12-18,
        # option A): ONE payload column per merge -- the survivor's
        # uuid (the `chain_merge.into` parameter, whose pre-stamp
        # value-slot carrier died with the 2026-12-07 COMPLETE flip:
        # the driver is stamped, the merge is twin-exempt, the
        # ruling-order twin fires only on a relink change). The subject
        # (the fold) rides the anchor row's uuid -- never repeated.
        # The ROW SET is unchanged (the driver remains the merge's ONLY
        # history row); one family row per merge via the history_ordinal PK.
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_chain_merges)")}
        # the write_uuid_ordinal column DROPPED (user ruling
        # 2026-12-27): write_id derives off the anchor history row
        self.assertEqual(
            list(cols),
            ["history_ordinal", "into_uuid_ordinal"])
        self.assertEqual(cols["into_uuid_ordinal"], "INTEGER")
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(historical_chain_merges)")}
        self.assertEqual(notnull["into_uuid_ordinal"], 1)

    def test_historical_chain_merges_pk_and_fk(self):
        # history_ordinal is the PK (1:1 with the claiming driver row) and
        # the DDL carries the FK onto the sidecar's history
        pk = [r["name"] for r in self.conn.execute(
            "PRAGMA table_info(historical_chain_merges)") if r["pk"]]
        self.assertEqual(pk, ["history_ordinal"])
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_chain_merges'").fetchone()["sql"]
        self.assertIn("REFERENCES history(history_ordinal)", sql)

    def test_historical_open_items_columns(self):
        # the open_item family table (Phase 2 visit 2, ruled 2026-12-05;
        # content normalization walk 1 pass 5, ruled 2026-12-19): the
        # WIDE SNAPSHOT with the NINE content columns EXCEPT state
        # ordinalized -- every content value rides historical_freeform
        # as a verb-aware ordinal (NO FKs, the history-car rule); state
        # keeps its seeded-register ordinal (pass 1). history_ordinal is
        # the PK (1:1 with the claiming put row); the DDL carries the FK
        # onto the states register; the PK carries REFERENCES history
        # like every sibling family table (added 2026-12-22 -- the
        # 2026-12-18 ruling CORRECTED: "yeah that's fine" intended the
        # FK to be ADDED; the original record took the negative read).
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(historical_open_items)")}
        self.assertEqual(
            list(cols),
            ["history_ordinal",
             "open_item_name_ordinal", "open_item_state_ordinal",
             "open_item_body_ordinal",
             "freeform_current_ordinal", "freeform_pending_ordinal",
             "freeform_total_ordinal", "freeform_next_ordinal",
             "freeform_last_ordinal", "freeform_due_ordinal",
             "freeform_priority_ordinal"])
        # the write_uuid_ordinal column DROPPED (user ruling
        # 2026-12-27); EVERY column is now INTEGER
        for name in cols:
            self.assertEqual(cols[name], "INTEGER", name)
        pk = [r["name"] for r in self.conn.execute(
            "PRAGMA table_info(historical_open_items)") if r["pk"]]
        self.assertEqual(pk, ["history_ordinal"])
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'historical_open_items'").fetchone()["sql"]
        self.assertIn("REFERENCES history(history_ordinal)", sql)
        self.assertIn(
            "REFERENCES historical_open_item_states(open_item_state_ordinal)",
            sql)
        # NO FKs on the nine freeform ordinals (the history-car rule)
        self.assertNotIn("REFERENCES historical_freeform", sql)

    def test_historical_open_items_view_denormalizes(self):
        # vHistorical_open_items (the `v<Table>` view convention): nine
        # LEFT JOINs to historical_freeform render each ordinal column
        # back under its PRE-normalization name + the state register
        # JOIN; the freeform ordinals are FK-less verb-aware references,
        # NULL stays NULL (cleared columns render NULL through the
        # LEFT JOINs)
        row = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'view' "
            "AND name = 'vHistorical_open_items'").fetchone()
        self.assertIsNotNone(row)
        sql = row["sql"]
        self.assertIn("LEFT JOIN historical_freeform", sql)
        self.assertIn("AS open_item_name", sql)
        self.assertIn("AS open_item_body", sql)
        self.assertIn("AS freeform_current", sql)
        self.assertIn("AS freeform_priority", sql)
        self.assertIn("historical_open_item_states", sql)


class EpithetSchema(QatenaTestCase):
    """The epithet register + the blade epithet column (user ruling
    2026-12-28): verb-assigned growth (NO seeds), CASE-SENSITIVE (BINARY)
    uniqueness -- a deliberate break from the house NOCASE -- per-chain
    scope on the live blades, and the sidecar twin's shape."""

    def test_epithets_register_columns(self):
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(epithets)")}
        self.assertEqual(list(cols), ["epithet_ordinal", "epithet"])
        self.assertEqual(cols["epithet_ordinal"], "INTEGER")
        self.assertEqual(cols["epithet"], "TEXT")
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(epithets)")}
        self.assertEqual(notnull["epithet"], 1)
        # VERB-ASSIGNED growth: the register starts EMPTY (no seeds)
        n = self.conn.execute("SELECT COUNT(*) c FROM epithets").fetchone()["c"]
        self.assertEqual(n, 0)

    def test_register_is_case_sensitive(self):
        # BINARY collation: "Name" and "name" are DISTINCT entries
        self.conn.execute("INSERT INTO epithets (epithet) VALUES ('Name')")
        self.conn.execute("INSERT INTO epithets (epithet) VALUES ('name')")
        rows = dict(self.conn.execute(
            "SELECT epithet, epithet_ordinal FROM epithets").fetchall())
        self.assertEqual(set(rows), {"Name", "name"})
        self.assertNotEqual(rows["Name"], rows["name"])
        # an exact re-add is the same entry (INSERT OR IGNORE culture)
        self.conn.execute("INSERT OR IGNORE INTO epithets (epithet) VALUES ('Name')")
        n = self.conn.execute("SELECT COUNT(*) c FROM epithets").fetchone()["c"]
        self.assertEqual(n, 2)

    def test_blades_epithet_column(self):
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "PRAGMA table_info(blades)")}
        self.assertIn("blade_epithet_ordinal", cols)
        self.assertEqual(cols["blade_epithet_ordinal"], "INTEGER")
        notnull = {r["name"]: r["notnull"] for r in self.conn.execute(
            "PRAGMA table_info(blades)")}
        self.assertEqual(notnull["blade_epithet_ordinal"], 0)  # NULL = absent
        sql = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' "
            "AND name='blades'").fetchone()["sql"]
        self.assertIn("UNIQUE (chain_uuid_ordinal, blade_epithet_ordinal)", sql)
        self.assertIn("REFERENCES epithets(epithet_ordinal)", sql)

    def test_per_chain_uniqueness_is_functional(self):
        import sqlite3
        cid = self.verb("chain_put", name="Alpha")["chain_id"]
        cid2 = self.verb("chain_put", name="Beta")["chain_id"]
        def add(chain, ep):
            bid = new_uuid7()
            self.conn.execute("INSERT OR IGNORE INTO uuids (uuid) VALUES (?)", (bid,))
            bo = self.conn.execute(
                "SELECT uuid_ordinal FROM uuids WHERE uuid=?", (bid,)).fetchone()[0]
            co = self.conn.execute(
                "SELECT uuid_ordinal FROM uuids WHERE uuid=?", (chain,)).fetchone()[0]
            eo = None
            if ep is not None:
                self.conn.execute(
                    "INSERT OR IGNORE INTO epithets (epithet) VALUES (?)", (ep,))
                eo = self.conn.execute(
                    "SELECT epithet_ordinal FROM epithets WHERE epithet=?",
                    (ep,)).fetchone()[0]
            self.conn.execute(
                "INSERT INTO blades (blade_uuid_ordinal, chain_uuid_ordinal, "
                "blade_body, blade_epithet_ordinal, created, updated) "
                "VALUES (?, ?, 'body', ?, 0, 0)", (bo, co, eo))
            return bid
        add(cid, "Key")
        # the SAME epithet in ANOTHER chain: fine (per-chain scope)
        add(cid2, "Key")
        # case-distinct labels in ONE chain: fine (BINARY register)
        add(cid, "key")
        # NULL epithets never collide (SQLite UNIQUE: NULLs distinct)
        add(cid, None)
        add(cid, None)
        # the collision: same chain, same epithet
        with self.assertRaises(sqlite3.IntegrityError):
            add(cid, "Key")

    def test_vBlades_renders_epithet(self):
        row = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='view' "
            "AND name='vBlades'").fetchone()
        self.assertIsNotNone(row)
        self.assertIn("LEFT JOIN epithets", row["sql"])
        self.assertIn("AS blade_epithet", row["sql"])

    def test_sidecar_twin(self):
        self.attach_sidecar()
        cols = {r["name"]: r["type"] for r in self.conn.execute(
            "SELECT name, type FROM pragma_table_info('historical_epithets', 'hist')")}
        self.assertEqual(list(cols), ["epithet_ordinal", "epithet"])
        hcols = {r["name"]: r["type"] for r in self.conn.execute(
            "SELECT name, type FROM pragma_table_info('historical_blades', 'hist')")}
        self.assertIn("blade_epithet_ordinal", hcols)
        sql = self.conn.execute(
            "SELECT sql FROM hist.sqlite_master WHERE type='view' "
            "AND name='vHistorical_blades'").fetchone()["sql"]
        self.assertIn("LEFT JOIN historical_epithets", sql)
        self.assertIn("AS blade_epithet", sql)
