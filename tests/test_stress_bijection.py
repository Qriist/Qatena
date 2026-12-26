"""Spec §6 full stress test: the full-bijection invariant at request grain,
against a large seeded cross-referenceable population, driven through the
REAL ROUTED PATH (server._call_routed) so the sidecar, the spanning tx, the
deflection cache, and the autoexport hook are all live.

Population (direct-SQL fixture, seed 20261201 -- content deterministic,
entity ids are uuid7 and irrelevant):
  * 200 intentions, 15 of them no_autolink=1;
  * 1000 chains, each assigned 0-3 intentions (in various ways);
  * 5000 blades in IRREGULAR chain lengths (some chains empty);
  * 50 open items with arbitrary content.
  * Rulings: in-scope for the bijection (empty in the fixture; the
    battery + random tail exercise the ruling verb and its hosts).
Every level shares the same word pool, and blade / open-item texts embed
whole alias strings (intention names, chain names, open item names), so
name-refs fire more or less randomly at blade write time, as under normal
use (SPEC 1.6 autolink runs at write time; the fixture itself mints no
reblades).

Per write the test asserts:
  (a) FULL BIJECTION at request grain: history rows minted == in-scope
      main-db rows modified (both directions: no unclaimed modified row,
      no row without a modified row). One user-requestable verb = one
      history_id (ruled 2026-12-02): the write's rows are the PRIMARY
      (the verb's own row) + the RIDE-ALONGS (parameters that
      independently describe a discrete action, each recorded in its own
      family op -- e.g. the intention entities supplied to a chain_put /
      chain_split). Everything INHERENT to the verb is modified-but-
      unclaimed, made explicit per verb here:
        - chain_put: NOTHING inherent remains unclaimed -- the map rows
          (chain_intention_map inserts) are CLAIMED by the attach
          ride-alongs (user ruling 2026-12-06: the intention is a
          ride-along verb, its events not subsumed by the chain action);
        - chain_split: the new header, the INHERITED map rows (the
          split's inherited memberships are intrinsic -- user ruling
          2026-12-06, scope corrected 2026-12-25: the duplication is
          verb-inherent, like chain_merge's map union; disk-only, NO
          rows -- the SUPPLIED memberships' map inserts are CLAIMED by
          their attach ride-alongs, user ruling 2026-12-25), the
          travels, the traveler autolink name-refs (the driver row claims
          the UNMODIFIED source header -- the one ruled extra);
        - chain_merge: the travels, the map union (inserts under the
          survivor, deaths under the fold), the reblade retarget pair,
          the fold's OUTGOING reblades (the dissolved header IS claimed
          -- by the driver row, the merge's only row, ruling
          2026-12-01 22:21);
        - chain_delete: the doomed chain's blades, its intention-map
          rows, and the OUTGOING reblades;
        - blade_delete / open_item delete: the subject's OUTGOING
          reblades;
        - blade_insert / blade_edit: the autolink name-refs (minted +
          stale removals);
        - name-ref SYNC (user ruling 2026-12-25): a name-ref edge minted
          by a stratum's mint-time sync (the target entity minted in the
          SAME write) is UNCLAIMED -- disk-only, replay re-fires the mint
          verb and the sync re-derives; an explicit reblade_put onto the
          edge claims only when it MODIFIES (a note change -- the
          identical re-put is a true no-op);
        - intention move: the map changes (the source membership deaths
          + the destination membership inserts) -- verb-inherent,
          UNCLAIMED (ruled 2026-12-06); the move rows themselves are
          ruled extras (the source entity row is unmodified -- the same
          category as the ruling move/detach rows below); a fresh
          destination's entity mint IS claimed 1:1 by its put
          ride-along.
      Rulings (ruled 2026-12-03): EVERY ruled-at edge add/remove is
      unclaimed, whatever verb carried it (the reblade closure makes the
      ruling verb family their only minter -- replay re-fires the ruling
      verb): the ruling put/move/detach/delete edges, the split's
      clone/move edges, the merge's relink pair, the host-side `rulings`
      array's edges, and the cascade's. Every removed rulings row WITHOUT
      a `ruling / delete` row (qualified since phase 4) of its own is a
      cascade kill (unclaimed,
      re-derived) -- the killed ruling's outgoing reblades ride with it.
      Ruling-verb rows that carry no row modification of their own are
      the ruled extras (the mirror of the split driver): a ruling move
      (edge pair unclaimed, the rulings row unmodified), a ruling detach
      (ONE row per detach CALL -- the 2026-12-20 recording redesign
      moved the per-parent fan-out into the historical_ruling_admin
      rows -- the rulings row unmodified), the orphan-rescue row (the
      rescue's PREEMPTIVE put; the fresh pen's intention row IS claimed
      1:1 by its own intention / put row -- the pen is a intentions row
      since user ruling 2026-12-18), and the split's clone/move
      disposition rows.
      All are re-derived when the recorded verb is re-fired on replay
      (rewinds cut at write_id boundaries). The one other claimed extra:
      a same-chain blade_move to a DIFFERENT position claims the blade
      row in the O1 shape (the snapshot's anchor must exist); a
      positionally-identical same-chain move is a TRUE NO-OP (2026-12-01
      ruling: zero rows, no snapshot). `updated` / `created` are machine
      columns (excluded); blade_order is outside the subject set
      (claimed by the snapshot instead).
  (b) every history row's subject_uuid is a live (pre or post) entity;
      the write_rank_ordinal sequence is 1..N; the history_ordinal run is
      dense; and the main history_refs mirror matches the sidecar
      row-for-row.
  (c) historical_blade_order: SHIFT-GATED (visit 5, ruled 2026-12-07) --
      the twin fires ONLY for genuine rebuilds (an existing blade's slot
      position changed): tail appends / tail deletes / tail landings
      write ZERO rows. For the blade ops the model simulates the working
      slot lists op-by-op and expects each anchor group to equal the
      SIMULATED post-op list (gapless pos); a chain ending a verb empty
      contributes zero rows. chain_split keeps its as-is firing ([source,
      new] on the driver anchor -- the only record of which blades
      traveled), expected via the write-level changed-order set;
      chain_merge is TWIN-EXEMPT (user ruling 2026-12-07: the append is
      intrinsic -- the replay unit is the verb itself). Only
      touched chains change order; no rows for non-snapshot verbs.
      Anchors: the op's first minted row -- for chain_split /
      chain_merge that is the driver row (the ride-along rows, minted
      before it, anchor nothing).
      historical_ruling_order + historical_ruling_admin: the 2026-12-20
      recording redesign (scratch/RULING_RECORDING_SPEC.md) -- the twin
      carries TWO styles: (a) put PLACEMENTS (one row per SUPPLIED
      parent, the ruling's slot under it -- NOT the full list --
      anchored on the put's own row; a clone's placement rides the
      clone's row; a rescue's preemptive put anchors the pen placement)
      and (b) move/detach REORDER SETS (the departing parent's new full
      post list, ONLY for a reordered departure -- the shift gate: a
      tail departure gaps nothing; phase 4: the verb-level aggregate
      rides the op token; a move's destination is always a tail
      append and never reorders; chain_merge is ruling-TWIN-EXEMPT --
      the relink only ever tail-appends). historical_ruling_admin logs
      the transfers (move = 1 row; detach = 1 row per popped parent,
      extra NULL; the split's move dispositions anchor on the driver).
      All are sibling append-only logs outside the bijection subject
      set (no history rows, no history_refs mirror -- the order-twin
      parity).
  (d) the reblade event rows == the EXPLICIT reblade_put / reblade_delete
      ops of the write (an idempotent duplicate add claims nothing; the
      autolink name-refs, the split's traveler refs, and the merge's
      retarget pair are disk-only). The ruled-at kind is NEVER explicit
      (the reblade closure rejects it, protected_kind) -- every ruled-at
      edge is a ruling-verb / split / merge / host-side consequence,
      disk-only.

Plus: the deflection cache still parks a failed write (args, not history
rows) and the manual clear flips it (the shipped two-value state; the
delete-rewrite is a PENDING item, out of this build).
"""
import os
import random
import re
import shutil
import tempfile
import unittest

from qatena import db, server
from qatena.uuid7 import new_uuid7

# seed channel: QATENA_STRESS_SEED (set by the run_stress.py launcher);
# the default keeps the suite's trajectory unchanged when unset.
SEED = int(os.environ.get("QATENA_STRESS_SEED", "20261201"))
NOW_NS = 1_767_225_720_000_000_000  # fixed fixture timestamp (2026-01-01T00:02:00Z)
N_INT, N_CHAIN, N_BLADE, N_OI = 200, 1000, 5000, 50

WORDS = [
    "ember", "forge", "river", "stone", "hollow", "vantage", "quarry",
    "beacon", "tide", "spindle", "orchard", "fathom", "lantern", "crag",
    "meadow", "threshold", "signal", "anchor", "willow", "granite",
    "copper", "harbor", "falcon", "cinder", "maple", "silo", "ridge",
    "bellows", "amber", "cedar", "grotto", "lattice", "moraine", "nickel",
    "opaline", "pinnacle", "rustic", "sentry", "tundra", "vault",
]
# unique trailing tokens for battery texts: not aliases, so they mint no
# refs (the per-op anchor predicates are op-based since visit 5 -- the
# blade tokens' value slots carry the stamp -- so uniqueness is no
# longer load-bearing for anchors, only for the text itself)
NONCE = [f"nonce{j:03d}" for j in range(300)]

# the bijection subject set (SPEC §1): every main-db table except
# bookkeeping/ledger (autoexport_registers, reblade_kinds, open_item_states,
# ruling_states), deflected_writes (memory, not truth), the timeline
# (history_refs, genesis, the sidecar), meta, and the order tables
# (blade_order OUT of the subject set -- the Option B ruling: claimed by
# the sidecar historical_blade_order snapshot instead; ruling_order the
# same, via historical_ruling_order).
IN_SCOPE = {
    "chains": ("chain_id",),
    "intentions": ("intention_id",),
    "chain_intention_map": ("chain_id", "intention_id"),
    "blades": ("blade_id",),
    "open_items": ("open_item_id",),
    "rulings": ("ruling_id",),
    "reblades": ("src_uuid", "dst_uuid", "reblade_kind"),
}
EXCLUDE = ("created", "updated")  # machine columns, never content
SNAP_VERBS = ("blade_insert", "blade_move", "blade_delete",
              "chain_split", "chain_merge", "ruling")
UUID7_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
# the qualified ruling/put family (op-qualifier phase 1, 2026-12-24): a
# put row carries its call shape as the third component (`ruling / put /
# <variant>` -- full = fresh mint, body = content change, parent =
# parents-only gain). Classifiers that used to match `ruling / put`
# match the QUALIFIED FAMILY -- the step can fire any shape, and the
# check's semantics are shape-agnostic.
RULING_PUT_FAMILY = ("ruling / put / full", "ruling / put / body",
                     "ruling / put / parent")


class StressBijection(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="qatena-stress-")
        payload, is_err = server._call_vambrace(self._tmp, {"action": "equip"})
        self.assertFalse(is_err, payload)
        self._key = payload["vambrace"]
        self.main_path = os.path.join(self._tmp, self._key + ".db")
        self.main = db.connect(self.main_path)
        self.hist = db.connect(db.sidecar_path(self.main_path))
        self._rng_pop = random.Random(SEED)
        self._populate()

    def tearDown(self):
        for conn in (self.main, self.hist):
            try:
                conn.close()
            except Exception:
                pass
        shutil.rmtree(self._tmp, ignore_errors=True)

    # ------------------------------------------------------------------
    # the fixture
    # ------------------------------------------------------------------

    @staticmethod
    def _text(rng, pools, min_w=60, max_w=120, p=0.12):
        """A word-pool text of min_w..max_w words in which ~p of the slots
        embed a whole random alias string (multi-word aliases occupy
        consecutive slots), so word-boundary exact matches fire."""
        n = rng.randint(min_w, max_w)
        toks = []
        while len(toks) < n:
            if pools and rng.random() < p:
                w = rng.choice(pools).split()
                if len(toks) + len(w) <= n:
                    toks.extend(w)
                    continue
            toks.append(rng.choice(WORDS))
        return " ".join(toks)

    def _populate(self):
        rng, conn, now = self._rng_pop, self.main, NOW_NS
        conn.execute("BEGIN")
        self.int_ids, self.int_names = [], []
        for i in range(N_INT):
            iid = new_uuid7()
            name = f"{WORDS[i % 40]} {i:03d}"
            # walk 2 pass B (2026-12-19): lockstep registration, then
            # the ordinal INSERT (same inline pattern as the open_item
            # fixture below)
            conn.execute("INSERT OR IGNORE INTO uuids (uuid) VALUES (?)", (iid,))
            iord = conn.execute(
                "SELECT uuid_ordinal FROM uuids WHERE uuid = ?",
                (iid,)).fetchone()["uuid_ordinal"]
            conn.execute(
                "INSERT INTO intentions "
                "(intention_uuid_ordinal, intention_name, no_autolink, created, updated) "
                "VALUES (?, ?, ?, ?, ?)",
                (iord, name, 1 if i % 13 == 7 else 0, now, now))
            self.int_ids.append(iid)
            self.int_names.append(name)
        # walk 2 pass C (2026-12-19): chains PK ordinalized -- the
        # fixture registers each chain uuid into `uuids` first
        # (lockstep, the pass-A/B precedent); the map / blades /
        # blade_order chain sides carry the ordinal (self.chain_ords
        # parallels self.chain_ids, feed order).
        self.chain_ids, self.chain_names, self.chain_ords = [], [], []
        for c in range(N_CHAIN):
            cid = new_uuid7()
            name = f"{WORDS[(c * 3 + 1) % 40]} Node {c:03d}"
            conn.execute("INSERT OR IGNORE INTO uuids (uuid) VALUES (?)", (cid,))
            cord = conn.execute(
                "SELECT uuid_ordinal FROM uuids WHERE uuid = ?",
                (cid,)).fetchone()["uuid_ordinal"]
            conn.execute(
                "INSERT INTO chains (chain_uuid_ordinal, chain_name, created, updated) "
                "VALUES (?, ?, ?, ?)", (cord, name, now, now))
            self.chain_ids.append(cid)
            self.chain_ords.append(cord)
            self.chain_names.append(name)
            for sid in rng.sample(self.int_ids,
                                  rng.choice([0, 0, 1, 1, 1, 2, 2, 3])):
                conn.execute(
                    "INSERT INTO chain_intention_map "
                    "(chain_uuid_ordinal, intention_uuid_ordinal) "
                    "VALUES (?, (SELECT uuid_ordinal FROM uuids WHERE uuid = ?))",
                    (cord, sid))
        # irregular lengths, exactly N_BLADE blades in total
        lengths = [0] * N_CHAIN
        for c in range(N_CHAIN):
            if rng.random() < 0.4:
                lengths[c] = rng.randint(1, 3)
        remaining = N_BLADE - sum(lengths)
        while remaining > 0:
            c = rng.randrange(N_CHAIN)
            add = min(remaining, rng.randint(1, 5))
            lengths[c] += add
            remaining -= add
        self._lengths = lengths
        pools = self.int_names + self.chain_names
        self.blade_ids = []
        for c, n in enumerate(lengths):
            for pos in range(n):
                bid = new_uuid7()
                # walk 2 pass D (2026-12-19): blades PK ordinalized --
                # register the uuid into `uuids` first (lockstep, the
                # pass-A/B/C precedent; same inline pattern as the
                # open_item fixture below) and INSERT the ordinal;
                # blade_order's blade side rides with it.
                conn.execute("INSERT OR IGNORE INTO uuids (uuid) VALUES (?)", (bid,))
                bord = conn.execute(
                    "SELECT uuid_ordinal FROM uuids WHERE uuid = ?",
                    (bid,)).fetchone()["uuid_ordinal"]
                conn.execute(
                    "INSERT INTO blades "
                    "(blade_uuid_ordinal, chain_uuid_ordinal, blade_body, created, updated) VALUES (?, ?, ?, ?, ?)",
                    (bord, self.chain_ords[c], self._text(rng, pools), now, now))
                conn.execute(
                    "INSERT INTO blade_order (chain_uuid_ordinal, blade_uuid_ordinal, blade_pos) "
                    "VALUES (?, ?, ?)", (self.chain_ords[c], bord, pos))
                self.blade_ids.append(bid)
        self.oi_ids, self.oi_names = [], []
        for o in range(N_OI):
            oid = new_uuid7()
            name = f"Task {WORDS[o % 40]} {o:02d}"
            # open_item_state_ordinal (normalization pass 1): the state
            # VALUE resolves to its register ordinal inline; walk 2
            # pass A: the uuid registers into `uuids` first (lockstep,
            # mirroring the mint path) and the row INSERTs the ordinal
            conn.execute("INSERT OR IGNORE INTO uuids (uuid) VALUES (?)", (oid,))
            oid_ord = conn.execute(
                "SELECT uuid_ordinal FROM uuids WHERE uuid = ?",
                (oid,)).fetchone()["uuid_ordinal"]
            conn.execute(
                "INSERT INTO open_items (open_item_uuid_ordinal, open_item_name, open_item_state_ordinal, "
                "open_item_body, created, updated, "
                "freeform_current, freeform_pending, freeform_total, "
                "freeform_next, freeform_last, freeform_due, freeform_priority) "
                "VALUES (?, ?, (SELECT open_item_state_ordinal FROM open_item_states "
                "WHERE open_item_state=?), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (oid_ord, name, rng.choice(["open", "shelved", "resolved"]),
                 None if rng.random() < 0.2
                 else self._text(rng, self.int_names + self.chain_names, 40, 80, 0.1),
                 now, now,
                 rng.randint(0, 9) if rng.random() < 0.5 else None,
                 rng.randint(0, 9) if rng.random() < 0.5 else None,
                 rng.randint(0, 9) if rng.random() < 0.5 else None,
                 rng.choice(WORDS) if rng.random() < 0.5 else None,
                 rng.choice(WORDS) if rng.random() < 0.5 else None,
                 None, None))
            self.oi_ids.append(oid)
            self.oi_names.append(name)
        # Deterministic feed-order registries for the entity pickers: the
        # fixture population in feed order, extended by _write's
        # created-id capture (_capture_created). The pickers iterate THESE
        # registries (never uuid-ordered SQL) so the picks are a pure
        # function of the seed; the DB is consulted only for
        # boolean/aggregate state (alive? blade count? parent count?).
        # (UUIDv7 ids share a millisecond prefix under fast minting and
        # their random tail bits are unseeded, so any ORDER BY on a uuid
        # column varies run to run.)
        self.chain_reg = list(self.chain_ids)
        self.blade_reg = list(self.blade_ids)
        self.ruling_reg = []  # the fixture mints no rulings
        conn.execute("COMMIT")

    # ------------------------------------------------------------------
    # the write runner + per-write invariants
    # ------------------------------------------------------------------

    def _write(self, label, verb, args, meta):
        pre = self._snapshot()
        res, is_err = server._call_routed(
            self._tmp, verb, dict(args, vambrace=self._key))
        self.assertFalse(is_err, f"{label}: {res}")
        self._capture_created(verb, args, res)
        post = self._snapshot()
        self._assert_write(label, verb, args, meta, res, pre, post)
        return res

    @staticmethod
    def _reg_add(reg, eid):
        # first-seen order wins: a re-addressed existing entity (a rename,
        # an id-addressed update) does not move in the registry
        if eid not in reg:
            reg.append(eid)

    def _capture_created(self, verb, args, res):
        """Feed the created-entity ids into the registries, in feed order.
        Response shapes per qatena/verbs.py: chain_put -> {"id", ...,
        "rulings"?}; chain_split -> {"new": {"id"}}; blade_insert ->
        {"blade": {"id"}, "rulings"?}; ruling put -> {"id"}; open_item put
        -> {"rulings"?} (host-side array); batch -> {"ops": [...]} aligned
        to the op order (recursed in order to preserve feed order). The
        host-side `rulings` arrays (chain_put / blade_insert / open_item
        put) each carry [{"ruling_id", "name"}] for every upserted entry."""
        if verb == "batch":
            for o, sub in zip(args["ops"], res["ops"]):
                self._capture_created(o["op"], o.get("args") or {}, sub)
            return
        if verb == "chain_put":
            self._reg_add(self.chain_reg, res["chain_id"])
        elif verb == "chain_split":
            self._reg_add(self.chain_reg, res["new"]["chain_id"])
        elif verb == "blade_insert":
            self._reg_add(self.blade_reg, res["blade"]["blade_id"])
        elif verb == "ruling" and "ruling_id" in res:
            self._reg_add(self.ruling_reg, res["ruling_id"])
        for r in res.get("rulings") or ():
            self._reg_add(self.ruling_reg, r["ruling_id"])

    # the snapshot reads vReblades (the `v<Table>` view convention, user
    # ruling 2026-12-19): the view denormalizes the row's ordinal back to
    # the register's TEXT value under its DISAMBIGUATED column name
    # `reblade_kind`, so the key set stays at the VALUE level
    # (k[2] = the kind string everywhere the logic reads it)
    SNAP_SQL = {
        "reblades": ("SELECT src_uuid, dst_uuid, reblade_kind, note, "
                     "created FROM vReblades"),
        # open_items (normalization pass 1): the snapshot reads vOpen_items
        # so the state slot stays at the VALUE level (the view denormalizes
        # the register ordinal back to its TEXT)
        "open_items": ("SELECT open_item_id, open_item_name, open_item_state, "
                       "open_item_body, created, updated, freeform_current, "
                       "freeform_pending, freeform_total, freeform_next, "
                       "freeform_last, freeform_due, freeform_priority "
                       "FROM vOpen_items"),
        # rulings (normalization pass 2): the snapshot reads vRulings so
        # the state slot stays at the VALUE level (the view
        # denormalizes the register ordinal back to its TEXT)
        "rulings": ("SELECT ruling_id, ruling_name, ruling_state, "
                    "ruling_body, created, updated FROM vRulings"),
        # intentions (walk 2 pass B, 2026-12-19): the snapshot reads
        # vIntentions / vChain_intention_map so the state stays
        # value-shaped (the views render the ordinal back to the uuid
        # string under the API's key)
        "intentions": ("SELECT intention_id, intention_name, no_autolink, "
                       "created, updated FROM vIntentions"),
        "chain_intention_map": ("SELECT chain_id, intention_id "
                                "FROM vChain_intention_map"),
        # chains + blades (walk 2 pass C, 2026-12-19): the snapshot
        # reads vChains / vBlades / vBlade_order so the chain slot
        # stays value-shaped (the views render the ordinal back to the
        # uuid string under the API's key -- the pass-B precedent)
        "chains": ("SELECT chain_id, chain_name, created, updated "
                   "FROM vChains"),
        "blades": ("SELECT blade_id, chain_id, blade_body, created, updated "
                   "FROM vBlades"),
    }

    def _snapshot(self):
        tables = {}
        for table, pks in IN_SCOPE.items():
            base = self.SNAP_SQL.get(table, f"SELECT * FROM {table}")
            rows = self.main.execute(
                f"{base} ORDER BY {', '.join(pks)}").fetchall()
            tables[table] = {
                tuple(r[c] for c in pks):
                tuple(r[c] for c in r.keys() if c not in EXCLUDE)
                for r in rows}
        orders = {}
        for r in self.main.execute(
                "SELECT chain_id, blade_id FROM vBlade_order "
                "ORDER BY chain_id, blade_pos"):
            orders.setdefault(r["chain_id"], []).append(r["blade_id"])
        rorders = {}
        for r in self.main.execute(
                "SELECT parent_id, ruling_id FROM vRuling_order "
                "ORDER BY parent_id, ruling_pos"):
            rorders.setdefault(r["parent_id"], []).append(r["ruling_id"])
        return tables, orders, rorders

    @staticmethod
    def _diff(pre, post):
        added, removed, changed = {}, {}, {}
        for table in IN_SCOPE:
            A, B = pre[table], post[table]
            added[table] = [k for k in B if k not in A]
            removed[table] = [k for k in A if k not in B]
            changed[table] = [k for k in A if k in B and A[k] != B[k]]
        return added, removed, changed

    @staticmethod
    def _ops_view(verb, args, meta, label):
        if verb == "batch":
            ops = args["ops"]
            assert len(meta["ops"]) == len(ops), f"{label}: meta.ops misaligned"
            return [(o["op"], o.get("args") or {}, m)
                    for o, m in zip(ops, meta["ops"])]
        return [(verb, args, meta)]

    @staticmethod
    def _pen_id(tables):
        # the orphan pen resolves by NAME from the given state: the pen
        # is an INTENTION row (user ruling 2026-12-18), so it resolves
        # from intentions -- the captured value tuple is
        # (intention_id, name, no_autolink), v[1] = the name. The pen may have
        # been born in the very write under check (fresh orphanage) or
        # already stand from an earlier one (the rescue reuses it -- NO
        # new intention row mints, so the old new_headers[nh] index
        # would misresolve or IndexError; sweep seed 862065475's species)
        for k, v in tables["intentions"].items():
            if v[1] == "Orphaned Rulings":
                return k[0]
        raise AssertionError("no orphan pen in the state")

    def _resolve_touched(self, ops, pre, post):
        """Per-op touched chains (+ ruling touched parents), with the
        split's minted chain (__new__), the orphanage's holding pen
        (__pen__), and the host-side array's minted host (__host__)
        resolved from the post state."""
        new_headers = [k[0] for k in post["chains"]
                       if k not in pre["chains"]]
        new_blades = [k[0] for k in post["blades"]
                      if k not in pre["blades"]]
        new_oi = [k[0] for k in post["open_items"]
                  if k not in pre["open_items"]]
        out, r_out = [], []
        nh, nb, no = 0, 0, 0
        for ov, oa, om in ops:
            touched = list(om.get("touched", []))
            if ov == "chain_split":
                touched = [new_headers[nh] if t == "__new__" else t
                           for t in touched]
                nh += 1
            out.append((ov, touched))
            rt = list(om.get("r_touched", []))
            if ov == "chain_split" and "__new__" in rt:
                rt = [new_headers[nh - 1] if t == "__new__" else t
                      for t in rt]
            elif ov == "ruling" and oa.get("action") == "detach" \
                    and "__pen__" in rt:
                # name-based (the _pen_id helper): fresh orphanage OR an
                # already-standing pen; a detach is single-op, so the pen
                # consumes no __new__ slot
                rt = [self._pen_id(post) if t == "__pen__" else t
                      for t in rt]
            elif ov == "blade_insert" and "__host__" in rt:
                rt = [new_blades[nb] if t == "__host__" else t for t in rt]
                nb += 1
            elif ov == "chain_put" and "__host__" in rt:
                rt = [new_headers[nh] if t == "__host__" else t for t in rt]
                nh += 1
            elif ov == "open_item" and oa.get("action") == "put" \
                    and "__host__" in rt:
                rt = [new_oi[no] if t == "__host__" else t for t in rt]
                no += 1
            r_out.append((ov, rt))
        return out, r_out

    def _hist_rows(self, wid):
        # walk-2 op 3: history stores write_uuid_ordinal -- JOIN-RENDER
        # via the sidecar registry; wid stays the response's uuid string
        # walk-2 pass G: subject_uuid_ordinal -- the subject JOIN-RENDERs
        # via the sidecar registry too; consumers keep seeing uuid strings.
        # walk-2 pass H: op_id (FK onto the seeded historical_ops) --
        # JOIN-RENDER the token string under the op key; the model's
        # matchers keep seeing the `class / action` tokens.
        # op-qualifier phase 1 (2026-12-24): the qualified rendering --
        # ` / qualifier` appended when non-empty (base tokens render
        # exactly as before).
        return [dict(r) for r in self.hist.execute(
            "SELECT h.history_ordinal, h.write_rank_ordinal, "
            "o.op_class || ' / ' || o.op_action || "
            "CASE WHEN o.op_qualifier <> '' "
            "THEN ' / ' || o.op_qualifier ELSE '' END AS op, "
            "s.uuid AS subject_uuid "
            "FROM history h "
            "JOIN historical_uuids u "
            "ON u.uuid_ordinal = h.write_uuid_ordinal "
            "JOIN historical_ops o "
            "ON o.op_id = h.op_id "
            "JOIN historical_uuids s "
            "ON s.uuid_ordinal = h.subject_uuid_ordinal "
            "WHERE u.uuid = ? ORDER BY h.history_ordinal", (wid,))]

    def _hbo_rows(self, wid):
        # walk-2 op 4: the twin stores write_uuid_ordinal -- resolve the
        # response's uuid string through the sidecar registry (the
        # _hist_rows precedent); the selected slots stay write_id-free
        # walk 2 pass C: the twin's chain side ordinalized -- the
        # chain endpoint JOIN-RENDERs via the SIDECAR registry.
        # walk 2 pass D: the twin's blade side ordinalized -- same.
        return [dict(r) for r in self.hist.execute(
            "SELECT t.history_ordinal, c.uuid AS chain_id, "
            "b.uuid AS blade_id, t.blade_pos "
            "FROM historical_blade_order t "
            "JOIN historical_uuids u "
            "ON u.uuid_ordinal = t.write_uuid_ordinal "
            "JOIN historical_uuids c "
            "ON c.uuid_ordinal = t.chain_uuid_ordinal "
            "JOIN historical_uuids b "
            "ON b.uuid_ordinal = t.blade_uuid_ordinal "
            "WHERE u.uuid = ? ORDER BY t.rowid",
            (wid,))]

    def _split_travel_rows(self, wid):
        # M4 split-travel recording (user ruling 2026-12-25): the split's
        # travel list -- ONE row per moved blade, travel_rank 1-based in the
        # blades[] argument order. Ordinal storage + registry resolution (the
        # _hbo_rows precedent).
        return [dict(r) for r in self.hist.execute(
            "SELECT t.history_ordinal, c.uuid AS new_chain_id, "
            "b.uuid AS blade_id, t.travel_rank_ordinal AS travel_rank "
            "FROM historical_split_travel t "
            "JOIN historical_uuids u "
            "ON u.uuid_ordinal = t.write_uuid_ordinal "
            "JOIN historical_uuids c "
            "ON c.uuid_ordinal = t.new_chain_uuid_ordinal "
            "JOIN historical_uuids b "
            "ON b.uuid_ordinal = t.blade_uuid_ordinal "
            "WHERE u.uuid = ? ORDER BY t.rowid",
            (wid,))]

    def _blade_insert_rows(self, wid):
        # mid-chain-insert argument family (user ruling 2026-12-26): ONE row
        # per reordered blade_insert -- the insert position argument
        # verbatim. The chain/blade endpoints JOIN off the historical_blades
        # family row at the same history_ordinal (the family subject
        # principle -- the anchor row carries the subject).
        return [dict(r) for r in self.hist.execute(
            "SELECT f.history_ordinal, c.uuid AS chain_id, "
            "b.uuid AS blade_id, f.insert_at_index "
            "FROM historical_blade_inserts f "
            "JOIN historical_blades hb "
            "ON hb.history_ordinal = f.history_ordinal "
            "JOIN historical_uuids u "
            "ON u.uuid_ordinal = f.write_uuid_ordinal "
            "JOIN historical_uuids c "
            "ON c.uuid_ordinal = hb.chain_uuid_ordinal "
            "JOIN historical_uuids b "
            "ON b.uuid_ordinal = hb.blade_uuid_ordinal "
            "WHERE u.uuid = ? ORDER BY f.rowid",
            (wid,))]

    def _hro_rows(self, wid):
        # walk-2 op 4: ordinal storage + registry resolution (the
        # _hbo_rows precedent)
        return [dict(r) for r in self.hist.execute(
            "SELECT t.history_ordinal, p.uuid AS parent_id, "
            "g.uuid AS ruling_id, t.ruling_pos "
            "FROM historical_ruling_order t "
            "JOIN historical_uuids u "
            "ON u.uuid_ordinal = t.write_uuid_ordinal "
            "JOIN historical_uuids p "
            "ON p.uuid_ordinal = t.parent_uuid_ordinal "
            "JOIN historical_uuids g "
            "ON g.uuid_ordinal = t.ruling_uuid_ordinal "
            "WHERE u.uuid = ? ORDER BY t.rowid",
            (wid,))]

    def _hra_rows(self, wid):
        # the ruling recording redesign (2026-12-20): the admin log --
        # ordinal storage + registry resolution (the _hro_rows
        # precedent); extra is NULLable (a detach's extra is NULL).
        # Phase 4: no reordered column -- the verb-level aggregate
        # rides the op token; per-parent variance lives in the
        # reorder-set PRESENCE
        return [dict(r) for r in self.hist.execute(
            "SELECT t.history_ordinal, p.uuid AS parent_id, "
            "e.uuid AS extra_id "
            "FROM historical_ruling_admin t "
            "JOIN historical_uuids u "
            "ON u.uuid_ordinal = t.write_uuid_ordinal "
            "JOIN historical_uuids p "
            "ON p.uuid_ordinal = t.parent_uuid_ordinal "
            "LEFT JOIN historical_uuids e "
            "ON e.uuid_ordinal = t.extra_uuid_ordinal "
            "WHERE u.uuid = ? ORDER BY t.rowid",
            (wid,))]

    def _anchor_hid(self, rows, ov, oa, om):
        """The op's ANCHOR history row (the verb's first minted row; the
        split's driver row), identified by its event identity. For the
        ruling-family logs (2026-12-20 redesign) the anchor is the op's
        own row: a ruling put/move/delete is its own row, a detach is
        its SINGLE row (the redesign moved the per-parent fan-out into
        the admin rows -- the rescue's preemptive put row leads it and
        anchors nothing), a split's dispositions anchor on the driver,
        a host-side `rulings` array's placements ride the entry's own
        row (or the block anchor for an unchanged entry's fresh edge)."""
        if ov == "ruling":
            action = oa.get("action")
            for r in rows:  # emission order: the first of the op's own
                # family token is its anchor -- a put row carries its
                # call shape as the qualified token (op-qualifier phase
                # 1), and phase 4 qualified the ordering actions
                # (move/detach/delete x simple/reordered), so every
                # ruling action matches its QUALIFIED FAMILY
                if ((r["op"] == f"ruling / {action}"
                     or r["op"].startswith(f"ruling / {action} / ")
                     or (action == "put"
                         and r["op"] in RULING_PUT_FAMILY))
                        and ("ruling_id" not in oa
                             or r["subject_uuid"] == oa["ruling_id"])):
                    return r["history_ordinal"]
        for r in rows:  # emission order: the first match is the op's
            # (Phase 3 condensation: history is IDENTITY-ONLY -- the
            # matchers are the OP column + subject_uuid; phase 4: the
            # blade ordering verbs' tokens are qualified --
            # startswith covers simple/reordered; blade DELETE is the
            # base token again -- user ruling 2026-12-26 -- and
            # startswith covers it unchanged)
            if ov == "blade_insert" \
                    and r["op"].startswith("blade / insert"):
                return r["history_ordinal"]
            if ov == "blade_move" \
                    and r["op"].startswith("blade / move") \
                    and r["subject_uuid"] == oa["blade_id"]:
                return r["history_ordinal"]
            if ov == "blade_delete" \
                    and r["op"].startswith("blade / delete") \
                    and r["subject_uuid"] == oa["blade_id"]:
                return r["history_ordinal"]
            if ov == "chain_split" and r["op"] == "chain / split":
                return r["history_ordinal"]
            if ov == "chain_merge" and r["op"] == "chain / merge":
                return r["history_ordinal"]
            if ov == "chain_put" and r["op"] == "chain / put":
                return r["history_ordinal"]
            if ov == "open_item" and oa.get("action") == "put" \
                    and r["op"] == "open_item / put":
                return r["history_ordinal"]
        if ov in ("chain_put", "blade_insert", "open_item"):
            # a no-op host: the default anchor position is the first
            # ruling ride-along the block mints (the OP column stands;
            # a ride-along mints only on a fresh/change entry -- the
            # qualified family covers full and body)
            for r in rows:
                if r["op"] in RULING_PUT_FAMILY:
                    return r["history_ordinal"]
        self.fail(f"anchor row for {ov} not found among the write's rows")

    def _assert_write(self, label, verb, args, meta, res, pre, post):
        with self.subTest(label):
            pre_t, pre_o, pre_ro = pre
            post_t, post_o, post_ro = post
            wid = res["write_id"]
            self.assertRegex(wid, UUID7_RE)
            ops = self._ops_view(verb, args, meta, label)
            added, removed, changed = self._diff(pre_t, post_t)

            # -- (a) the full bijection at request grain -----------------
            mod_count = 0
            for table in IN_SCOPE:
                mod_count += (len(added[table]) + len(removed[table])
                              + len(changed[table]))
            # unclaimed rows: everything INHERENT to a verb is disk-only
            # (ruled 2026-12-02, one user-requestable verb = one
            # history_id) -- re-derived when the recorded verb is
            # re-fired on replay (rewinds cut at write_id boundaries).
            # Per verb (see the module docstring): chain_split's new
            # header + travels + traveler autolinks; chain_merge's
            # travels + map union + retarget pair + fold's outgoing
            # reblades; the deletes' cascades; the blade writes'
            # autolink name-refs. The chain_put / chain_split MAP
            # inserts are NO LONGER unclaimed: the attach ride-alongs
            # claim them 1:1 (user ruling 2026-12-06).
            resolved, r_resolved = self._resolve_touched(ops, pre_t, post_t)
            rows = self._hist_rows(wid)
            # ruled-at edges are NEVER claimed (the reblade closure,
            # ruled 2026-12-03: the ruling verb family is their only
            # minter -- replay re-fires the ruling verb): every
            # add/remove is unclaimed, whatever verb carried it (the
            # ruling put/move/detach/delete edges, the split's clone /
            # move edges, the merge's relink pair, the host-side array's
            # edges, the cascade's).
            for bucket in (added, removed):
                for k in [k for k in bucket["reblades"]
                          if k[2] == "ruled-at"]:
                    bucket["reblades"].remove(k)
                    mod_count -= 1
            # ruling rows: a `ruling / delete` row claims its subject 1:1
            # (the force1 death gate); every OTHER removed rulings row is
            # a cascade kill (inherent, unclaimed, re-derived) -- and the
            # killed ruling's outgoing reblades ride with it (the
            # ruled-at ones above already accounted).
            deleted_rulings = {r["subject_uuid"] for r in rows
                               if r["op"].startswith("ruling / delete")}
            for k in list(removed["rulings"]):
                rid = k[0]
                for e in [e for e in removed["reblades"] if e[0] == rid]:
                    removed["reblades"].remove(e)
                    mod_count -= 1
                if rid not in deleted_rulings:  # a cascade kill: unclaimed
                    removed["rulings"].remove(k)
                    mod_count -= 1
            pre_names = {v[1]: k[0] for k, v in pre_t["chains"].items()}
            pre_hdr_ids = set(pre_names.values())
            for (ov, oa, om), (_rov, rch) in zip(ops, resolved):
                # chain_put: NO exclusions -- the map inserts are CLAIMED
                # by the attach ride-alongs (user ruling 2026-12-06)
                if ov == "chain_split":
                    new_c = [c for c in rch if c not in pre_hdr_ids]
                    self.assertEqual(len(new_c), 1, f"{label}: split chain")
                    ncid, srcs = new_c[0], set(rch) - set(new_c)
                    self.assertEqual(len(srcs), 1, f"{label}: split source")
                    src = srcs.pop()
                    for k in [k for k in added["chains"]
                              if k[0] == ncid]:
                        added["chains"].remove(k)
                        mod_count -= 1
                    # the map inserts split by the 2026-12-25 ruling:
                    # INHERITED memberships are intrinsic (unclaimed,
                    # disk-only -- user ruling 2026-12-06); SUPPLIED
                    # memberships are parameter-driven -- their map
                    # inserts are CLAIMED by the attach ride-alongs
                    # (counted). Edge: a supplied intention the source
                    # already holds maps at the inherited slot (INSERT
                    # OR IGNORE dedupes) -- no attach row mints, so its
                    # map insert stays UNCLAIMED.
                    supplied_names = {e.get("name")
                                      for e in (oa.get("intentions") or [])}
                    supplied_ids = {k[0] for k, v in post_t["intentions"].items()
                                    if v[1] in supplied_names}
                    inherited_ids = {k[1]
                                     for k in pre_t["chain_intention_map"]
                                     if k[0] == src}
                    for k in [k for k in added["chain_intention_map"]
                              if k[0] == ncid
                              and (k[1] not in supplied_ids
                                   or k[1] in inherited_ids)]:
                        added["chain_intention_map"].remove(k)
                        mod_count -= 1
                    travelers = [k for k in changed["blades"]
                                 if pre_t["blades"][k][1] == src
                                 and post_t["blades"][k][1] == ncid]
                    for k in travelers:
                        changed["blades"].remove(k)
                        mod_count -= 1
                    tset = {t[0] for t in travelers}
                    for k in [k for k in added["reblades"]
                              if k[2] == "name-ref" and k[0] in tset]:
                        added["reblades"].remove(k)
                        mod_count -= 1
                elif ov == "chain_merge":
                    fold, into = om["fold_id"], om["into_id"]
                    for k in [k for k in changed["blades"]
                              if pre_t["blades"][k][1] == fold
                              and post_t["blades"][k][1] == into]:
                        changed["blades"].remove(k)
                        mod_count -= 1
                    pre_fold_map = {k[1] for k in pre_t["chain_intention_map"]
                                    if k[0] == fold}
                    for k in [k for k in added["chain_intention_map"]
                              if k[0] == into and k[1] in pre_fold_map]:
                        added["chain_intention_map"].remove(k)
                        mod_count -= 1
                    for k in [k for k in removed["chain_intention_map"]
                              if k[0] == fold]:
                        removed["chain_intention_map"].remove(k)
                        mod_count -= 1
                    retargeted = set()
                    resourced = set()
                    for k in [k for k in removed["reblades"]
                              if k[1] == fold or k[0] == fold]:
                        removed["reblades"].remove(k)
                        mod_count -= 1
                        if k[1] == fold:  # an incoming link retargets
                            retargeted.add((k[0], k[2]))
                        if k[0] == fold:  # an outgoing link re-sources
                            # (user ruling 2026-12-07: re-sourced to the
                            # survivor, NOT deleted -- the incoming
                            # treatment mirrored outward)
                            resourced.add((k[1], k[2]))
                    for k in [k for k in added["reblades"]
                              if k[1] == into and (k[0], k[2]) in retargeted]:
                        added["reblades"].remove(k)
                        mod_count -= 1
                    for k in [k for k in added["reblades"]
                              if k[0] == into and (k[1], k[2]) in resourced]:
                        added["reblades"].remove(k)
                        mod_count -= 1
                elif ov == "blade_delete":
                    for k in [k for k in removed["reblades"]
                              if k[0] == oa["blade_id"]]:
                        removed["reblades"].remove(k)
                        mod_count -= 1
                elif ov == "chain_delete":
                    if "chain_id" in oa:
                        dcid = oa["chain_id"]
                    else:  # name-addressed: the sole removed header
                        self.assertEqual(len(removed["chains"]), 1)
                        dcid = removed["chains"][0][0]
                    # the doomed chain's blades: every pre-verb slot of
                    # it dies with the header (its post order is gone)
                    dead = set(pre_o.get(dcid, []))
                    for k in [k for k in removed["blades"]
                              if k[0] in dead]:
                        removed["blades"].remove(k)
                        mod_count -= 1
                    for k in [k for k in removed["chain_intention_map"]
                              if k[0] == dcid]:
                        removed["chain_intention_map"].remove(k)
                        mod_count -= 1
                    for k in [k for k in removed["reblades"]
                              if k[0] == dcid or k[0] in dead]:
                        removed["reblades"].remove(k)
                        mod_count -= 1
                elif ov == "open_item" and oa.get("action") == "delete":
                    if "open_item_id" in oa:
                        oid = oa["open_item_id"]
                    else:  # name-addressed: the sole removed item
                        self.assertEqual(len(removed["open_items"]), 1)
                        oid = removed["open_items"][0][0]
                    for k in [k for k in removed["reblades"] if k[0] == oid]:
                        removed["reblades"].remove(k)
                        mod_count -= 1
                elif ov == "intention" and oa.get("action") == "move":
                    # the move's map changes are verb-inherent
                    # consequences (ruled 2026-12-06): the source
                    # membership deaths + the destination membership
                    # inserts are UNCLAIMED (the move rows' subject is
                    # the source intention, whose entity row is
                    # unmodified -- the move rows are the ruled extras
                    # below); a fresh destination's entity mint IS
                    # claimed 1:1 by its put ride-along (counted in
                    # mod_count, not excluded). Single-op scope: the
                    # whole request IS the move, so every map
                    # add/remove belongs to it.
                    for k in list(removed["chain_intention_map"]):
                        removed["chain_intention_map"].remove(k)
                        mod_count -= 1
                    for k in list(added["chain_intention_map"]):
                        added["chain_intention_map"].remove(k)
                        mod_count -= 1
                elif ov in ("blade_insert", "blade_edit"):
                    # the autolink name-refs: mints + stale removals,
                    # src = the blade this op wrote (disk-only, ruled
                    # 2026-12-02 -- replay re-fires the blade write)
                    if ov == "blade_edit":
                        written = {oa["blade_id"]}
                    else:  # the blade(s) inserted into this op's chain
                        written = {k[0] for k in added["blades"]
                                   if post_t["blades"][k][1]
                                   == oa.get("chain")}
                    for k in [k for k in added["reblades"]
                              if k[2] == "name-ref" and k[0] in written]:
                        added["reblades"].remove(k)
                        mod_count -= 1
                    for k in [k for k in removed["reblades"]
                              if k[2] == "name-ref" and k[0] in written]:
                        removed["reblades"].remove(k)
                        mod_count -= 1
            # name-ref SYNC (user ruling 2026-12-25): a name-ref edge
            # added in a write whose target entity was MINTED IN THIS
            # WRITE is sync-territory -- it is UNCLAIMED (disk-only,
            # replay re-fires the mint verb and the sync re-derives)
            # unless an explicit reblade_put op in the write PRODUCED A
            # ROW for it: a bare put onto a sync-minted edge is an
            # identical re-put (a true no-op -- claims nothing); a put
            # carrying a note MODIFIES the edge row -> claims exactly
            # ONE row (the 2026-12-09 note rule). Puts onto PRE-EXISTING
            # targets keep the row-for-row accounting (never excluded
            # here). The prediction is ops+args-derived (the oracle's
            # independence): no sidecar read.
            explicit_nameref_puts = {}
            for ov, oa, om in ops:
                if ov == "reblade_put" and oa.get("kind") == "name-ref":
                    explicit_nameref_puts[(oa.get("src"), oa.get("dst"))] = oa
            sync_targets = set()
            for table in ("chains", "intentions", "open_items"):
                sync_targets.update(k[0] for k in added[table])
            for k in [k for k in added["reblades"]
                      if k[2] == "name-ref" and k[1] in sync_targets]:
                put = explicit_nameref_puts.get((k[0], k[1]))
                if put is None or put.get("note") is None:
                    added["reblades"].remove(k)
                    mod_count -= 1
            # user-ruled claimed rows: the split's driver row (claims the
            # UNMODIFIED source header) and the same-chain move's O1 row
            # (the blade row moves in place; only the excluded order table
            # changed -- the snapshot's anchor must exist). The merge's
            # driver claims a MODIFIED row (the fold header's death), so
            # it adds nothing here. A
            # positionally-identical same-chain move is a TRUE NO-OP
            # (2026-12-01 ruling: zero rows) -- detected data-driven:
            # its chain's pre and post slot lists agree.
            extra = 0
            for ov, oa, om in ops:
                if ov == "chain_split":
                    extra += 1
                elif ov == "blade_move" and om.get("same_chain") and any(
                        pre_o.get(c) != post_o.get(c)
                        for c in om.get("touched", [])):
                    extra += 1
            # the ruling-family claimed rows that carry no row
            # modification of their own: a ruling move (the edge pair is
            # unclaimed, the rulings row unmodified), a ruling detach
            # (ONE row per detach CALL -- the 2026-12-20 redesign moved
            # the per-parent fan-out into the admin rows), the
            # orphan-rescue row (the rescue's preemptive put; the
            # fresh pen's intention row is claimed 1:1 by its own
            # intention / put row -- user ruling 2026-12-18), the
            # split's clone/move disposition rows, and a
            # ruling put that gains a parent WITHOUT a content change
            # (the rulings row is unmodified on disk -- parentage lives
            # in the excluded ruling_order -- the O1 row is the
            # snapshot's anchor: the same category as the same-chain
            # move's O1 row). Visit 7 stamped the ruling tokens: the
            # old `field == "ruled-at"` edge-row discriminator
            # degenerated -- the clone / rescue edge rows are picked up
            # by the subject_uuid clause instead (their ruling row is
            # UNMODIFIED on disk: parentage lives in the excluded
            # ruling_order + the disk-only edges).
            extra += sum(
                1 for r in rows
                if r["op"].startswith(("ruling / move", "ruling / detach"))
                or (r["op"] in RULING_PUT_FAMILY
                    and r["subject_uuid"]
                    not in {k[0] for k in added["rulings"]}
                    and r["subject_uuid"] not in {k[0] for k
                                                  in changed["rulings"]}))
            # an intention move row claims NO row modification of its own
            # (the source entity row is unmodified; the map changes are
            # the unclaimed exclusions above) -- the same ruled-extra
            # category as the ruling move/detach rows
            extra += sum(1 for r in rows if r["op"] == "intention / move")

            self.assertEqual(
                len(rows), mod_count + extra,
                f"{label}: {len(rows)} history rows vs {mod_count + extra} "
                f"(modified {mod_count} + ruled extras {extra})")

            # -- (b) id validity + sequence + the 1:1 mirror -------------
            pks = set()
            for table in IN_SCOPE:
                for key in set(pre_t[table]) | set(post_t[table]):
                    pks.update(key)  # pk components: the entity uuids
            for r in rows:
                self.assertIn(r["subject_uuid"], pks,
                              f"{label}: {r} names a dead or foreign uuid")
            self.assertEqual([r["write_rank_ordinal"] for r in rows],
                             list(range(1, len(rows) + 1)),
                              f"{label}: write_rank_ordinal must run 1..N")
            if rows:
                first = rows[0]["history_ordinal"]
                self.assertEqual(
                    [r["history_ordinal"] for r in rows],
                    list(range(first, first + len(rows))),
                    f"{label}: history_ordinal must be a dense run")
            mirror = self.main.execute(
                "SELECT r.history_ordinal, s.uuid AS subject_uuid "
                "FROM history_refs r "
                "JOIN uuids u ON u.uuid_ordinal = r.write_uuid_ordinal "
                "JOIN uuids s ON s.uuid_ordinal = r.subject_uuid_ordinal "
                "WHERE u.uuid = ? "
                "ORDER BY r.history_ordinal", (wid,)).fetchall()
            self.assertEqual(
                [(r["history_ordinal"], r["subject_uuid"]) for r in mirror],
                [(r["history_ordinal"], r["subject_uuid"]) for r in rows],
                f"{label}: the 1:1 mirror must match the sidecar row-for-row")

            # -- (c) the historical_blade_order snapshots ----------------
            hbo = self._hbo_rows(wid)
            if not rows:
                self.assertEqual(
                    hbo, [],
                    f"{label}: a zero-event write leaves no snapshot rows")
            else:
                changed_order = {c for c, l in post_o.items()
                                 if pre_o.get(c, []) != l}
                touched_all = {c for _ov, t in resolved for c in t}
                self.assertLessEqual(
                    changed_order, touched_all,
                    f"{label}: order changed on an untouched chain "
                    f"{changed_order - touched_all}")
                # Shift-gate simulation (visit 5, ruled 2026-12-07): the
                # twin fires ONLY for genuine rebuilds -- an existing
                # blade's slot position changed. For the blade ops the
                # model simulates the working slot lists op-by-op (a
                # batch evolves them): tail appends / tail deletes /
                # tail landings expect ZERO rows. chain_split keeps its
                # as-is changed_order logic; chain_merge is TWIN-EXEMPT
                # (user ruling 2026-12-07: the append is intrinsic).
                work = {c: list(l) for c, l in pre_o.items()}

                def _chain_of(bid):
                    for c, l in work.items():
                        if bid in l:
                            return c
                    return None

                def _idx(oa, limit):
                    i = oa.get("index")
                    return limit if i is None else i

                sim_expect = {}  # op index -> {chain_id: post-op list}
                # the mid-chain inserts' expected argument rows (user
                # ruling 2026-12-26): op index -> insert_at_index; the
                # insert NO LONGER fires the twin (validated below)
                bi_expect = {}
                # a batch's per-op results (the inserted blade's REAL
                # uuid rides op res -- the sim must place the actual id)
                op_res = (res["ops"] if isinstance(res, dict)
                          and "ops" in res else None)
                for pos_i, ((ov, _t), (_ov, oa, _om)) in enumerate(
                        zip(resolved, ops)):
                    if ov == "blade_insert":
                        c = oa["chain"]
                        before = work.setdefault(c, [])
                        idx = _idx(oa, len(before))
                        new_bid = (op_res[pos_i] if op_res else res
                                   )["blade"]["blade_id"]
                        work[c] = before[:idx] + [new_bid] + before[idx:]
                        # the twin is RETIRED for the insert: a mid-chain
                        # insert's position rides historical_blade_inserts
                        # (bi_expect); a tail append writes NOTHING
                        sim_expect[pos_i] = {}
                        if idx < len(before):
                            bi_expect[pos_i] = idx
                    elif ov == "blade_delete":
                        c = _chain_of(oa["blade_id"])
                        before = work[c]
                        work[c] = [b for b in before if b != oa["blade_id"]]
                        # the twin is RETIRED for delete (user ruling
                        # 2026-12-26): delete records NOTHING beyond
                        # its claimed row -- NO twin rows on either leg
                        sim_expect[pos_i] = {}
                    elif ov == "blade_move":
                        bid = oa["blade_id"]
                        src = _chain_of(bid)
                        dst = oa.get("to_chain")
                        if dst is None or dst == src:
                            before = work[src]
                            pos = before.index(bid)
                            idx = _idx(oa, len(before) - 1)
                            if idx == pos:
                                sim_expect[pos_i] = {}  # J1 true no-op
                            else:
                                rest = [b for b in before if b != bid]
                                work[src] = rest[:idx] + [bid] + rest[idx:]
                                sim_expect[pos_i] = {src: list(work[src])}
                        else:
                            before_src = work[src]
                            src_shift = bid != before_src[-1]
                            before_dst = list(work.get(dst, []))
                            idx = _idx(oa, len(before_dst))
                            work[src] = [b for b in before_src if b != bid]
                            work[dst] = (before_dst[:idx] + [bid]
                                         + before_dst[idx:])
                            exp = {}
                            if src_shift and work[src]:
                                exp[src] = list(work[src])
                            if idx < len(before_dst):
                                exp[dst] = list(work[dst])
                            sim_expect[pos_i] = exp
                groups = {}  # anchor history_ordinal -> {chain_id: [rows]}
                for r in hbo:
                    groups.setdefault(r["history_ordinal"], {}) \
                           .setdefault(r["chain_id"], []).append(r)
                for hid, chains in groups.items():
                    for cid, g in chains.items():
                        self.assertEqual(
                            [r["blade_pos"] for r in g], list(range(len(g))),
                            f"{label}: gapless pos for chain {cid}")
                # per-op precision (stronger than the old write-level
                # latest-equals-post check): every expected anchor group
                # equals the SIMULATED post-op slot list for its chain --
                # the recorded outcome carries the positions. The
                # mid-chain insert's position argument rides
                # historical_blade_inserts (user ruling 2026-12-26 --
                # validated below); the twin carries the move rebuilds
                # (delete's twin is retired -- user ruling 2026-12-26).
                expect_tagged = {}
                for pos_i, ((ov, t), (_ov, oa, _om)) in enumerate(
                        zip(resolved, ops)):
                    if ov == "blade_move":
                        op_expect = sim_expect[pos_i]
                    elif ov in ("blade_insert", "blade_delete"):
                        # the twin is RETIRED for insert (position
                        # argument rides historical_blade_inserts) and
                        # for delete (user ruling 2026-12-26: delete
                        # records NOTHING beyond its claimed row) --
                        # NO twin rows expected
                        op_expect = {}
                    elif ov == "chain_split":
                        # M4 (user ruling 2026-12-25): the split no longer
                        # fires the historical_blade_order twin -- its travel
                        # rides historical_split_travel (validated in the
                        # split-travel block below). NO twin rows expected.
                        op_expect = {}
                    elif ov == "chain_merge":
                        # TWIN-EXEMPT (user ruling 2026-12-07): the append
                        # is intrinsic -- the replay unit is the verb
                        # itself; merge writes NO order rows
                        continue
                    else:
                        continue  # no blade-order axis for other verbs
                    if not op_expect:
                        continue  # shift gate: no order change or ended empty
                    hid = self._anchor_hid(rows, ov, oa, _om)
                    self.assertIn(
                        hid, groups,
                        f"{label}: {ov} anchor {hid} has no snapshot rows")
                    self.assertEqual(
                        set(groups[hid]), set(op_expect),
                        f"{label}: {ov} snapshot chains "
                        f"{set(groups[hid])} != {set(op_expect)}")
                    for cid, exp_list in op_expect.items():
                        self.assertEqual(
                            [r["blade_id"] for r in groups[hid][cid]],
                            exp_list,
                            f"{label}: {ov} snapshot for {cid} (anchor "
                            f"{hid}) != the simulated post-op list")
                    expect_tagged[hid] = set(op_expect)
                self.assertEqual(
                    set(groups), set(expect_tagged),
                    f"{label}: snapshot groups {set(groups)} != "
                    f"{set(expect_tagged)}")
                # M4 split-travel recording (user ruling 2026-12-25): the
                # split's travel rides historical_split_travel -- ONE row per
                # moved blade, travel_rank 1-based in the blades[] argument
                # order, anchored on the driver row, new_chain = the split's
                # minted chain. The split fires NO historical_blade_order twin
                # rows (checked per split below).
                st_groups = {}
                for r in self._split_travel_rows(wid):
                    st_groups.setdefault(r["history_ordinal"], []).append(r)
                for (ov, t), (_ov, oa, _om) in zip(resolved, ops):
                    if ov != "chain_split":
                        continue
                    moved = oa["blades"]  # the argument order
                    new_c = [c for c in t if c not in pre_hdr_ids]
                    self.assertEqual(len(new_c), 1,
                                     f"{label}: split chain")
                    nid = new_c[0]
                    anchor = self._anchor_hid(rows, ov, oa, _om)
                    got = [(r["new_chain_id"], r["blade_id"], r["travel_rank"])
                           for r in st_groups.get(anchor, [])]
                    want = [(nid, b, i + 1) for i, b in enumerate(moved)]
                    self.assertEqual(
                        got, want,
                        f"{label}: split-travel rows {got} != {want}")
                    self.assertNotIn(
                        anchor, groups,
                        f"{label}: split wrote blade-order twin rows")
                # mid-chain-insert argument rows (user ruling 2026-12-26):
                # ONE historical_blade_inserts row per reordered insert --
                # the position argument verbatim (0-based, pre-state),
                # anchored on the insert's OWN history row; the chain/blade
                # endpoints resolve off the historical_blades family row.
                # The twin does NOT fire for the insert (the group-equality
                # check above already excludes its anchor from `groups`).
                bi_groups = {}
                for r in self._blade_insert_rows(wid):
                    bi_groups.setdefault(r["history_ordinal"], []).append(r)
                for pos_i, ((ov, t), (_ov, oa, _om)) in enumerate(
                        zip(resolved, ops)):
                    if ov != "blade_insert" or pos_i not in bi_expect:
                        continue
                    idx = bi_expect[pos_i]
                    anchor = self._anchor_hid(rows, ov, oa, _om)
                    got = [(r["chain_id"], r["blade_id"], r["insert_at_index"])
                           for r in bi_groups.get(anchor, [])]
                    new_bid = (op_res[pos_i] if op_res else res
                               )["blade"]["blade_id"]
                    want = [(oa["chain"], new_bid, idx)]
                    self.assertEqual(
                        got, want,
                        f"{label}: blade-insert argument rows {got} != {want}")
                # no orphan argument rows: every row's anchor is a
                # mid-chain insert's own row
                for hid in bi_groups:
                    self.assertIn(
                        hid,
                        [r["history_ordinal"] for r in rows
                         if r["op"] == "blade / insert / reordered"],
                        f"{label}: blade-insert row anchored on "
                        f"non-reordered-insert history {hid}")

            # -- (c2) the ruling twin log + the admin log -------------
            # the 2026-12-20 recording redesign
            # (scratch/RULING_RECORDING_SPEC.md): historical_ruling_order
            # carries TWO styles -- (a) put PLACEMENTS (one row per
            # SUPPLIED parent, the ruling's slot under it, NOT the full
            # list, anchored on the put's own row) and (b) move/detach
            # REORDER SETS (the departing parent's new full post list,
            # ONLY for a reordered departure -- the shift gate: a tail
            # departure gaps nothing; phase 4: the aggregate rides the
            # op token; a move's destination is always a tail append
            # and never reorders). historical_ruling_admin logs the
            # parentage TRANSFERS (move = 1 row; detach = 1 row per
            # popped parent; the split's move dispositions anchor on
            # the driver). All are sibling append-only logs OUTSIDE the
            # bijection subject set (no history rows, no history_refs
            # mirror -- the order-twin parity).
            hra = self._hra_rows(wid)
            hro = self._hro_rows(wid)
            if not rows:
                self.assertEqual(
                    hro, [],
                    f"{label}: a zero-event write leaves no ruling "
                    "twin rows")
                self.assertEqual(
                    hra, [],
                    f"{label}: a zero-event write leaves no admin rows")
            else:
                r_changed = {p for p, l in post_ro.items()
                             if pre_ro.get(p, []) != l}
                r_touched_all = {p for _ov, t in r_resolved for p in t}
                self.assertLessEqual(
                    r_changed, r_touched_all,
                    f"{label}: a ruling list changed on an untouched "
                    f"parent {r_changed - r_touched_all}")
                # structural: anchors are this write's rows; every twin
                # row references a (parent, ruling) pair that EXISTS in
                # the post state. Phase 4: the admin rows carry NO flag
                # -- per-parent variance lives in the reorder-set
                # PRESENCE (the coverage derivation below)
                hids_in_write = {r["history_ordinal"] for r in rows}
                op_by_hid = {r["history_ordinal"]: r["op"] for r in rows}
                post_pairs = {(p, rid) for p, l in post_ro.items()
                              for rid in l}
                for r in hro:
                    self.assertIn(
                        r["history_ordinal"], hids_in_write,
                        f"{label}: twin row {r} anchors outside the write")
                    self.assertIn(
                        (r["parent_id"], r["ruling_id"]), post_pairs,
                        f"{label}: twin row {r} references a pair absent "
                        "from the post state")
                for a in hra:
                    self.assertIn(
                        a["history_ordinal"], hids_in_write,
                        f"{label}: admin row {a} anchors outside the write")
                # the exhaustive accounting: expected admin rows +
                # reorder sets + placement coverage, derived from the
                # pre/post ruled-at edges and the op args
                pre_ra = {(k[0], k[1]) for k in pre_t["reblades"]
                          if k[2] == "ruled-at"}
                post_ra = {(k[0], k[1]) for k in post_t["reblades"]
                           if k[2] == "ruled-at"}
                exp_admin = []   # (parent, extra) -- phase 4: no flag
                covered = set()  # (hid, parent, ruling, pos) twin rows
                for (ov, oa, om), (_rov, rch) in zip(ops, resolved):
                    if ov == "ruling" and oa.get("action") == "move":
                        rid = oa.get("ruling_id") or next(
                            r["subject_uuid"] for r in rows
                            if r["op"].startswith("ruling / move"))
                        srcs = sorted(p for (p, d) in pre_ra if d == rid)
                        self.assertEqual(
                            len(srcs), 1,
                            f"{label}: a 1:1 move needs exactly one "
                            f"pre-parent, got {srcs}")
                        src = srcs[0]
                        pre_l = pre_ro.get(src, [])
                        reordered = pre_l.index(rid) < len(pre_l) - 1
                        exp_admin.append((src, oa["to_parent"]))
                        hid = self._anchor_hid(rows, ov, oa, om)
                        if reordered and post_ro.get(src):
                            for pos, rid2 in enumerate(post_ro[src]):
                                covered.add((hid, src, rid2, pos))
                    elif ov == "ruling" and oa.get("action") == "detach":
                        rid = oa["ruling_id"]
                        popped = sorted(p for (p, d) in pre_ra
                                        if d == rid and (p, d) not in post_ra)
                        for p in popped:
                            exp_admin.append((p, None))
                        hid = self._anchor_hid(rows, ov, oa, om)
                        for p in popped:
                            pre_l = pre_ro.get(p, [])
                            if pre_l.index(rid) < len(pre_l) - 1 \
                                    and post_ro.get(p):
                                for pos, rid2 in enumerate(post_ro[p]):
                                    covered.add((hid, p, rid2, pos))
                        # the rescue's preemptive put: a NEW post edge
                        # (the pen) leads a ruling/put row whose anchor
                        # carries the pen placement
                        gained = sorted(p for (p, d) in post_ra
                                        if d == rid and (p, d) not in pre_ra)
                        put_rows = [r["history_ordinal"] for r in rows
                                    if r["op"] in RULING_PUT_FAMILY
                                    and r["subject_uuid"] == rid]
                        if gained:
                            self.assertEqual(
                                len(put_rows), 1,
                                f"{label}: the rescue mints one preemptive "
                                "put row")
                            pen = gained[0]
                            covered.add((put_rows[0], pen, rid,
                                         post_ro[pen].index(rid)))
                    elif ov == "chain_split":
                        new_c = [c for c in rch if c not in pre_hdr_ids]
                        self.assertEqual(len(new_c), 1)
                        new_c = new_c[0]
                        src = [c for c in rch if c in pre_hdr_ids][0]
                        moved = oa.get("move_rulings") or []
                        stayed = oa.get("stay_rulings") or []
                        driver = self._anchor_hid(rows, ov, oa, om)
                        for rid in moved:
                            exp_admin.append((src, new_c))
                        if moved and any(
                                pre_ro.get(src, []).index(rid)
                                < len(pre_ro.get(src, [])) - 1
                                for rid in moved) and post_ro.get(src):
                            for pos, rid2 in enumerate(post_ro[src]):
                                covered.add((driver, src, rid2, pos))
                        # the clones: every pre-parented ruling of the
                        # source minus the moved / stayed dispositions
                        # gains the new chain (a put -> ONE placement on
                        # the clone's OWN row)
                        for rid in [r["subject_uuid"] for r in rows
                                    if r["op"] in RULING_PUT_FAMILY]:
                            if rid in moved or rid in stayed:
                                continue
                            clone_hid = [r["history_ordinal"] for r in rows
                                         if r["op"] in RULING_PUT_FAMILY
                                         and r["subject_uuid"] == rid][0]
                            covered.add((clone_hid, new_c, rid,
                                         post_ro[new_c].index(rid)))
                    elif ov == "ruling" and oa.get("action") == "delete":
                        # AS-BUILT (the 2026-12-20 redesign is SILENT on
                        # delete; the core kept the visit-7 style
                        # snapshot): the sole parent's COMPLETE post
                        # list, if non-empty, rides the delete row
                        # (ungated -- pinned as built, flagged for the
                        # record). Cascade kills (the three delete
                        # verbs) mint nothing -- the handler never runs.
                        rid = oa.get("ruling_id") or next(
                            r["subject_uuid"] for r in rows
                            if r["op"].startswith("ruling / delete"))
                        sole = sorted(p for (p, d) in pre_ra if d == rid)
                        self.assertEqual(len(sole), 1)
                        hid = self._anchor_hid(rows, ov, oa, om)
                        for pos, rid2 in enumerate(post_ro.get(sole[0], [])):
                            covered.add((hid, sole[0], rid2, pos))
                    elif ov == "ruling" and oa.get("action") == "put" \
                            and verb == "ruling":
                        # a STANDALONE put that minted a row: ONE
                        # placement per SUPPLIED parent on the put's own
                        # row (the judgment call: every supplied parent,
                        # not just freshly-gained ones). The pos is read
                        # from the POST list -- sound for a single-op
                        # write (gated on verb == "ruling"; a batch's
                        # later ops could move the list).
                        put_rows = [r for r in rows
                                    if r["op"] in RULING_PUT_FAMILY]
                        if put_rows:
                            rid = put_rows[0]["subject_uuid"]
                            hid = put_rows[0]["history_ordinal"]
                            for p in dict.fromkeys(oa.get("parents") or []):
                                covered.add((hid, p, rid,
                                             post_ro.get(p, []).index(rid)))
                # the admin accounting: the multiset matches, and every
                # admin row anchors on a transfer-carrying op (phase 4:
                # the move/detach tokens are qualified)
                act_admin = sorted((a["parent_id"], a["extra_id"])
                                   for a in hra)
                self.assertEqual(
                    act_admin, sorted(exp_admin),
                    f"{label}: admin rows {act_admin} != expected "
                    f"{sorted(exp_admin)}")
                for a in hra:
                    op = op_by_hid[a["history_ordinal"]]
                    self.assertTrue(
                        op == "chain / split"
                        or op.startswith(("ruling / move",
                                          "ruling / detach")),
                        f"{label}: admin row {a} anchors on a "
                        f"{op} row")
                # the twin completeness: every twin row is a covered
                # placement / reorder-set row, or a host-side placement
                # (the host-side `rulings` arrays mint placements the
                # model does not derive -- entry ids ride the response,
                # not the args; structural checks above still bind them)
                for r in hro:
                    key = (r["history_ordinal"], r["parent_id"],
                           r["ruling_id"], r["ruling_pos"])
                    if key in covered:
                        continue
                    self.assertIn(
                        op_by_hid[r["history_ordinal"]],
                        RULING_PUT_FAMILY,
                        f"{label}: stray twin row {r} under a "
                        f"{op_by_hid[r['history_ordinal']]} anchor")

            # -- (d) the reblade rows == the explicit reblade ops --------
            # (ruled 2026-12-02: the autolink name-refs, the split's
            # traveler refs, and the merge's retarget pair are disk-only
            # -- only EXPLICIT reblade_put / reblade_delete claim rows,
            # and an idempotent duplicate add claims none.) The row
            # carried (uuid=src, field=kind, dst in new_val/old_val).
            # Visit 6 stamped the value slots (the kind + dst + note
            # ride historical_reblades) -- the row identity is op +
            # subject_uuid (the src) alone; multiplicity matters, so LISTS.
            add_rows = sorted(r["subject_uuid"] for r in rows
                              if r["op"] == "reblade / put")
            rem_rows = sorted(r["subject_uuid"] for r in rows
                              if r["op"] == "reblade / delete")
            exp_add, exp_rem = [], []
            live = set(pre_t["reblades"])  # running: a batched op's
            for ov, oa, _om in ops:        # pre-state is the prior op's post
                if ov == "reblade_put":
                    t = (oa["src"], oa["dst"], oa["kind"])
                    if t not in live:
                        exp_add.append(oa["src"])
                    # else an idempotent duplicate: zero-event
                    live.add(t)
                elif ov == "reblade_delete":
                    t = (oa["src"], oa["dst"], oa["kind"])
                    self.assertIn(t, live,
                                  f"{label}: reblade_delete of an absent link")
                    exp_rem.append(oa["src"])
                    live.discard(t)
            self.assertEqual(add_rows, sorted(exp_add),
                             f"{label}: reblade_put rows != the explicit "
                             f"reblade_put ops")
            self.assertEqual(rem_rows, sorted(exp_rem),
                             f"{label}: reblade_delete rows != the explicit "
                             f"reblade_delete ops")

    # ------------------------------------------------------------------
    # pickers (live state, deterministic per seed)
    # ------------------------------------------------------------------

    def _q(self, sql, params=()):
        return self.main.execute(sql, params).fetchone()

    def _qa(self, sql, params=()):
        return self.main.execute(sql, params).fetchall()

    def _orders(self, cid):
        return [r["blade_id"] for r in self.main.execute(
            "SELECT blade_id FROM vBlade_order WHERE chain_id = ? ORDER BY blade_pos",
            (cid,))]

    def _alive(self, table, eid):
        # walk 2 pass C: chains' PK ordinalized -- liveness reads route
        # through vChains (renders the uuid under the existing key).
        idcol = {"chains": "chain_id",
                  "rulings": "ruling_id",
                  "blades": "blade_id"}.get(table, "id")
        # walk 2 pass D: blades' PK ordinalized -- vBlades likewise.
        tbl = {"chains": "vChains", "blades": "vBlades",
                   "rulings": "vRulings"}.get(table, table)
        return self.main.execute(
            f"SELECT 1 FROM {tbl} WHERE {idcol} = ?", (eid,)).fetchone() is not None

    def _chain_counts(self):
        # aggregate only -- no uuid-ordered selection
        return {r["chain_id"]: r["c"] for r in self.main.execute(
            "SELECT chain_id, COUNT(*) c FROM vBlade_order GROUP BY chain_id")}

    def _first_chain(self, exclude=()):
        """First LIVE chain in feed order (the registry), skipping the
        excluded ids. None if the registry holds none."""
        for cid in self.chain_reg:
            if cid not in exclude and self._alive("chains", cid):
                return cid
        return None

    def _first_blade(self):
        """First live blade in feed order. None if the registry holds none."""
        for bid in self.blade_reg:
            if self._alive("blades", bid):
                return bid
        return None

    def _pick_ruling(self, want, skip=None):
        """(ruling_id, parent_id, count, parents) for the first ruling in
        feed order whose LIVE-parent count satisfies want(count) -- the
        parent taken is the first by slot order (pos, deterministic).
        skip(cand) (optional) vetoes a candidate whole (e.g. the pen as a
        sole parent, whose detach the server refuses). The DB supplies
        only the boolean/aggregate state; the iteration order is the
        registry."""
        counts = {r["ruling_id"]: r["c"] for r in self.main.execute(
            "SELECT ruling_id, COUNT(*) c FROM vRuling_order GROUP BY ruling_id")}
        for rid in self.ruling_reg:
            if not self._alive("rulings", rid):
                continue
            if want(counts.get(rid, 0)):
                parents = [r["parent_id"] for r in self.main.execute(
                    "SELECT parent_id FROM vRuling_order "
                    "WHERE ruling_id = ? ORDER BY ruling_pos", (rid,))]
                cand = {"ruling_id": rid, "parent_id": parents[0],
                        "count": len(parents), "parents": parents}
                if skip is not None and skip(cand):
                    continue
                return cand
        return None

    def _chain_with(self, n):
        counts = self._chain_counts()
        for cid in self.chain_reg:
            if counts.get(cid, 0) >= n and self._alive("chains", cid):
                return cid
        self.fail(f"no chain with >= {n} blades")

    def _other_chain(self, cid, n=1):
        counts = self._chain_counts()
        for c in self.chain_reg:
            if (c != cid and counts.get(c, 0) >= n
                    and self._alive("chains", c)):
                return c
        self.fail(f"no chain distinct from {cid} with >= {n} blades")

    def _next_nonce(self):
        return NONCE[len(self._nonces)]

    def _live_reblade(self):
        """A reblade whose BOTH endpoints still resolve (deletes preserve
        incoming reblades -- the dangling ones are legal rows, just not
        valid reblade_put targets)."""
        r = self._q(
            "SELECT r.src_uuid, r.dst_uuid, r.reblade_kind FROM vReblades r "
            "WHERE (EXISTS (SELECT 1 FROM vChains h WHERE h.chain_id = r.dst_uuid) "
            "   OR EXISTS (SELECT 1 FROM vBlades b WHERE b.blade_id = r.dst_uuid) "
            "   OR EXISTS (SELECT 1 FROM vIntentions i WHERE i.intention_id = r.dst_uuid) "
            "   OR EXISTS (SELECT 1 FROM vOpen_items o WHERE o.open_item_id = r.dst_uuid)) "
            "  AND (EXISTS (SELECT 1 FROM vChains h2 WHERE h2.chain_id = r.src_uuid) "
            "   OR EXISTS (SELECT 1 FROM vBlades b2 WHERE b2.blade_id = r.src_uuid) "
            "   OR EXISTS (SELECT 1 FROM vIntentions i2 WHERE i2.intention_id = r.src_uuid) "
            "   OR EXISTS (SELECT 1 FROM vOpen_items o2 WHERE o2.open_item_id = r.src_uuid)) "
            "ORDER BY r.src_uuid, r.reblade_kind, r.dst_uuid LIMIT 1")
        if r is None:
            all_rb = self._qa("SELECT COUNT(*) c FROM vReblades")[0]["c"]
            dst_live = self._qa(
                "SELECT COUNT(*) c FROM vReblades r WHERE "
                "(EXISTS (SELECT 1 FROM vChains h WHERE h.chain_id = r.dst_uuid) "
                " OR EXISTS (SELECT 1 FROM vBlades b WHERE b.blade_id = r.dst_uuid) "
                " OR EXISTS (SELECT 1 FROM vIntentions i WHERE i.intention_id = r.dst_uuid) "
                " OR EXISTS (SELECT 1 FROM vOpen_items o WHERE o.open_item_id = r.dst_uuid))")[0]["c"]
            src_live = self._qa(
                "SELECT COUNT(*) c FROM vReblades r WHERE "
                "(EXISTS (SELECT 1 FROM vChains h WHERE h.chain_id = r.src_uuid) "
                " OR EXISTS (SELECT 1 FROM vBlades b WHERE b.blade_id = r.src_uuid) "
                " OR EXISTS (SELECT 1 FROM vIntentions i WHERE i.intention_id = r.src_uuid) "
                " OR EXISTS (SELECT 1 FROM vOpen_items o WHERE o.open_item_id = r.src_uuid))")[0]["c"]
            first = self._qa(
                "SELECT r.src_uuid, r.dst_uuid, r.reblade_kind "
                "FROM vReblades r "
                "ORDER BY r.src_uuid, r.reblade_kind, r.dst_uuid LIMIT 5")
            self.fail(f"no live reblade left: total={all_rb} dst_live={dst_live} "
                      f"src_live={src_live} first={first}")
        return r

    # ------------------------------------------------------------------
    # the battery
    # ------------------------------------------------------------------

    def test_battery(self):
        self._nonces = []
        rng = random.Random(SEED + 1)

        def txt(min_w=60, max_w=120, p=0.12, pools=None):
            if pools is None:
                pools = (self.int_names + self.chain_names + self.oi_names)
            return (self._text(rng, pools, min_w, max_w, p)
                    + " " + self._next_nonce())

        ints = self._qa(
            "SELECT intention_name FROM intentions ORDER BY intention_name LIMIT 3")
        ints = [r["intention_name"] for r in ints]

        # -- chains -------------------------------------------------------
        self._write("S1 chain_put create (3 existing intentions)",
                    "chain_put",
                    {"name": "Stress Alpha",
                     "intentions": [{"name": n} for n in ints]},
                    {"touched": []})
        self._write("S2 chain_put create (mints 2 new intention entities)",
                    "chain_put",
                    {"name": "Stress Beta",
                     "intentions": [
                         {"name": "Stress Stratum One"},
                         {"name": "Stress Stratum Two", "no_autolink": 1}]},
                    {"touched": []})
        alpha = self._q(
            "SELECT chain_id FROM vChains WHERE chain_name = 'Stress Alpha'")["chain_id"]
        self._write("S3 chain_put rename", "chain_put",
                    {"chain_id": alpha, "name": "Stress Alpha Renamed"},
                    {"touched": []})
        self._write("S4 chain_put no-op (zero-event)", "chain_put",
                    {"chain_id": alpha}, {"touched": []})
        self._write("S5 chain_put no-op (intentions all mapped, zero-event)",
                    "chain_put",
                    {"chain_id": alpha,
                     "intentions": [{"name": n} for n in ints]},
                    {"touched": []})

        # -- intentions ---------------------------------------------------
        self._write("S6 intention put (new entity)", "intention",
                    {"action": "put", "name": "Stress Int New"}, {})
        self._write("S7 intention put (refining-only: no_autolink 0->1, O1)",
                    "intention",
                    {"action": "put", "name": "Stress Int New",
                     "no_autolink": 1}, {})
        self._write("S8 intention put (refining-only: no_autolink 1->0, O1)",
                    "intention",
                    {"action": "put", "name": "Stress Int New",
                     "no_autolink": 0}, {})
        self._write("S9 intention put no-op (zero-event)", "intention",
                    {"action": "put", "name": "Stress Int New",
                     "no_autolink": 0}, {})
        self._write("S10 intention rename", "intention",
                    {"action": "rename", "name": "Stress Int New",
                     "new_name": "Stress Int Renamed"}, {})
        m = None
        for cid in self.chain_reg:
            if not self._alive("chains", cid):
                continue
            r = self._q(
                "SELECT i.intention_name FROM vChain_intention_map m "
                "JOIN vIntentions i ON i.intention_id = m.intention_id "
                "WHERE m.chain_id = ? ORDER BY i.intention_name LIMIT 1", (cid,))
            if r is not None:
                m = {"name": r["intention_name"], "chain_id": cid}
                break
        self._write("S11 intention detach (map row death)", "intention",
                    {"action": "detach", "name": m["name"],
                     "chain": m["chain_id"]}, {})
        # move: relocate two chains' membership from one intention to a
        # FRESH destination -- the put ride-along mints first (claimed
        # 1:1 by its own row); the map changes are verb-inherent
        # consequences (unclaimed) and the move rows are ruled extras
        src_i = self._q(
            "SELECT i.intention_id, i.intention_name FROM vIntentions i "
            "JOIN vChain_intention_map m ON m.intention_id = i.intention_id "
            "GROUP BY i.intention_id HAVING COUNT(*) >= 2 "
            "ORDER BY i.intention_name LIMIT 1")
        self.assertIsNotNone(
            src_i, "the battery leaves a 2+-member intention")
        movers = [cid for cid in self.chain_reg
                  if self._alive("chains", cid)
                  and self._q("SELECT 1 FROM vChain_intention_map "
                              "WHERE chain_id = ? AND intention_id = ?",
                              (cid, src_i["intention_id"]))][:2]
        self.assertEqual(len(movers), 2)
        self._write("S11a intention move (2 chains, fresh destination)",
                    "intention",
                    {"action": "move", "name": src_i["intention_name"],
                     "chain": movers,
                     "to_intention": "Stress Int Moved"},
                    {"touched": movers})

        # -- blades -------------------------------------------------------
        c1 = self._chain_with(1)
        self._write("S12 blade_insert (alias-bearing text)",
                    "blade_insert", {"chain": c1, "text": txt()},
                    {"touched": [c1]})
        c2 = self._chain_with(0)
        cname = self._q("SELECT chain_name FROM vChains WHERE chain_id = ?",
                        (c2,))["chain_name"]
        self._write("S13 blade_insert (text = a chain name verbatim)",
                    "blade_insert",
                    {"chain": c2, "text": f"{cname} {self._next_nonce()}"},
                    {"touched": [c2]})
        b14 = self._first_blade()
        target = self._q("SELECT chain_name FROM vChains WHERE chain_id = ?",
                         (self._first_chain(),))["chain_name"]
        self._write("S14 blade_edit (new text: refs minted, stale died)",
                    "blade_edit",
                    {"blade_id": b14,
                     "text": f"the {target} again {self._next_nonce()}"},
                    {})
        b15 = self._q("SELECT blade_id, blade_body FROM vBlades WHERE blade_id = ?",
                      (self._first_blade(),))
        self._write("S15 blade_edit identical text (zero-event)",
                    "blade_edit", {"blade_id": b15["blade_id"], "text": b15["blade_body"]}, {})
        src = self._chain_with(2)
        dst = self._other_chain(src)
        bid16 = self._orders(src)[0]
        self._write("S16 blade_move cross-chain", "blade_move",
                    {"blade_id": bid16, "to_chain": dst, "index": 0},
                    {"touched": [src, dst]})
        src = self._chain_with(3)
        o = self._orders(src)
        self._write("S17 blade_move same-chain (O1 row + snapshot)",
                    "blade_move",
                    {"blade_id": o[-1], "to_chain": src, "index": 0},
                    {"same_chain": True, "touched": [src]})
        src = self._chain_with(3)
        o = self._orders(src)
        self._write("S18 blade_move same-chain positionally identical "
                    "(true no-op: zero-event)", "blade_move",
                    {"blade_id": o[1], "to_chain": src, "index": 1},
                    {"same_chain": True, "touched": [src]})
        counts = self._chain_counts()
        one = None
        for cid in self.chain_reg:
            if self._alive("chains", cid) and counts.get(cid, 0) == 1:
                one = cid
                break
        self.assertIsNotNone(one, "the fixture needs a single-blade chain")
        src = one
        bid19 = self._orders(src)[0]
        dst = self._other_chain(src)
        self._write("S19 blade_move cross-chain emptying the source",
                    "blade_move",
                    {"blade_id": bid19, "to_chain": dst, "index": 0},
                    {"touched": [src, dst]})
        rb_srcs = {r["src_uuid"] for r in self.main.execute(
            "SELECT src_uuid FROM vReblades")}
        b20_id = None
        for bid in self.blade_reg:
            if bid not in rb_srcs and self._alive("blades", bid):
                b20_id = bid
                break
        self.assertIsNotNone(b20_id, "the fixture needs a reblade-free blade")
        b20 = self._q("SELECT blade_id, chain_id FROM vBlades WHERE blade_id = ?",
                      (b20_id,))
        c20 = self._other_chain(b20["chain_id"])
        self._write("S20a reblade_put (blade -> chain)", "reblade_put",
                    {"src": b20["blade_id"], "dst": c20, "kind": "source",
                     "note": "stress"}, {})
        self._write("S20b blade_delete (outgoing reblade dies)",
                    "blade_delete", {"blade_id": b20["blade_id"]},
                    {"touched": [b20["chain_id"]]})

        # -- splits / merges / deletes -------------------------------------
        self._write("S21a chain_put create (dedicated split source)",
                    "chain_put", {"name": "Stress Split Src"}, {})
        ssrc = self._q(
            "SELECT chain_id FROM vChains WHERE chain_name = 'Stress Split Src'")["chain_id"]
        for i in (1, 2):
            self._write(f"S21a.{i} blade_insert (split source blade)",
                        "blade_insert",
                        {"chain": ssrc,
                         "text": f"Stress Stratum Three marker {i} "
                                 f"{self._next_nonce()}"},
                        {"touched": [ssrc]})
        self._write("S21 chain_split (own-supplied-intention name-refs + "
                    "driver anchor)", "chain_split",
                    {"source": ssrc, "blades": self._orders(ssrc)[:1],
                     "name": "Stress Split New",
                     "intentions": [{"name": "Stress Stratum Three"}]},
                    {"touched": [ssrc, "__new__"]})
        ssrc2 = self._chain_with(3)
        self._write("S22 chain_split (plain)", "chain_split",
                    {"source": ssrc2, "blades": self._orders(ssrc2)[:2],
                     "name": "Stress Split Plain"},
                    {"touched": [ssrc2, "__new__"]})
        foldc = self._chain_with(2)
        intoc = self._other_chain(foldc)
        fsrc = self._orders(self._other_chain(foldc))[0]
        self._write("S23a reblade_put (incoming to the fold chain)",
                    "reblade_put", {"src": fsrc, "dst": foldc, "kind": "see"},
                    {})
        self._write("S23 chain_merge (travels + retarget pair)",
                    "chain_merge", {"into": intoc, "fold": foldc},
                    {"into_id": intoc, "fold_id": foldc,
                     "touched": [intoc, foldc]})
        counts = self._chain_counts()
        mapped = {r["chain_id"] for r in self.main.execute(
            "SELECT chain_id FROM vChain_intention_map")}
        rsrc = {r["src_uuid"] for r in self.main.execute(
            "SELECT src_uuid FROM vReblades")}
        rdst = {r["dst_uuid"] for r in self.main.execute(
            "SELECT dst_uuid FROM vReblades")}
        efold = None
        for cid in self.chain_reg:
            if (self._alive("chains", cid)
                    and counts.get(cid, 0) == 0
                    and cid not in mapped and cid not in rsrc
                    and cid not in rdst):
                efold = cid
                break
        self.assertIsNotNone(efold, "the fixture needs a fully empty chain")
        intoc2 = self._other_chain(efold, 0)
        self._write("S24 chain_merge empty fold (driver-only: exactly "
                    "one row)", "chain_merge",
                    {"into": intoc2, "fold": efold},
                    {"into_id": intoc2, "fold_id": efold,
                     "touched": [intoc2, efold]})
        foldc3 = self._chain_with(1)
        intoc3 = self._other_chain(foldc3)
        tgt3 = self._first_chain(exclude=(foldc3, intoc3))
        self.assertIsNotNone(tgt3, "the fixture needs a third chain for S25")
        self._write("S25a reblade_put (outgoing from the fold header)",
                    "reblade_put",
                    {"src": foldc3, "dst": tgt3, "kind": "part-of"}, {})
        self._write("S25 chain_merge (fold outgoing reblade: subsumed "
                    "cascade, no rows)", "chain_merge",
                    {"into": intoc3, "fold": foldc3},
                    {"into_id": intoc3, "fold_id": foldc3,
                     "touched": [intoc3, foldc3]})
        counts = self._chain_counts()
        mapped = {r["chain_id"] for r in self.main.execute(
            "SELECT chain_id FROM vChain_intention_map")}
        cdel = None
        for cid in self.chain_reg:
            if (self._alive("chains", cid)
                    and counts.get(cid, 0) >= 1 and cid in mapped):
                cdel = cid
                break
        self.assertIsNotNone(cdel, "the fixture needs a blade+map chain")
        cbd = self._orders(cdel)[0]
        tgt4 = self._other_chain(cdel)
        self._write("S26a reblade_put (outgoing from a blade of the doomed "
                    "chain)", "reblade_put",
                    {"src": cbd, "dst": tgt4, "kind": "conflict"}, {})
        self._write("S26 chain_delete (header + blades + map + outgoing "
                    "reblades)", "chain_delete", {"chain_id": cdel},
                    {"touched": [cdel]})
        # -- reblade lifecycle (self-sufficient: the earlier steps' reblades
        # were consumed by the cascade deletes above; a fresh add -> dup ->
        # remove sequence needs no surviving state) ------------------------
        rbc = self._chain_with(1)
        rb_src = self._orders(rbc)[0]
        rb_dst = self._other_chain(rbc)
        self._write("S27a reblade_put (fresh)", "reblade_put",
                    {"src": rb_src, "dst": rb_dst, "kind": "see"}, {})
        self._write("S27b reblade_put duplicate (zero-event)", "reblade_put",
                    {"src": rb_src, "dst": rb_dst, "kind": "see"}, {})
        self._write("S27c reblade_delete", "reblade_delete",
                    {"src": rb_src, "dst": rb_dst, "kind": "see"}, {})

        # -- open items -----------------------------------------------------
        self._write("S28a open_item put (new, alias-bearing text)",
                    "open_item",
                    {"action": "put", "name": "Stress Task One",
                     "state": "open", "text": txt(40, 80, 0.1),
                     "current": 3, "total": 10, "priority": "high"}, {})
        self._write("S28b open_item put (update: state + freeform)",
                    "open_item",
                    {"action": "put", "name": "Stress Task One",
                     "state": "shelved", "due": "2026-12-05"}, {})
        self._write("S28c open_item put no-op (zero-event)", "open_item",
                    {"action": "put", "name": "Stress Task One",
                     "state": "shelved"}, {})
        oiid = self._q(
            "SELECT open_item_id FROM vOpen_items WHERE open_item_name = 'Stress Task One'")["open_item_id"]
        oi_tgt = self._first_chain()
        self._write("S29a reblade_put (outgoing from the open item)",
                    "reblade_put",
                    {"src": oiid, "dst": oi_tgt, "kind": "depends-on"}, {})
        self._write("S29 open_item delete (outgoing reblade dies)",
                    "open_item", {"action": "delete", "name": "Stress Task One"},
                    {})

        # -- rulings (the 21st tool, ruled 2026-12-03) --------------------
        rpar1 = self._chain_with(1)
        rpar2 = self._other_chain(rpar1)
        rpar3 = self._first_chain(exclude=(rpar1, rpar2))
        self.assertIsNotNone(rpar3, "the fixture needs a third chain for R1")
        self._write("R1 ruling put (fresh, two parents)", "ruling",
                    {"action": "put", "name": "Stress Ruling One",
                     "body": "stress ruling body",
                     "parents": [rpar1, rpar2]},
                    {"r_touched": [rpar1, rpar2]})
        self._write("R2 ruling put (no-op: same state, same parents)",
                    "ruling",
                    {"action": "put", "name": "Stress Ruling One",
                     "state": "active",
                     "parents": [rpar1, rpar2]}, {})
        self._write("R3 ruling put (state change: O1 row)", "ruling",
                    {"action": "put", "name": "Stress Ruling One",
                     "state": "final",
                     "parents": [rpar1, rpar2]}, {})
        r1 = self._q(
            "SELECT ruling_id FROM vRulings WHERE ruling_name = 'Stress Ruling One'")["ruling_id"]
        self._write("R4 ruling put (gained parent: O1 row + slot)",
                    "ruling",
                    {"action": "put", "ruling_id": r1,
                     "parents": [rpar1, rpar2, rpar3]},
                    {"r_touched": [rpar3]})
        r4p1 = self._chain_with(1)
        r4p2 = self._other_chain(r4p1)
        self._write("R5 ruling put (second ruling, two parents)", "ruling",
                    {"action": "put", "name": "Stress Ruling Two",
                     "parents": [r4p1, r4p2]},
                    {"r_touched": [r4p1, r4p2]})
        r4 = self._q(
            "SELECT ruling_id FROM vRulings WHERE ruling_name = 'Stress Ruling Two'")["ruling_id"]
        self._write("R6 ruling detach (one of two: no rescue)", "ruling",
                    {"action": "detach", "ruling_id": r4, "parents": [r4p1]},
                    {"r_touched": [r4p1]})
        self._write("R7 ruling detach (the last parent: fresh-pen rescue "
                    "-- the pen born at this step, the first-ever "
                    "orphanage)",
                    "ruling",
                    {"action": "detach", "ruling_id": r4, "parents": [r4p2]},
                    {"r_touched": [r4p2, "__pen__"]})
        pen = self._q(
            "SELECT intention_id FROM vIntentions "
            "WHERE intention_name = 'Orphaned Rulings'")["intention_id"]
        # the guard refusals + the reblade closure: all deflected
        with self.subTest("R8 the ruling guard refusals + the reblade "
                          "closure refuse and deflect"):
            res, is_err = server._call_routed(self._tmp, "ruling", {
                "action": "detach", "ruling_id": r4, "parents": [pen],
                "vambrace": self._key})
            self.assertTrue(is_err, res)
            self.assertEqual(res["error"]["code"], "not_empty")
            res, is_err = server._call_routed(self._tmp, "ruling", {
                "action": "delete", "name": "Stress Ruling One",
                "force1": True, "vambrace": self._key})
            self.assertTrue(is_err, res)
            self.assertEqual(res["error"]["code"], "not_empty")
            res, is_err = server._call_routed(self._tmp, "ruling", {
                "action": "delete", "name": "Stress Ruling One",
                "vambrace": self._key})
            self.assertTrue(is_err, res)
            self.assertEqual(res["error"]["code"], "not_empty")
            self.assertIn(rpar1, res["error"]["message"])
            res, is_err = server._call_routed(self._tmp, "reblade_put", {
                "src": rpar3, "dst": r4, "kind": "ruled-at",
                "vambrace": self._key})
            self.assertTrue(is_err, res)
            self.assertEqual(res["error"]["code"], "protected_kind")
            res, is_err = server._call_routed(self._tmp, "reblade_delete", {
                "src": pen, "dst": r4, "kind": "ruled-at",
                "vambrace": self._key})
            self.assertTrue(is_err, res)
            self.assertEqual(res["error"]["code"], "protected_kind")
            rows = self._qa(
                "SELECT op, state, group_id, error FROM deflected_writes "
                "ORDER BY deflected_write_ordinal DESC LIMIT 5")
            self.assertEqual(
                [r["op"] for r in rows],
                ["reblade_delete", "reblade_put", "ruling", "ruling",
                 "ruling"])
            self.assertTrue(all(r["group_id"] is None for r in rows))
            self.assertTrue(all(r["state"] == "pending" for r in rows))
            self.assertIn("protected_kind", rows[0]["error"])
            self.assertIn("protected_kind", rows[1]["error"])
            self.assertIn("not_empty", rows[2]["error"])
            self.assertIn("not_empty", rows[3]["error"])
            self.assertIn("not_empty", rows[4]["error"])
            # the ruling verb's own edge stands: the refusals touched
            # nothing
            self.assertEqual(
                [r["parent_id"] for r in self._qa(
                    "SELECT parent_id FROM vRuling_order "
                    "WHERE ruling_id = ? ORDER BY ruling_pos", (r4,))],
                [pen])
        self._write("R9 ruling delete force1 (the sole death gate; the "
                    "pen ends empty: zero snapshot rows)", "ruling",
                    {"action": "delete", "ruling_id": r4, "force1": True},
                    {"r_touched": [pen]})
        # the cascade kills: the trigger set is EXACTLY the three delete
        # verbs (each one reports killed_rulings)
        rk1 = self._chain_with(1)
        self._write("R10 ruling put (under a doomed chain)", "ruling",
                    {"action": "put", "name": "Stress Ruling Doomed",
                     "parents": [rk1]},
                    {"r_touched": [rk1]})
        self._write("R11 chain_delete (cascade-kills the child ruling)",
                    "chain_delete", {"chain_id": rk1}, {"touched": [rk1]})
        rk2 = self._chain_with(1)
        rb1 = self._orders(rk2)[0]
        self._write("R12 ruling put (under a blade)", "ruling",
                    {"action": "put", "name": "Stress Ruling Blade",
                     "parents": [rb1]},
                    {"r_touched": [rb1]})
        self._write("R13 blade_delete (cascade-kills the child ruling)",
                    "blade_delete", {"blade_id": rb1},
                    {"touched": [rk2]})
        rk3 = self._q(
            "SELECT open_item_id FROM vOpen_items ORDER BY open_item_name LIMIT 1")["open_item_id"]
        self._write("R14 ruling put (under an open item)", "ruling",
                    {"action": "put", "name": "Stress Ruling Item",
                     "parents": [rk3]},
                    {"r_touched": [rk3]})
        self._write("R15 open_item delete (cascade-kills the child ruling)",
                    "open_item", {"action": "delete", "open_item_id": rk3}, {})
        # the ruling-bearing split: clone (default) + move + stay
        sp = self._chain_with(2)
        sp2 = self._other_chain(sp)
        self._write("R16a ruling put (split: the moved ruling)", "ruling",
                    {"action": "put", "name": "Split Move R",
                     "parents": [sp, sp2]},
                    {"r_touched": [sp, sp2]})
        self._write("R16b ruling put (split: the staying ruling)", "ruling",
                    {"action": "put", "name": "Split Stay R",
                     "parents": [sp]},
                    {"r_touched": [sp]})
        self._write("R16c ruling put (split: the cloned ruling)", "ruling",
                    {"action": "put", "name": "Split Clone R",
                     "parents": [sp]},
                    {"r_touched": [sp]})
        rm = self._q(
            "SELECT ruling_id FROM vRulings WHERE ruling_name = 'Split Move R'")["ruling_id"]
        rs = self._q(
            "SELECT ruling_id FROM vRulings WHERE ruling_name = 'Split Stay R'")["ruling_id"]
        self._write("R16 chain_split (ruling dispositions: clone + move "
                    "+ stay; the driver anchors BOTH order snapshots)",
                    "chain_split",
                    {"source": sp, "blades": self._orders(sp)[:1],
                     "name": "Stress Ruling Split",
                     "move_rulings": [rm], "stay_rulings": [rs]},
                    {"touched": [sp, "__new__"],
                     "r_touched": [sp, "__new__"]})
        # the ruled-at relink on merge
        mf = self._chain_with(1)
        mi = self._other_chain(mf)
        self._write("R17a ruling put (merge: the relinked ruling)", "ruling",
                    {"action": "put", "name": "Merge Relink R",
                     "parents": [mf]},
                    {"r_touched": [mf]})
        self._write("R17 chain_merge (ruled-at relink to the survivor)",
                    "chain_merge", {"into": mi, "fold": mf},
                    {"into_id": mi, "fold_id": mf,
                     "touched": [mi, mf], "r_touched": [mi]})
        # the host-side `rulings` array (the three hosts)
        self._write("R18 chain_put (host-side rulings: fresh entries)",
                    "chain_put",
                    {"name": "Stress Ruling Host",
                     "rulings": [{"name": "Host Rule A"},
                                 {"name": "Host Rule B",
                                  "state": "corrected", "body": "hb"}]},
                    {"touched": [], "r_touched": ["__host__"]})
        hb1 = self._chain_with(0)
        self._write("R19 blade_insert (host-side rulings: one entry)",
                    "blade_insert",
                    {"chain": hb1, "text": txt(),
                     "rulings": [{"name": "Host Rule C"}]},
                    {"touched": [hb1], "r_touched": ["__host__"]})
        hoi = self._q("SELECT open_item_id FROM vOpen_items ORDER BY open_item_name LIMIT 1")["open_item_id"]
        hoin = self._q("SELECT open_item_name FROM vOpen_items WHERE open_item_id = ?",
                       (hoi,))["open_item_name"]
        self._write("R20 open_item put (host-side ruling: an existing "
                    "entry's state change claims its O1 row)", "open_item",
                    {"action": "put", "name": hoin,
                     "rulings": [{"name": "Host Rule A",
                                  "state": "retracted"}]},
                    {"r_touched": [hoi]})

        # -- batches (per-op blocks: each op anchors its own event set) ----
        bc = self._chain_with(3)
        o = self._orders(bc)
        bc3 = self._other_chain(bc)
        self._write("S30a reblade_put (fresh; the batch's op3 removes it)",
                    "reblade_put",
                    {"src": o[0], "dst": bc3, "kind": "part-of"}, {})
        self._write("S30 batch (insert + same-chain move + reblade_delete)",
                    "batch",
                    {"ops": [
                        {"op": "blade_insert",
                         "args": {"chain": bc, "text": txt()}},
                        {"op": "blade_move",
                         "args": {"blade_id": o[0], "to_chain": bc, "index": 2}},
                        {"op": "reblade_delete",
                         "args": {"src": o[0], "dst": bc3,
                                  "kind": "part-of"}},
                    ]},
                    {"ops": [
                        {"touched": [bc]},
                        {"same_chain": True, "touched": [bc]},
                        {},
                    ]})
        ssrc3 = self._chain_with(2)
        bc2 = self._other_chain(ssrc3)
        # post-R-step: a live ruling under the split source is CLONED
        # onto the fresh chain (the default disposition) -- its ruling
        # list is the snapshot's touched parent
        ssrc3_rulings = [r["ruling_id"] for r in self._qa(
            "SELECT ruling_id FROM vRuling_order WHERE parent_id = ? "
            "ORDER BY ruling_pos", (ssrc3,))]
        self._write("S31 batch (chain_split op: the driver anchors its own "
                    "snapshot set)", "batch",
                    {"ops": [
                        {"op": "chain_split",
                         "args": {"source": ssrc3,
                                  "blades": self._orders(ssrc3)[:1],
                                  "name": "Stress Batch Split"}},
                        {"op": "blade_insert",
                         "args": {"chain": bc2, "text": txt()}},
                    ]},
                    {"ops": [
                        {"touched": [ssrc3, "__new__"],
                         "r_touched": ["__new__"] if ssrc3_rulings else []},
                        {"touched": [bc2]},
                    ]})

        # -- deflection: the cache stores ARGS, not history rows -----------
        with self.subTest("a failed write deflects; the manual clear flips it"):
            bad_src = self._chain_with(1)
            bad = self._orders(bad_src)[0]
            res, is_err = server._call_routed(self._tmp, "blade_move", {
                "blade_id": bad, "to_chain": self._other_chain(bad_src),
                "index": 999999, "vambrace": self._key})
            self.assertTrue(is_err, res)
            self.assertEqual(res["error"]["code"], "invalid_index")
            row = self._q(
                "SELECT deflected_write_ordinal, op, state, group_id FROM deflected_writes "
                "ORDER BY deflected_write_ordinal DESC LIMIT 1")
            self.assertEqual(
                (row["op"], row["state"], row["group_id"]),
                ("blade_move", "pending", None),
                "the deflection cache must park the failed write's args")
            res, is_err = server._call_routed(self._tmp, "deflected_write", {
                "action": "clear", "id": row["deflected_write_ordinal"], "vambrace": self._key})
            self.assertFalse(is_err, res)
            self.assertEqual(
                self._q("SELECT state FROM deflected_writes WHERE deflected_write_ordinal = ?",
                        (row["deflected_write_ordinal"],))["state"], "cleared")

        # -- seeded random tail: the same invariants over scale -----------
        for i in range(30):
            action = rng.choice([
                "insert", "edit", "move_cross", "move_same", "delete",
                "reblade_put", "reblade_dup", "chain_put_noop", "oi_put",
                "merge_small", "ru_put", "ru_detach", "ru_delete"])
            if action == "insert":
                c = self._chain_with(0)
                self._write(f"T{i:02d} random blade_insert", "blade_insert",
                            {"chain": c, "text": txt()}, {"touched": [c]})
            elif action == "edit":
                b = self._first_blade()
                self._write(f"T{i:02d} random blade_edit", "blade_edit",
                            {"blade_id": b, "text": txt()}, {})
            elif action == "move_cross":
                s = self._chain_with(2)
                d = self._other_chain(s)
                o = self._orders(s)
                self._write(f"T{i:02d} random blade_move cross-chain",
                            "blade_move",
                            {"blade_id": o[rng.randrange(len(o))], "to_chain": d,
                             "index": rng.randint(0, len(self._orders(d)))},
                            {"touched": [s, d]})
            elif action == "move_same":
                s = self._chain_with(3)
                o = self._orders(s)
                self._write(f"T{i:02d} random blade_move same-chain",
                            "blade_move",
                            {"blade_id": o[rng.randrange(len(o))], "to_chain": s,
                             "index": rng.randrange(len(o) - 1)},
                            {"same_chain": True, "touched": [s]})
            elif action == "delete":
                b = self._first_blade()
                bchain = self._q("SELECT chain_id FROM vBlades "
                                 "WHERE blade_id = ?", (b,))["chain_id"]
                self._write(f"T{i:02d} random blade_delete", "blade_delete",
                            {"blade_id": b}, {"touched": [bchain]})
            elif action == "reblade_put":
                s = self._first_blade()
                d = self._first_chain()
                self._write(f"T{i:02d} random reblade_put", "reblade_put",
                            {"src": s, "dst": d,
                             "kind": rng.choice(
                                 ["source", "see", "part-of"])}, {})
            elif action == "reblade_dup":
                rbc = self._chain_with(1)
                s = self._orders(rbc)[0]
                d = self._other_chain(rbc)
                self._write(f"T{i:02d} random reblade_put (fresh)",
                            "reblade_put",
                            {"src": s, "dst": d, "kind": "depends-on"}, {})
                self._write(f"T{i:02d} random reblade_put duplicate",
                            "reblade_put",
                            {"src": s, "dst": d, "kind": "depends-on"}, {})
            elif action == "chain_put_noop":
                c = self._first_chain()
                self._write(f"T{i:02d} random chain_put no-op", "chain_put",
                            {"chain_id": c}, {"touched": []})
            elif action == "oi_put":
                # read through vOpen_items (the `v<Table>` view convention):
                # the state slot stays VALUE-shaped (denormalized register text)
                name = self._q(
                    "SELECT open_item_name, open_item_state FROM vOpen_items ORDER BY open_item_name LIMIT 1"
                )
                args = {"action": "put", "name": name["open_item_name"]}
                if rng.random() < 0.5:
                    args["state"] = name["open_item_state"]  # no-op
                else:
                    args["state"] = rng.choice(
                        ["open", "shelved", "resolved"])
                    args["next"] = rng.choice(WORDS)
                self._write(f"T{i:02d} random open_item put", "open_item",
                            args, {})
            elif action == "ru_put":
                # a fresh ruling with 1-2 live chain parents (a name
                # collision would be an update; the per-i nonce keeps it
                # a mint)
                p1 = self._first_chain()
                parents = [p1]
                if rng.random() < 0.5:
                    p2 = self._first_chain(exclude=(p1,))
                    parents.append(p2)
                self._write(f"T{i:02d} random ruling put", "ruling",
                            {"action": "put",
                             "name": f"Tail Ruling {i:02d}",
                             "state": rng.choice(
                                 ["active", "retracted", "corrected",
                                  "final"]),
                             "parents": parents},
                            {"r_touched": parents})
            elif action == "ru_detach":
                # Probe design (the ru_delete sibling, user 2026-12-08 --
                # sweep seed 862065475 tripped the old trajectory-
                # dependent assert): the pool decides the branch, no
                # precondition. MULTI available -> detach one parent
                # (the post-verb list is never empty: no rescue, no
                # refusal). SOLE-only -> the detach pops the last parent
                # -> ORPHAN RESCUE: the ruling lands in 'Orphaned
                # Rulings' (the pen mints on the first-ever orphanage;
                # the rescue row + the detach row ride the write). The
                # pen itself is vetoed as a sole parent (popping it is
                # REFUSED not_empty -- the R13 species). No live ruling
                # at all -> the step is inert (nothing to detach). The
                # rng's action choices/order are untouched.
                rr = self._pick_ruling(lambda c: c >= 2)
                if rr is None:
                    pen_row = self._q(
                        "SELECT intention_id FROM vIntentions "
                        "WHERE intention_name = 'Orphaned Rulings'")
                    rr = self._pick_ruling(
                        lambda c: c == 1,
                        skip=(lambda cand: pen_row is not None
                              and pen_row["intention_id"] in cand["parents"]))
                if rr is not None:
                    rescue = rr["count"] == 1
                    self._write(
                        f"T{i:02d} random ruling detach "
                        f"({'rescue: sole parent' if rescue else 'no rescue'})",
                        "ruling",
                        {"action": "detach", "ruling_id": rr["ruling_id"],
                         "parents": [rr["parent_id"]]},
                        {"r_touched": [rr["parent_id"]]
                         + (["__pen__"] if rescue else [])})
                    # the popped parent no longer holds the ruling
                    self.assertEqual(
                        self.main.execute(
                            "SELECT COUNT(*) FROM vRuling_order "
                            "WHERE ruling_id = ? AND parent_id = ?",
                            (rr["ruling_id"], rr["parent_id"])
                        ).fetchone()[0], 0)
                    if rescue:
                        # the ruling stands under the pen
                        self.assertEqual(
                            self.main.execute(
                                "SELECT COUNT(*) FROM vRuling_order "
                                "WHERE ruling_id = ? AND parent_id = "
                                "(SELECT intention_id FROM vIntentions WHERE "
                                "intention_name = 'Orphaned Rulings')",
                                (rr["ruling_id"],)).fetchone()[0], 1)
            elif action == "ru_delete":
                # The gate honors whatever the pool offers: probe the
                # pool, fire force1, verify the outcome matched the
                # probe -- no state is constructed; the branch is a pure
                # function of what the random ops left behind. SOLE
                # parent available -> the SUCCESS branch: the delete
                # rides _write (full bijection check), then the ruling
                # and its order rows are gone. NONE available -> the
                # REFUSAL branch: a multi-parent ruling (first in feed
                # order) refuses not_empty and NOTHING moves (direct
                # call: a refusal mints no history row; it lands a
                # pending deflected_writes row -- the R8 precedent).
                # NEITHER available (no live ruling of any parentage --
                # the probe design, ru_detach's sibling, user
                # 2026-12-08): the step is INERT -- there is nothing to
                # refuse against, and the old trajectory-dependent
                # assert ("the battery leaves a ruling") would trip
                # under seed variation. The rng's action choices/order
                # are untouched.
                rr = self._pick_ruling(lambda c: c == 1)
                if rr is not None:
                    self._write(
                        f"T{i:02d} random ruling delete force1 (sole "
                        f"parent: the gate kills)",
                        "ruling",
                        {"action": "delete", "ruling_id": rr["ruling_id"],
                         "force1": True},
                        {"r_touched": [rr["parent_id"]]})
                    self.assertFalse(
                        self._alive("rulings", rr["ruling_id"]))
                    self.assertEqual(
                        self.main.execute(
                            "SELECT COUNT(*) FROM vRuling_order "
                            "WHERE ruling_id = ?",
                            (rr["ruling_id"],)).fetchone()[0], 0)
                else:
                    rr = self._pick_ruling(lambda c: c >= 2)
                    if rr is not None:
                        parents = [r["parent_id"]
                                   for r in self.main.execute(
                                       "SELECT parent_id FROM "
                                       "vRuling_order "
                                       "WHERE ruling_id = ? ORDER BY ruling_pos",
                                       (rr["ruling_id"],))]
                        res, is_err = server._call_routed(
                            self._tmp, "ruling", {
                                "action": "delete", "ruling_id": rr["ruling_id"],
                                "force1": True, "vambrace": self._key})
                        self.assertTrue(is_err, res)
                        self.assertEqual(
                            res["error"]["code"], "not_empty", res)
                        # nothing moved: the ruling stands with its full
                        # parent list exactly as probed
                        self.assertTrue(
                            self._alive("rulings", rr["ruling_id"]))
                        self.assertEqual(
                            [r["parent_id"] for r in self.main.execute(
                                "SELECT parent_id FROM vRuling_order "
                                "WHERE ruling_id = ? ORDER BY ruling_pos",
                                (rr["ruling_id"],))],
                            parents)
                    # else: inert -- no live ruling to refuse against

            elif action == "merge_small":
                f = self._chain_with(1)
                v = self._other_chain(f)
                # post-R-step: the fold's live rulings relink onto the
                # survivor -- its ruling list is the touched parent
                fold_rulings = [r["ruling_id"] for r in self._qa(
                    "SELECT ruling_id FROM vRuling_order "
                    "WHERE parent_id = ? ORDER BY ruling_pos", (f,))]
                self._write(f"T{i:02d} random chain_merge", "chain_merge",
                            {"into": v, "fold": f},
                            {"into_id": v, "fold_id": f,
                             "touched": [v, f],
                             "r_touched": [v] if fold_rulings else []})
            else:
                # no silent default (user ruling 2026-12-06): an
                # uncovered action must fail LOUDLY -- a future entry
                # added to the rng list without its elif branch would
                # otherwise silently run merge_small (the mis-route the
                # production flush dispatch's raise guards against)
                raise AssertionError(
                    f"uncovered tail action {action!r} - the rng list "
                    "and the elif chain must stay in lockstep")


if __name__ == "__main__":
    unittest.main()
