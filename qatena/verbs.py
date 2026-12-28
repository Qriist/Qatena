"""The 21-verb surface of SPEC 3, behind one dispatch.

    execute(conn, verb, args) -> dict   (pure JSON-serializable result)

Raises VerbError(code, message) with code in:
    not_found | duplicate_name | not_empty | unresolvable_endpoint | invalid_index |
    validation_failed | unsupported_action | protected_kind | not_implemented | db_error

Structural rules implemented here (SPEC 1):
  * one transaction per write verb: BEGIN IMMEDIATE ... COMMIT, ROLLBACK on
    any failure (SPEC 1.4)
  * system-minted ids on every write: one write_id (UUIDv7) per request +
    one history_ordinal / write_rank_ordinal per event (the sidecar history rows + the
    main 1:1 history_refs mirror when the sidecar is attached), same
    spanning transaction (SPEC 1.5)
  * auto-linking on blade text writes, incl. reconciliation on blade_edit
    (SPEC 1.6)
  * reblade endpoints validated server-side (SPEC 1.7)
  * gapless blade_order re-established inside the write transaction on every
    insert / delete / move / split / merge (SPEC 1.8)
  * intention membership writes and the owning chain's updated always together
    (SPEC 1.8)
"""

import json
import os
import re
import secrets
import sqlite3

from .autolink import load_aliases, analyze, mint_name_refs, sync_name_refs
from .db import now_ns, ns_to_iso, iso_to_ns
from .uuid7 import new_uuid7


# --------------------------------------------------------------------- errors

class VerbError(Exception):
    """A verb failed. ``code`` is one of the SPEC 3 error codes."""

    def __init__(self, code, message):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message

    def __str__(self):
        return f"{self.code}: {self.message}"


# ------------------------------------------------------- endpoint resolution

# Endpoint space (SPEC 1.7): the timeline (history_refs, sidecar history)
# and state registers are NOT endpoints.
_ENDPOINTS = (
    ("chain", "chains", "chain_name"),
    ("intention", "intentions", "intention_name"),
    ("blade", "blades", None),   # no name column; reported as its chain's name
    ("open_item", "open_items", "open_item_name"),
    ("ruling", "rulings", "ruling_name"),
)


def _resolve_endpoint(conn, uuid):
    """Resolve a polymorphic endpoint uuid -> {"space","name"} or None."""
    for space, table, name_col in _ENDPOINTS:
        if space == "blade":
            row = conn.execute(
                "SELECT h.chain_name AS name FROM blades b "
                "JOIN chains h ON h.chain_uuid_ordinal = b.chain_uuid_ordinal "
                "WHERE b.blade_uuid_ordinal = "
                "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                (uuid,),
            ).fetchone()
        else:
            idcol = {"chains": "chain_id",
                     "intentions": "intention_id",
                     "open_items": "open_item_id",
                     "rulings": "ruling_id"}.get(table, "id")
            if table == "open_items":
                # walk 2 pass A: ordinal address, uuid-gated (side-effect-free)
                row = conn.execute(
                    f"SELECT o.{name_col} AS name FROM open_items o "
                    "WHERE o.open_item_uuid_ordinal = "
                    "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (uuid,)
                ).fetchone()
            elif table == "intentions":
                # walk 2 pass B: the same shape
                row = conn.execute(
                    f"SELECT i.{name_col} AS name FROM intentions i "
                    "WHERE i.intention_uuid_ordinal = "
                    "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (uuid,)
                ).fetchone()
            elif table == "chains":
                # walk 2 pass C: the same shape
                row = conn.execute(
                    f"SELECT c.{name_col} AS name FROM chains c "
                    "WHERE c.chain_uuid_ordinal = "
                    "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (uuid,)
                ).fetchone()
            elif table == "rulings":
                # walk 2 pass E: the same shape
                row = conn.execute(
                    f"SELECT r.{name_col} AS name FROM rulings r "
                    "WHERE r.ruling_uuid_ordinal = "
                    "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (uuid,)
                ).fetchone()
            else:
                row = conn.execute(
                    f"SELECT {name_col} AS name FROM {table} WHERE {idcol} = ?", (uuid,)
                ).fetchone()
        if row is not None:
            return {"space": space, "name": row["name"]}
    return None


# ------------------------------------------------------------ small helpers

# The id property pattern of the tool schemas: a 36-char lowercase UUIDv7
# (conform ruling 2026-12-28 -- core key identity validates the version
# nibble, not just the shape: Qatena mints UUIDv7 exclusively, so a
# wrong-version uuid is validation_failed, never not_found).
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
)


def _need_str(value, what):
    if not isinstance(value, str) or not value:
        raise VerbError("validation_failed", f"{what} must be a non-empty string")


def _check_index(value, what="index"):
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise VerbError("validation_failed", f"{what} must be a non-negative integer")
    return value


def _check_int(value, what, minimum):
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise VerbError("validation_failed", f"{what} must be an integer >= {minimum}")
    return value


def _iso_ns(value, what):
    try:
        return iso_to_ns(value)
    except ValueError:
        raise VerbError("validation_failed", f"{what} must be ISO-8601 UTC millis (e.g. 2026-11-27T06:31:00.123Z)") from None


def _like_escaped(text):
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _norm_epithet(value):
    """The epithet's absent normalization (user ruling 2026-12-28):
    None stays None; an empty / whitespace-only string IS the absent
    sentinel (None -- the NULL ordinal); any other value passes through
    VERBATIM (the strip is the absent test only -- face value otherwise).
    Non-strings raise."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise VerbError("validation_failed", "epithet must be a string")
    return value if value.strip() else None


def _mangle_epithet(epithet, blade_id):
    """The dedupe retry form (user ruling 2026-12-28): `epithet::blade_id`
    -- the uuid tail makes the mangled label unique by construction."""
    return f"{epithet}::{blade_id}"


def _blade_text_payload(text, epithet):
    """The blade return shape (user ruling 2026-12-28): no epithet ->
    the basic body string (the common case); epithet present -> the
    two-key object {blade_epithet, blade_body}."""
    if epithet is None:
        return text
    return {"blade_epithet": epithet, "blade_body": text}


def _bare(row):
    """All columns of a row; created/updated rendered as ISO-8601 (SPEC 1.2)."""
    rec = {}
    for k in row.keys():
        v = row[k]
        if k in ("created", "updated") and isinstance(v, int):
            v = ns_to_iso(v)
        rec[k] = v
    return rec


def canon_args(args):
    """Canonical JSON for a write's args (the deflected_writes string rule).

    Object keys sorted (callers, especially LLMs, do not re-emit keys in a
    stable order), compact separators. Lists keep their order — membership
    order (e.g. chain_put.intentions) is semantically significant; no list
    normalization, ever. Used at deflection and at auto-clear matching only,
    never at any read.
    """
    return json.dumps(args, sort_keys=True, separators=(",", ":"))


def _pd(src, dst, kind, note, created):
    return {"src": src, "dst": dst, "kind": kind, "note": note, "created": ns_to_iso(created)}


def _reblade_dict(row):
    return _pd(row["src_uuid"], row["dst_uuid"], row["kind"], row["note"], row["created"])


def _ordered_blades(conn, chain_id):
    return conn.execute(
        "SELECT w.uuid AS blade_id, b.blade_body AS text, o.blade_pos AS pos, "
        "e.epithet AS epithet "
        "FROM blades b "
        "JOIN blade_order o ON o.chain_uuid_ordinal = b.chain_uuid_ordinal AND o.blade_uuid_ordinal = b.blade_uuid_ordinal "
        "JOIN uuids w ON w.uuid_ordinal = b.blade_uuid_ordinal "
        "LEFT JOIN epithets e ON e.epithet_ordinal = b.blade_epithet_ordinal "
        "WHERE b.chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
        "ORDER BY o.blade_pos",
        (chain_id,),
    ).fetchall()


def _rebuild_order(conn, chain_id, blade_ids):
    """Re-establish gapless 0..n-1 order for a chain (SPEC 1.8)."""
    # walk 2 pass C: the chain side is an ordinal (the chain exists --
    # resolved caller-side; the resolver is a cached lookup here)
    cid_ord = _main_uuid_ordinal(conn, chain_id)
    conn.execute("DELETE FROM blade_order WHERE chain_uuid_ordinal = ?", (cid_ord,))
    for pos, bid in enumerate(blade_ids):
        # walk 2 pass D: the blade side is an ordinal (lockstep-cached)
        conn.execute(
            "INSERT INTO blade_order (chain_uuid_ordinal, blade_uuid_ordinal, blade_pos) VALUES (?, ?, ?)",
            (cid_ord, _main_uuid_ordinal(conn, bid), pos),
        )


def _intention_names(conn, chain_id):
    return [
        r["name"]
        for r in conn.execute(
            "SELECT s.intention_name AS name FROM chain_intention_map m "
            "JOIN intentions s ON s.intention_uuid_ordinal = m.intention_uuid_ordinal "
            "WHERE m.chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) ORDER BY s.intention_name COLLATE NOCASE",
            (chain_id,),
        )
    ]


def _chain_composite(conn, chain_id):
    h = conn.execute("SELECT c.*, u.uuid AS chain_id FROM chains c JOIN uuids u ON u.uuid_ordinal = c.chain_uuid_ordinal WHERE c.chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (chain_id,)).fetchone()
    return {
        "chain_id": h["chain_id"],
        "name": h["chain_name"],
        "created": ns_to_iso(h["created"]),
        "updated": ns_to_iso(h["updated"]),
        "intentions": _intention_names(conn, chain_id),
        "blades": [
            {"blade_id": b["blade_id"], "pos": b["pos"],
                  "text": _blade_text_payload(b["text"], b["epithet"])}
            for b in _ordered_blades(conn, chain_id)
        ],
    }


def _resolve_chain_ref(conn, ref):
    """Resolve a single string that is a chain id or name (spec 3.3-3.7)."""
    if not isinstance(ref, str) or not ref:
        raise VerbError("validation_failed", "chain reference must be a non-empty string")
    row = conn.execute("SELECT c.*, u.uuid AS chain_id FROM chains c JOIN uuids u ON u.uuid_ordinal = c.chain_uuid_ordinal WHERE c.chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (ref,)).fetchone()
    if row is None:
        row = conn.execute("SELECT c.*, u.uuid AS chain_id FROM chains c JOIN uuids u ON u.uuid_ordinal = c.chain_uuid_ordinal WHERE c.chain_name = ?", (ref,)).fetchone()
    if row is None:
        raise VerbError("not_found", f"chain {ref!r} not found")
    return row


def _find_chain(conn, args, id_key, name_key):
    """Addressing rule: id takes precedence; both -> name must match current."""
    i = args.get(id_key)
    n = args.get(name_key)
    if i is not None and not isinstance(i, str):
        raise VerbError("validation_failed", f"{id_key} must be a uuid string")
    if i:
        row = conn.execute("SELECT c.*, u.uuid AS chain_id FROM chains c JOIN uuids u ON u.uuid_ordinal = c.chain_uuid_ordinal WHERE c.chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (i,)).fetchone()
        if row is None:
            raise VerbError("not_found", f"chain {i} not found")
        if n is not None:
            _need_str(n, name_key)
            if row["chain_name"].casefold() != n.casefold():
                raise VerbError(
                    "validation_failed",
                    f"name {n!r} does not match chain {i} (current name {row['chain_name']!r})",
                )
        return row
    if n is not None:
        _need_str(n, name_key)
        return conn.execute("SELECT c.*, u.uuid AS chain_id FROM chains c JOIN uuids u ON u.uuid_ordinal = c.chain_uuid_ordinal WHERE c.chain_name = ?", (n,)).fetchone()
    return None


# -------------------------------------------------- write-transaction plumbing


class _Tx:
    """Scratch state of one write request (one MCP-level call): the
    events the handlers collected (SPEC 3.17, three-id model) + the
    deleted entities (INTERNAL: the autoexport cascade reads it; it is
    not persisted -- history_refs is a 1:1 event mirror carrying only the
    subject uuid, never a role).

    ``revisions`` holds (op, uuid) tuples in emission order -- the
    Phase-3 condensation made events IDENTITY-ONLY (the field /
    old_val / new_val value slots are gone); ``op`` is the per-event
    recorded token (the `class / action / qualifier` vocabulary --
    phase 2: every token is three-component, the base form carrying an
    explicit '' qualifier) -- for a batch, the specific op's token (set
    by _h_batch around each dispatch), else the write's token.

    ``blocks`` partitions the request's revisions into per-verb-instance
    runs (one block per batch op; one block for a standalone write). A
    block carries the recording buffers of its verb instance
    (``split_travel``: the split's travel rows; ``blade_inserts``: the
    mid-chain inserts' positions; ``blade_moves``: the moves' landings
    -- (dst_chain_id, landed_index) pairs; ``ruling_admin``: the
    (anchor_idx, parent_id, extra_id) parentage-event rows -- landed by
    _mint_events) and the offset of
    its ANCHOR revision -- the block's first minted history row by
    default; a verb may re-point the anchor (set_anchor) to a later row
    of its own (chain_split anchors the travel rows on its driver row)."""

    def __init__(self, now, op):
        self.now = now
        self.op = op
        self.revisions = []
        self.deleted = set()
        self.blocks = []
        self._current = None
        # Phase 2 family payloads (ruled 2026-12-05): the claiming
        # revision's INDEX -> its family row's column VALUES (visit 2:
        # open_item / put -> historical_open_items, the wide snapshot:
        # the complete post-put image of the row's ten content columns;
        # visit 3: intention / put -> historical_intentions, the
        # wide snapshot of intention_name + no_autolink), landed by _mint_events
        # in the same spanning tx, anchored on the revision's minted
        # history_ordinal (the request's write_uuid is derivable off the
        # anchor history row -- the family-table write_uuid_ordinal column
        # dropped, user ruling 2026-12-27). A revision with no payload
        # mints no family row.
        self.families = {}

    def start_block(self):
        """Open a new verb-instance block at the current revision count."""
        self._current = {"start": len(self.revisions),
                         "anchor": len(self.revisions),
                         "split_travel": [],
                         "blade_inserts": [],
                         "blade_moves": [],
                         "ruling_admin": []}
        self.blocks.append(self._current)

    def set_anchor(self):
        """Point the current block's snapshot anchor at the NEXT revision
        appended (the verb's driver row). Default anchor = the block's
        first revision."""
        self._current["anchor"] = len(self.revisions)

    def record_blade_move(self, dst_chain_id, landed_index):
        """Move-landing recording (user ruling 2026-12-26): buffer ONE
        historical_blade_moves row per blade_move -- the destination
        chain + the RESOLVED landing index (omitted index = tail; the
        verb resolves it pre-branch). The blade rides the anchor's
        subject; the source chain re-derives from the live data at
        replay. Landed by _mint_events under the block anchor. REPLACES
        the twin firing for the move (historical_blade_order is
        RETIRED -- zero writers)."""
        self._current["blade_moves"].append((dst_chain_id, landed_index))

    def record_split_travel(self, new_chain_id, moved_ids):
        """M4 split-travel recording (user ruling 2026-12-25): buffer ONE row
        per MOVED blade of a chain_split -- the travel list (the blades[]
        argument order) is the split's ONLY non-derivable datum; the source's
        post-state re-derives on replay by re-firing the verb. REPLACES the
        as-is twin firing for the split (the blade-order twin is retired
        entirely -- user ruling 2026-12-26; see _h_chain_split). Landed by _mint_events
        under the block's ANCHOR (the driver row); travel_rank is assigned
        1-based in the buffered (argument) order at landing time."""
        self._current["split_travel"].append((new_chain_id, list(moved_ids)))

    def record_blade_insert(self, index):
        """Mid-chain-insert argument recording (user ruling 2026-12-26):
        buffer the insert position argument of a blade_insert/reordered --
        the argument is the verb's ONLY non-derivable datum (the shift
        cascade re-derives on replay by re-firing). Landed by _mint_events
        as ONE historical_blade_inserts row under the block anchor. The
        chain/blade endpoints are NOT buffered: they JOIN off the
        historical_blades family row at the same history_ordinal. REPLACES
        the twin firing for the mid-chain insert (the twin is retired for
        it -- the table itself is dropped, user ruling 2026-12-26).
        """
        self._current["blade_inserts"].append(index)

    def admin_ruling(self, parent_id, extra_id, anchor_idx=None):
        """ONE historical_ruling_admin row (the parentage-event log).
        The row's MEANING follows the anchor's op token: move =
        parent (the DEPARTING parent) + extra (the moved-to parent);
        detach = parent (the POPPED parent) + extra None; put (user
        ruling 2026-12-26 -- the placements' successor) = parent (the
        GAINED parent) + extra None, one row per gained parent. The
        `reordered` flag is RETIRED (op-qualifier phase 4, ruled
        2026-12-24). anchor_idx: the block's anchor when None (standalone
        move = the move row; detach = the first detach row); an explicit
        revision INDEX when the event's OWN row must anchor it (the
        put's primary/O1 row / the ride-along's entry row / the rescue's
        preemptive put / the split's clone + move rows -- user ruling
        2026-12-26: the uniform-shape fix moved the split's dispositions
        OFF the driver anchor). Admin rows are NOT 1:1 with history
        rows, so they buffer here instead of riding tx.families."""
        self._current["ruling_admin"].append((anchor_idx, parent_id, extra_id))


def next_history_id(conn):
    """The next dense global history_ordinal (SPEC 3.17, three-id model),
    minted in-tx: MAX+1 over the UNION of the sidecar's history and the
    main's history_refs. Steady state: the mirror is 1:1 (one spanning
    tx per event), so the two MAXes agree. A sidecar lost and recreated
    by the open-time self-heal (a declared legacy no-op) leaves the
    main's ids standing -- the union keeps the sequence total and the
    next mint unique in BOTH files (it is a correct sequence computation,
    not recovery machinery; the set divergence is the loss itself).
    Callers gate on _hist_attached: a bare conn mints no timeline rows."""
    return conn.execute(
        "SELECT COALESCE(MAX(hid), 0) + 1 FROM ("
        "SELECT MAX(history_ordinal) AS hid FROM hist.history "
        "UNION SELECT MAX(history_ordinal) FROM history_refs)"
    ).fetchone()[0]


def _mint_events(conn, write_id, tx, rank_offset=0):
    """Mint the request's events (SPEC 3.17, three-id model). Inside the
    request's spanning tx: per event, a dense global history_ordinal (minted
    in-tx as next_history_id, then +1 per subsequent event), the event's
    1-based write_rank_ordinal (rank_offset shifts the ranks for a flush
    that CONTINUES a directly-minted birth frame -- the equip/acquire
    backbone seeding: ranks 1..rank_offset are already taken), and the one
    write_id -- a row in the sidecar
    history and its 1:1 mirror in the main history_refs (same history_ordinal,
    subject uuid only), in the same tx so the two files never fall out of
    sync. A zero-event request mints nothing (the write_id is
    minted-but-unrecorded, never clawed back). A bare unit-level conn has
    no sidecar attached and stores no timeline rows at all (the mirror
    must stay 1:1)."""
    if not tx.revisions or not _hist_attached(conn):
        return
    # walk 2 op 3: the request's uuid resolves to its registry ordinals
    # (the lockstep registration at mint time already seated them -- the
    # resolver calls are cached lookups); the rows store the ordinals,
    # the uuid string lives in the registries.
    main_ord = _main_uuid_ordinal(conn, write_id)
    hist_ord = _history_uuid_ordinal(conn, write_id)
    # walk 2 pass G: each row's SUBJECT uuid resolves through the same
    # resolvers at the INSERT boundary (entity mints already registered
    # lockstep in passes A-F, so these are cached lookups in practice;
    # register-on-demand stands as the net). The handler tuples keep the
    # subject as a uuid STRING; only the rows store the ordinal.
    # walk 2 pass H: the op token likewise -- the revision tuples
    # keep the token STRING; the row stores its historical_ops
    # ordinal (seeded register -- _op_id fails closed on a miss).
    first = next_history_id(conn)
    for i, (op, uuid) in enumerate(tx.revisions, 1 + rank_offset):
        # hid follows the DENSE sequence (first + event index); the rank
        # carries the offset (they decouple when the flush CONTINUES a
        # directly-minted birth frame)
        hid = first + i - 1 - rank_offset
        conn.execute(
            "INSERT INTO hist.history (history_ordinal, write_uuid_ordinal, write_rank_ordinal, "
            "op_id, subject_uuid_ordinal, timestamp) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (hid, hist_ord, i, _op_id(conn, op), _history_uuid_ordinal(conn, uuid),
             tx.now))
        conn.execute(
            "INSERT INTO history_refs (history_ordinal, write_uuid_ordinal, write_rank_ordinal, "
            "subject_uuid_ordinal) VALUES (?, ?, ?, ?)",
            (hid, main_ord, i, _main_uuid_ordinal(conn, uuid)))
        # family row (the spun-out op's wide snapshot), anchored on this
        # revision's minted history_ordinal (write_id renders off the anchor
        # history row -- the double-anchor write_uuid_ordinal column dropped,
        # user ruling 2026-12-27), landed in the same spanning tx. 1:1 with the
        # claiming row via the history_ordinal PK. No history_refs mirror --
        # the anchor is a pointer, not a claim; the table sits outside
        # the full-bijection subject set. The op picks the table:
        # visit 2 `open_item / put` -> historical_open_items (the ten
        # content columns); visit 3 `intention / put` AND
        # `intention / rename` -> historical_intentions (name +
        # no_autolink -- the row's entire content surface; walk 1
        # pass 3: the name slot is intention_name_ordinal, riding
        # historical_freeform; ride-along
        # mints land here too; the rename's post-image -- the new name
        # + the traveling flag -- rides the SAME table); `intention /
        # detach` AND `intention / attach` ->
        # historical_chain_intention_map (the non-subject chain
        # endpoint); `intention / move` -> historical_intention_moves
        # (the mover + the destination endpoints); the chain family
        # (visit 4) `chain / put` -> historical_chains (the
        # post-put name -- the fresh birth, the rename post-image, the
        # pen birth); `chain / split` -> the SAME table (the new
        # chain's name on the driver's history_ordinal -- the driver row IS
        # the birth; user ruling 2026-12-07: a standard header, no
        # specialized table); `chain / delete` mints ZERO family rows
        # (the visit-2 precedent #5 -- structurally: no payload is set);
        # the blade family (visit 5) -- `blade / edit` (base; no order
        # axis) and the QUALIFIED `blade / insert` pair (x `simple /
        # reordered` -- phase 4, ruled 2026-12-24: the qualifier IS the
        # recording footprint). blade DELETE is NOT here (user ruling
        # 2026-12-26): delete mints NO family row -- its base token
        # claims the history row alone. blade MOVE is NOT here either
        # (user ruling 2026-12-26): move LEFT the family -- its landing
        # rides historical_blade_moves ->
        # historical_blades (the live-row mirror: chain_uuid_ordinal +
        # blade_uuid_ordinal + blade_body_ordinal -- walk 1 pass 2: the body
        # rides historical_freeform; every
        # claiming row gets exactly one family row, PK 1:1); the ruling family
        # (the 2026-12-20 recording redesign, scratch/RULING_RECORDING_SPEC.md)
        # -- `ruling / put` -> historical_rulings ONLY (the wide content
        # snapshot, minted on the content rows: a fresh put / a body
        # change / a ride-along mint; a parents-ONLY put sets NO family
        # payload -- its face rides the admin gained-parent rows instead
        # (user ruling 2026-12-26);
        # `ruling / move` / `ruling / detach` / `ruling / delete` (each
        # qualified `simple / reordered` since phase 4) mint ZERO family
        # rows (the transfers record into
        # historical_ruling_admin + the twin reorder sets, landed in
        # the block loop below); the family is RETIRED from
        # historical_reblades (the F5-UNIFIED borrowing is superseded --
        # the table stays reserved for the reblade family's own
        # non-ruled-at work);
        # `ruling / delete` mints ZERO family rows (the visit-2
        # precedent #5). The pen birth rides the intention family
        # (op `intention / put`).
        # the family lookup follows the REVISION position (the families
        # dict is keyed by it); the rank carries the offset -- the two
        # decouple when the flush CONTINUES a directly-minted birth
        # frame (rank_offset != 0)
        family = tx.families.get(i - 1 - rank_offset)
        if family is not None:
            if op in (_op_token("intention", "put", ""),
                      _op_token("intention", "rename", "")):
                conn.execute(
                    "INSERT INTO hist.historical_intentions "
                    "(history_ordinal, intention_name_ordinal, no_autolink) "
                    "VALUES (?, ?, ?)",
                    (hid, *family))
            elif op in (_op_token("intention", "detach", ""),
                        _op_token("intention", "attach", "")):
                conn.execute(
                    "INSERT INTO hist.historical_chain_intention_map "
                    "(history_ordinal, chain_uuid_ordinal) "
                    "VALUES (?, ?)",
                    # walk 2 pass C: the chain endpoint is a sidecar-space
                    # ordinal (the move-note precedent -- historical_uuids)
                    (hid, _history_uuid_ordinal(conn, family[0])))
            elif op == _op_token("intention", "move", ""):
                conn.execute(
                    "INSERT INTO hist.historical_intention_moves "
                    "(history_ordinal, chain_uuid_ordinal, to_intention_uuid_ordinal) "
                    "VALUES (?, ?, ?)",
                    # walk 2 pass C: both non-subject endpoints are
                    # sidecar-space ordinals (the historical_uuids registry)
                    (hid, _history_uuid_ordinal(conn, family[0]),
                     _history_uuid_ordinal(conn, family[1])))
            elif op == _op_token("open_item", "put", ""):
                conn.execute(
                    "INSERT INTO hist.historical_open_items "
                    "(history_ordinal, open_item_name_ordinal, open_item_state_ordinal, open_item_body_ordinal, "
                    "freeform_current_ordinal, freeform_pending_ordinal, freeform_total_ordinal, "
                    "freeform_next_ordinal, freeform_last_ordinal, freeform_due_ordinal, "
                    "freeform_priority_ordinal) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (hid, *family))
            elif op in (_op_token("chain_put", None, ""), _op_token("chain_split", None, "")):
                conn.execute(
                    "INSERT INTO hist.historical_chains "
                    "(history_ordinal, chain_name_ordinal) VALUES (?, ?)",
                    (hid, *family))
            elif op == _op_token("chain_merge", None, ""):
                # the field sweep's gap-fix (2026-12-18): the driver's
                # family row carries the survivor's uuid -- the merge's
                # `into` parameter, whose pre-stamp value-slot carrier
                # died with the 2026-12-07 COMPLETE flip. The row set
                # is unchanged (the driver remains the ONLY history
                # row); replay re-fires the verb with `into` recovered.
                conn.execute(
                    "INSERT INTO hist.historical_chain_merges "
                    "(history_ordinal, into_uuid_ordinal) "
                    "VALUES (?, ?)",
                    # walk 2 pass C: the survivor's uuid is a sidecar-space
                    # ordinal (the historical_uuids registry)
                    (hid, _history_uuid_ordinal(conn, family[0])))
            elif op in (_op_token("blade_edit", None, ""),
                        _op_token("blade_insert", None, "simple"),
                        _op_token("blade_insert", None, "reordered")):
                # phase 4 (ruled 2026-12-24): the blade family routes on
                # the QUALIFIED tokens -- edit stays base (no order
                # axis); insert splits by the shift gate's
                # aggregate (the qualifier IS the recording footprint).
                # blade DELETE is NOT here (user ruling 2026-12-26):
                # delete mints NO family row -- its base token claims
                # the history row alone. blade MOVE is NOT here either
                # (user ruling 2026-12-26): move LEFT the family --
                # its landing rides historical_blade_moves.
                conn.execute(
                    "INSERT INTO hist.historical_blades "
                    "(history_ordinal, chain_uuid_ordinal, blade_uuid_ordinal, "
                    "blade_body_ordinal, blade_epithet_ordinal) "
                    "VALUES (?, ?, ?, ?, ?)",
                    # walk 2 pass D: BOTH endpoints are sidecar-space
                    # ordinals (the historical_uuids registry); the
                    # family tuple keeps uuid strings (pass C precedent).
                    # The epithet ordinal (user ruling 2026-12-28) rides
                    # the SAME family row -- the footprint is unchanged,
                    # no new op token; NULL = absent.
                    (hid, _history_uuid_ordinal(conn, family[0]),
                     _history_uuid_ordinal(conn, family[1]),
                     family[2], family[3]))
            elif op in (_op_token("reblade_put", None, ""),
                        _op_token("reblade_delete", None, "")):
                conn.execute(
                    "INSERT INTO hist.historical_reblades "
                    "(history_ordinal, reblade_kind_ordinal, dst_uuid_ordinal, note_ordinal) "
                    "VALUES (?, ?, ?, ?)",
                    # walk 2 pass F: dst is a sidecar-space ordinal (the
                    # historical_uuids registry); the family tuple keeps the
                    # uuid string (pass C precedent)
                    (hid, family[0],
                     _history_uuid_ordinal(conn, family[1]), family[2]))
            elif op in (_ruling_put_token("full"),
                        _ruling_put_token("body"),
                        _ruling_put_token("parent")):
                # (the qualified variants route as ONE family -- the
                # payload only ever arrives on the content variants)
                # the recording redesign (2026-12-20): a put is
                # CONTENT-ONLY -- historical_rulings (the wide snapshot)
                # + the admin gained-parent rows (landed in the block
                # loop below; user ruling 2026-12-26). ZERO
                # historical_reblades rows; no raw-field
                # content-vs-edge split (the family retired from the
                # unified table). The family payload is set ONLY on the
                # content rows (a fresh put / a body change) -- a
                # parents-only put's history row claims no family row
                # (its face rides the twin).
                conn.execute(
                    "INSERT INTO hist.historical_rulings "
                    "(history_ordinal, ruling_name_ordinal, ruling_state_ordinal, ruling_body_ordinal) "
                    "VALUES (?, ?, ?, ?)",
                    (hid, *family))
            else:
                # NO silent default (user ruling 2026-12-06): a family
                # payload recorded for an op the dispatch does not route
                # is a code bug -- raising beats flinging the payload at
                # the wrong table (the rename token falling through to
                # the open_items branch is the precedent: a 12-vs-2
                # bindings error, caught by the stress battery only
                # because it happened to mint a rename row)
                raise RuntimeError(
                    f"family payload recorded for unrouted op {op!r} - "
                    "the flush dispatch needs a branch for it")
    # The blade-order twin (historical_blade_order) is RETIRED (user
    # ruling 2026-12-26): the table is DROPPED -- its last writer
    # (blade_move) left for historical_blade_moves in the same ruling.
    # The recording arc that emptied it: chain_split's travel rode
    # historical_split_travel (M4, 2026-12-25); mid-chain inserts'
    # positions rode historical_blade_inserts (2026-12-26); deletes
    # record NOTHING beyond their claimed row (2026-12-26); moves'
    # landings ride historical_blade_moves (2026-12-26). The shift gate
    # (visit 5, 2026-12-07) survives as LIVE-side behavior only: the
    # gapless rebuild still fires on genuine shifts -- the RECORDING is
    # now the argument tables. The ruling-order twin
    # (historical_ruling_order) is ALSO dropped (pass 5 -- the multi-pass
    # ruling build retired its faces; the parentage-event log carries
    # the ruling family's recording).
    for block in tx.blocks:
        if block["anchor"] >= len(tx.revisions):
            continue
        anchor = first + block["anchor"]
        # historical_split_travel (M4 split recording, user ruling
        # 2026-12-25): ONE row per MOVED blade, anchored on the split's
        # DRIVER row (the block anchor), travel_rank 1-based in the blades[]
        # argument order. Same anchored tagging (write_uuid derives off the
        # anchor history row) + append-only log
        # philosophy as the twins; rows mint NO history_refs mirror (the
        # anchor is a pointer, not a claim). The source chain contributes
        # NOTHING here -- its post-state re-derives on replay.
        for cid, ids in block["split_travel"]:
            for pos, bid in enumerate(ids):
                conn.execute(
                    "INSERT INTO hist.historical_split_travel "
                    "(history_ordinal, new_chain_uuid_ordinal, blade_uuid_ordinal, travel_rank_ordinal) "
                    "VALUES (?, ?, ?, ?)",
                    (anchor, _history_uuid_ordinal(conn, cid),
                     _history_uuid_ordinal(conn, bid), pos + 1))
        # historical_blade_inserts (mid-chain-insert argument family, user
        # ruling 2026-12-26): ONE row per reordered blade_insert -- the
        # insert position argument verbatim (0-based, pre-state). The
        # chain/blade endpoints JOIN off the historical_blades family row at
        # the same anchor (the family subject principle). Anchored tagging
        # (write_uuid derives off the anchor history row); rows mint NO
        # history_refs mirror. REPLACES the twin
        # firing for the mid-chain insert.
        for idx in block["blade_inserts"]:
            conn.execute(
                "INSERT INTO hist.historical_blade_inserts "
                "(history_ordinal, insert_at_index) "
                "VALUES (?, ?)",
                (anchor, idx))
        # historical_blade_moves (move-landing recording, user ruling
        # 2026-12-26): ONE row per blade_move -- the destination chain
        # (sidecar-space ordinal) + the RESOLVED landing index. The
        # blade rides the anchor's subject; the source chain re-derives
        # from the live data at replay. Anchored tagging (write_uuid derives
        # off the anchor history row); rows mint NO history_refs mirror.
        for dst_cid, landed in block["blade_moves"]:
            conn.execute(
                "INSERT INTO hist.historical_blade_moves "
                "(history_ordinal, dst_chain_uuid_ordinal, move_at_index) "
                "VALUES (?, ?, ?)",
                (anchor, _history_uuid_ordinal(conn, dst_cid),
                 landed))
        # (the historical_ruling_order twin is RETIRED AND DROPPED --
        # user ruling 2026-12-26, pass 5: the multi-pass ruling build
        # retired its faces per verb; the parentage-event log below
        # carries the ruling family's recording.)
        # historical_ruling_admin (the parentage-event log, 2026-12-20;
        # user ruling 2026-12-26: put's GAINED-parent rows ride here too
        # -- the twin's placement face is retired): one row per
        # parentage EVENT (move = from+to; detach = popped; put = gained,
        # extra NULL). Anchored on the history row (write_uuid derives off
        # it); append-only, NOT 1:1 with history rows (a detach / a multi-
        # parent put fans out to N under one anchor). anchor_idx: the
        # block's anchor when None; an explicit revision INDEX when the
        # put's own row anchors it. No history_refs mirror -- the anchor
        # is a pointer, not a claim; the table sits outside the
        # full-bijection subject set.
        for anchor_idx, pid, extra in block["ruling_admin"]:
            a_anchor = first + anchor_idx if anchor_idx is not None else anchor
            conn.execute(
                "INSERT INTO hist.historical_ruling_admin "
                "(history_ordinal, parent_uuid_ordinal, extra_uuid_ordinal) "
                "VALUES (?, ?, ?)",
                # the endpoints are sidecar-space ordinals (the
                # historical_uuids registry); extra is NULL on detaches
                # and put gains
                (a_anchor, _history_uuid_ordinal(conn, pid),
                 _history_uuid_ordinal(conn, extra) if extra is not None else None))


def _begin(conn):
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.Error as e:
        raise VerbError("db_error", f"begin: {e}") from None


def _rollback(conn):
    try:
        conn.execute("ROLLBACK")
    except sqlite3.Error:
        pass


# ------------------------------------------------------------------ op tokens

# The recorded-op vocabulary (ruled 2026-12-03 -- stage 1 of the two-stage
# op-token shape): every history row's op is the verb's `class / action`
# token (space-slash-space separator). Stage 2 (the Phase 3 normalization,
# walk 2 pass H) is BUILT: the sidecar's `historical_ops` register holds
# the distinct class / action pairs and the history row records the
# register's op_id (the read side renders the token back). The
# decomposition is a pure function over the closed vocabulary: flat verbs
# look up their whole token; the three action verbs (open_item /
# intention / ruling) qualify their class with the request's action at
# mint time. The deflection cache's request-level op stays the
# tool-surface verb name (a separate concern); batch / deflected_write
# mint no rows of their own (batch swaps tx.op per op; the cache is
# memory, not truth).
_OP_TOKENS = {
    "equip": "vambrace / equip",
    "acquire": "vambrace / acquire",
    "saga": "vambrace / saga",
    "chain_put": "chain / put",
    "chain_split": "chain / split",
    "chain_merge": "chain / merge",
    "chain_delete": "chain / delete",
    "blade_insert": "blade / insert",
    "blade_edit": "blade / edit",
    "blade_move": "blade / move",
    "blade_delete": "blade / delete",
    "reblade_put": "reblade / put",
    "reblade_delete": "reblade / delete",
}
_OP_CLASSES = {  # action verbs: class + " / " + the request's action
    "open_item": "open_item",
    "intention": "intention",
    "ruling": "ruling",
}


def _vambrace_op_row(conn, hid, op, source_uuid=None, saga=None):
    """historical_vambrace_ops (Phase 2 visit 1, ruled 2026-12-05): one
    row per claiming vambrace-op history row, PK = that row's history_ordinal
    (FK onto the sidecar's history) -- 1:1 with the claiming rows, WIDE
    new-value-only columns. Column usage is op-driven (the op tells
    replay which column to read and how to use it): the equip birth row
    carries source_uuid = the vambrace's own uuid; the acquire birth row
    carries source_uuid = the SOURCE vambrace's uuid (the mythos carries
    it); the saga rows (the equip ride-along + the saga action) carry
    saga = the value (sagas mint their own history rows -- the equip
    birth row carries no saga). New-value-only: the old value is
    derivable under function replay. No history_refs mirror -- like the
    order twins, the table sits outside the full-bijection subject set.

    DUMMY BRANCH (revisit when the op lands): the regenesis birth row
    (the deferred rewind) will claim (source_uuid = the request's
    write_id, saga = NULL). The op does not exist yet -- unreachable.
    """
    if op == "vambrace / regenesis":
        raise NotImplementedError(
            "regenesis claims (source_uuid = the write_id, saga = NULL); "
            "revisit when the rewind op lands")
    conn.execute(
        "INSERT INTO hist.historical_vambrace_ops "
        "(history_ordinal, source_uuid, saga) VALUES (?, ?, ?)",
        (hid, source_uuid, saga))


def _op_token(verb, action, qualifier):
    """The recorded op for a verb (the closed vocabulary above). PHASE 2
    (ruled 2026-12-24): every token is THREE-COMPONENT -- `class /
    action / qualifier` -- and every call site passes all three
    parameters explicitly; the qualifier is never assumed (base ops pass
    '' explicitly). Flat verbs take their (class, action) from the table
    (the action argument is ignored -- pass None); action verbs take the
    request's action. An action verb with no action supplied: the bare
    class stands as the pre-validation placeholder -- FORM-INVALID under
    the three-only resolver BY DESIGN (dispatchers validate the action
    before any row can mint, so a bare or unvalidated token is never
    recorded; were it ever to reach the resolver, it fails loud). A verb
    that mints no rows of its own (batch / deflected_write /
    register_autoexport / deregister_autoexport) returns its own name."""
    if verb in _OP_TOKENS:
        return f"{_OP_TOKENS[verb]} / {qualifier}"
    if verb in _OP_CLASSES:
        cls = _OP_CLASSES[verb]
        if action is None:
            return cls
        return f"{cls} / {action} / {qualifier}"
    return verb


def _ruling_put_token(variant):
    """The qualified `ruling / put` token (op-qualifier phase 1, ruled
    2026-12-24; the mapping restated by the user's SHAPE ruling the
    same day): `ruling / put / <variant>` -- the variant IS the
    recording FOOTPRINT (the op-token shape rule): the specific set of
    sidecar history tables the op's rows write beyond the history row.
    FULL = content AND parentage (history + historical_rulings +
    ruling_order twin) -- a fresh mint (parents are REQUIRED, so a
    mint is always whole-shape) AND a content-change-with-parent-gain
    call; BODY = content only (history + historical_rulings); PARENT =
    a parentage-gain only (history + twin). EXACT match: the footprint
    IS the token -- call surface (standalone vs ride-along) and
    parameter names are irrelevant. The set is EXHAUSTIVE -- the base
    `ruling / put` token is neither recorded NOR seeded (phase 3
    dropped its row; the register carries the qualified set only)."""
    return _op_token("ruling", "put", variant)


def _rev(tx, uuid, op=None):
    """Mint one event (SPEC 3.17, three-id model; Phase-3 condensation --
    the event is IDENTITY-ONLY: op + subject, the value slots dropped).
    One user-requestable verb = one history_id (ruled 2026-12-02): each
    write's rows are its PRIMARY (the requested verb's own row) plus
    RIDE-ALONGS -- parameters that independently describe a discrete
    action (the saga on equip, the intention mints on chain_put /
    chain_split), each in its own family op. Everything inherent to the
    verb itself (the split's header / maps / travels / autolinks, the
    merge's travels / map union / retargets / cascade deaths, the
    chain_put's map rows, the blade writes' autolink refs) mints NO row:
    re-derived on replay when the recorded verb is re-fired. op=None
    defaults to tx.op (the verb's recorded token -- for a batch, the op's
    token, set by _h_batch around each dispatch). The no-op dedupe
    (old == new) is GONE with the value slots -- every call site already
    guards its own change check before calling."""
    tx.revisions.append((op if op is not None else tx.op, uuid))


def _hist_attached(conn):
    """True when the history sidecar is ATTACHed as `hist` — every
    routed open (server, P3); a bare unit-level connection carries no
    sidecar and mints no revision rows."""
    return any(r["name"] == "hist" for r in conn.execute("PRAGMA database_list"))


def _run_write(handler, conn, args, name):
    # action verbs carry their action from the request; the dispatchers
    # validate it before any row can mint
    tx = _Tx(now_ns(), _op_token(name, args.get("action"), ""))
    write_id = new_uuid7()
    _begin(conn)
    try:
        # walk 2 op 2: lockstep birth registration -- the request's uuid
        # into BOTH registries (same spanning tx)
        _register_write_id(conn, write_id)
        tx.start_block()  # the top-level write is one verb instance
        result = handler(conn, args, tx)
        # events (SPEC 3.17, three-id model): the handler collected the
        # per-event changes on tx.revisions; each mints a sidecar history
        # row + its 1:1 history_refs mirror in this same spanning tx. A
        # zero-event request mints nothing -- the write_id is
        # minted-but-unrecorded, never clawed back. A bare unit-level
        # connection has no `hist` attached and stores no timeline rows.
        _mint_events(conn, write_id, tx)
        result = dict(result)
        result["write_id"] = write_id
        ops = result.get("ops")
        if isinstance(ops, list):  # batch: every per-op result carries the one write_id
            for opres in ops:
                if isinstance(opres, dict):
                    opres["write_id"] = write_id
        # autoexport cascade (SPEC 3.18): a deleted registered root can
        # never re-trigger -- remove its register rows in the same
        # transaction (tx.deleted is the internal delete set)
        if tx.deleted:
            conn.execute(
                "DELETE FROM autoexport_registers WHERE root_uuid_ordinal IN "
                "(SELECT uuid_ordinal FROM uuids WHERE uuid IN ("
                + ",".join("?" * len(tx.deleted)) + "))",
                list(tx.deleted),
            )
        # deflected-writes auto-clear: a later IDENTICAL successful write pays
        # off the pending rows claiming (op, canonical args). Same tx, before
        # COMMIT -- a rollback undoes the clear (the clear can never outlive its
        # write). No extra timeline rows: the satisfying write's own
        # events record it.
        if name != "deflected_write":  # the cache verb never deflects itself
            if name == "batch":
                for op in args.get("ops") or []:
                    if not isinstance(op, dict):
                        continue
                    oargs = op.get("args")
                    if oargs is None:
                        oargs = {}
                    conn.execute(
                        "UPDATE deflected_writes SET state = 'cleared', cleared_at = ? "
                        "WHERE state = 'pending' AND op = ? AND args = ?",
                        (tx.now, op.get("op"), canon_args(oargs)),
                    )
            else:
                conn.execute(
                    "UPDATE deflected_writes SET state = 'cleared', cleared_at = ? "
                    "WHERE state = 'pending' AND op = ? AND args = ?",
                    (tx.now, name, canon_args(args)),
                )
        conn.execute("COMMIT")
        return result
    except sqlite3.Error as e:
        _rollback(conn)
        raise VerbError("db_error", str(e)) from None
    except VerbError:
        _rollback(conn)
        raise
    except Exception:
        _rollback(conn)
        raise


# --------------------------------------------------------------- write verbs

# The ruling verb family's kind (ruled 2026-12-03): direction
# PARENT -> RULING (the registry-pointing convention, cf. name-ref).
# Rulings are never autolink targets; the only ruled-at edge ops live in
# the ruling verb family plus the structural verbs (the reblade closure
# rejects the kind on the public reblade surface: protected_kind).
RULED_AT = "ruled-at"

# The orphan-rescue holding pen (ruled 2026-12-03; migrated to an
# INTENTION carrier, user ruling 2026-12-18; renamed, user ruling
# 2026-12-25): a server constant. A detach that would leave a ruling
# with zero live parents lands the ruling here instead of dying; the
# pen drains one ruling/move at a time. The pen is NOT a seed (user
# ruling 2026-12-25, reversing the same day's join): it is BORN on the
# first-ever orphanage (no_autolink=1 -- the backbone pattern), an
# empty pen stays deletable, and a deleted pen self-heals on the next
# orphanage (the birth branch fires on a remint).
ORPHAN_PEN = "Orphaned Rulings"

# The backbone seed terms (user ruling 2026-12-24; de-prefixed, user
# ruling 2026-12-25 -- the tag erroneously reintroduced the Terms space
# the no_autolink flag replaced): equip seeds these as backbone
# intentions (each no_autolink=1, each minted with its own `intention`
# event -- the 2026-11-30 pitfall honored), and acquire's
# seed-guarantee pass guarantees them. Alphabetized (order is
# irrelevant to seeds -- standing rule 2026-12-24). The pen is NOT
# part of the seed set (user ruling 2026-12-25).
BACKBONE_INTENTIONS = (
    "Characters", "Glossary", "History", "Locations", "Notes",
    "Organizations", "Plot", "Systems", "Themes",
)


def _intention_entries(conn, tx, intentions):
    """The upsert ENTITY phase (SPEC 3.1; the chain_split phase 1 /
    chain_put entity rows).

    Upsert each supplied entry by name: absent intentions are created
    (no_autolink default 0); an existing intention's no_autolink updates
    only if supplied (presence-masked). Events (full-bijection, 2026-12-01):
    a created intention claims ONE event under the intention's own uuid
    with the FAMILY op `intention / put` (the row-modification family, not
    the request that carried it) -- a first appearance is a change; the
    name rides the family snapshot (events are IDENTITY-ONLY since the
    Phase-3 condensation). An existing entity whose refining variable
    (no_autolink) actually changes has its row modified -> it claims ONE
    event; the refining values ride the family snapshot (the visit-3
    spin-out).

    Returns (members, changed): members = [(id, name, no_autolink)] in
    supplied order; changed = any entity row created or updated."""
    if not isinstance(intentions, list):
        raise VerbError("validation_failed", "intentions must be an array")
    members = []
    changed = False
    for entry in intentions:
        if not isinstance(entry, dict):
            raise VerbError("validation_failed", "each intention entry must be an object with 'name'")
        name = entry.get("name")
        _need_str(name, "intention name")
        no_autolink = entry.get("no_autolink")
        if no_autolink is not None and no_autolink not in (0, 1):
            raise VerbError("validation_failed", f"intention no_autolink must be 0 or 1, got {no_autolink!r}")
        row = conn.execute(
            "SELECT u.uuid AS intention_id, i.no_autolink FROM intentions i JOIN uuids u ON u.uuid_ordinal = i.intention_uuid_ordinal WHERE i.intention_name = ?", (name,)
        ).fetchone()
        if row is None:
            sid = new_uuid7()
            # walk 2 pass B: lockstep registration
            sid_ord = _main_uuid_ordinal(conn, sid)
            conn.execute(
                "INSERT INTO intentions (intention_uuid_ordinal, intention_name, no_autolink, created, updated) "
                "VALUES (?, ?, ?, ?, ?)",
                (sid_ord, name, no_autolink or 0, tx.now, tx.now),
            )
            # the name-ref sync (user ruling 2026-12-25): directly after
            # the core mint, before the next row-generating step; a
            # flagged mint skips (not in the name-ref space)
            _sync_mint(conn, tx, sid, name, no_autolink or 0)
            # The name always mints (a first appearance is a change),
            # family op `intention / put`; the visit-3 spin-out records
            # the POST-MINT snapshot (intention_name + no_autolink) in
            # historical_intentions, anchored at flush.
            idx = len(tx.revisions)
            _rev(tx, sid, op=_op_token("intention", "put", ""))
            # walk 1 pass 3: the name rides historical_freeform
            tx.families[idx] = (_freeform_ordinal(conn, name), no_autolink or 0)
            changed = True
        else:
            sid = row["intention_id"]
            entity_changed = False
            if no_autolink is not None and row["no_autolink"] != no_autolink:
                conn.execute(
                    "UPDATE intentions SET no_autolink = ?, updated = ? WHERE intention_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                    (no_autolink, tx.now, sid),
                )
                entity_changed = True
            if entity_changed:
                # The row was modified (refining-variable-only) -> it
                # claims exactly ONE event, identity-only (op + subject;
                # the call site guards its own change check).
                # The visit-3 spin-out records the POST-image (the
                # unchanged name + the new no_autolink).
                idx = len(tx.revisions)
                tx.revisions.append((_op_token("intention", "put", ""), sid))
                # walk 1 pass 3: the name rides historical_freeform
                tx.families[idx] = (_freeform_ordinal(conn, name), no_autolink)
                changed = True
        if row is None:
            eff_flag = no_autolink or 0
        elif no_autolink is not None:
            eff_flag = no_autolink  # the updated value (row is pre-update)
        else:
            eff_flag = row["no_autolink"]
        members.append((sid, name, eff_flag))
    return members, changed


def _map_intentions(conn, tx, chain_id, members, chain_name, mint_rows=True):
    """The upsert MAP phase (SPEC 3.1; the chain_split / chain_put
    membership rows). Memberships not already mapped are inserted
    (add-only). Each NEWLY inserted membership mints ONE
    `intention / attach` ride-along row (user ruling 2026-12-06: the
    intention is a ride-along verb -- its events are not subsumed by
    the chain action; emission order: intention exists, chain exists,
    link the two) -- WHEN `mint_rows` (the chain_put path: every
    membership there is caller-supplied, parameter-driven). The
    chain_split path passes `mint_rows=False` for its INHERITED
    memberships (user ruling 2026-12-06, scope corrected 2026-12-25:
    the duplication is verb-inherent -- disk-only, unclaimed,
    re-derived on replay by re-firing the verb) and `mint_rows=True`
    for its SUPPLIED memberships (parameter-driven -- the attach
    ride-alongs mint, exactly like chain_put's). The attach mint is
    OPTIONAL either way -- the same no-op check everywhere: an
    already-mapped membership (INSERT OR IGNORE, rowcount 0) mints
    NOTHING. The row sits UNDER THE
    INTENTION (the subject, the detach mirror); the chain endpoint
    (chain_uuid_ordinal -- the typed
    replay datum) rides historical_chain_intention_map (the visit-3
    family). Returns changed = any map row inserted (it gates the
    owning chain's updated sidekick)."""
    changed = False
    # walk 2 pass C: the map's chain side is an ordinal too
    cid_ord = _main_uuid_ordinal(conn, chain_id)
    for sid, _mname, _flag in members:
        # walk 2 pass B: the map's intention side is an ordinal
        sid_ord = _main_uuid_ordinal(conn, sid)
        cur = conn.execute(
            "INSERT OR IGNORE INTO chain_intention_map (chain_uuid_ordinal, intention_uuid_ordinal) VALUES (?, ?)",
            (cid_ord, sid_ord),
        )
        if cur.rowcount == 1:  # a membership newly mapped to this chain
            changed = True
            if mint_rows:
                # the attach ride-along: the membership is new -> the
                # membership-event row mints (the detach mirror); an
                # already-mapped membership (rowcount 0) mints nothing
                idx = len(tx.revisions)
                _rev(tx, sid, op=_op_token("intention", "attach", ""))
                tx.families[idx] = (chain_id,)
    return changed



def _autolink(conn, tx, src_blade_id, text):
    """Run SPEC 1.6 auto-linking for a written blade.

    Returns (expected, minted, candidates): expected is the full set of
    entity ids the text exactly matches (the name-refs that should exist
    after the write); minted lists only the refs created now.
    """
    exact, candidates = analyze(text, load_aliases(conn))
    minted = mint_name_refs(conn, src_blade_id, exact, tx.now,
                            _kind_ordinal(conn, "name-ref"),
                            _main_uuid_ordinal)
    # NO history rows for the minted refs (ruled 2026-12-02, one verb =
    # one history_id): the autolink is an automatic consequence inherent
    # to the carrying blade verb -- replay re-fires the verb and the
    # autolink re-derives. Explicit reblade_put keeps its first-class row.
    return {h["id"] for h in exact}, minted, candidates


def _sync_mint(conn, tx, entity_id, name, no_autolink=0):
    """The name-ref sync for a freshly minted name-ref-space entity
    (user ruling 2026-12-25): runs DIRECTLY after the core mint operation
    and before the write moves to the next history-ID-generating
    operation. A flagged mint (no_autolink=1) is not in the name-ref
    space -- it skips (the registry excludes it; a later 1->0 flip does
    NOT re-sync). Disk-only: the sync mints NO history rows (the
    autolink-consequence category, ruled 2026-12-02 -- replay re-fires
    the mint verb and the sync re-derives)."""
    if no_autolink:
        return []
    return sync_name_refs(conn, entity_id, name, tx.now,
                          _kind_ordinal(conn, "name-ref"),
                          _main_uuid_ordinal)


def _h_chain_put(conn, args, tx):
    name = args.get("name")
    if name is not None:
        _need_str(name, "name")
    intentions = args.get("intentions")
    i = args.get("chain_id")
    if i is not None and not isinstance(i, str):
        raise VerbError("validation_failed", "chain_id must be a uuid string")
    row = None
    if i:
        row = conn.execute("SELECT c.*, u.uuid AS chain_id FROM chains c JOIN uuids u ON u.uuid_ordinal = c.chain_uuid_ordinal WHERE c.chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (i,)).fetchone()
        if row is None:
            raise VerbError("not_found", f"chain {i} not found")
        # SPEC 3.1: renames are chain_put(chain_id, new name) — a name that differs
        # from the resolved name is a rename, not a validation failure.
    elif name is not None:
        row = conn.execute("SELECT c.*, u.uuid AS chain_id FROM chains c JOIN uuids u ON u.uuid_ordinal = c.chain_uuid_ordinal WHERE c.chain_name = ?", (name,)).fetchone()
    if row is None and name is None:
        raise VerbError("validation_failed", "name is required to create a chain")
    # Ride-alongs lead (ruled 2026-12-02): the supplied intention entities
    # are checked/minted BEFORE the chain_put itself -- the entity phase
    # needs no chain id; the map phase runs after the header exists and
    # mints an `intention / attach` ride-along per newly inserted
    # membership (the hook, ruled 2026-12-06). One row per entity
    # ride-along (family `intention / put`); the header row below is the write's
    # single `chain / put` row.
    members = None
    ent_changed = False
    if intentions is not None:
        members, ent_changed = _intention_entries(conn, tx, intentions)
    # The ruling-order recording (the host-side `rulings` array) anchors
    # the PRIMARY -- the next row minted (a no-op host anchors its first
    # ruling ride-along instead: the default position already holds).
    tx.set_anchor()
    if row is None:
        cid = new_uuid7()
        # walk 2 pass C: lockstep registration -- the new chain's uuid
        # seats in the registry before the row references it
        cid_ord = _main_uuid_ordinal(conn, cid)
        conn.execute(
            "INSERT INTO chains (chain_uuid_ordinal, chain_name, created, updated) VALUES (?, ?, ?, ?)",
            (cid_ord, name, tx.now, tx.now),
        )
        # the name-ref sync (user ruling 2026-12-25): directly after the
        # core mint, before the next row-generating step
        _sync_mint(conn, tx, cid, name)
        idx = len(tx.revisions)
        _rev(tx, cid)  # the primary: a first appearance is a change
        # walk 1 pass 4: the name rides historical_freeform
        tx.families[idx] = (_freeform_ordinal(conn, name),)  # the chain-header family (visit 4): the post-put name
        final_name = name
    else:
        cid = row["chain_id"]
        renamed = name is not None and row["chain_name"].casefold() != name.casefold()
        if renamed:
            dup = conn.execute(
                "SELECT u.uuid AS chain_id FROM chains c JOIN uuids u ON u.uuid_ordinal = c.chain_uuid_ordinal "
                "WHERE c.chain_name = ? AND c.chain_uuid_ordinal <> (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (name, cid)
            ).fetchone()
            if dup is not None:
                raise VerbError("duplicate_name", f"chain name {name!r} is taken (id {dup['chain_id']})")
            conn.execute(
                "UPDATE chains SET chain_name = ?, updated = ? WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                (name, tx.now, cid),
            )
            idx = len(tx.revisions)
            _rev(tx, cid)  # the primary (the rename)
            # walk 1 pass 4: the rename's post-image name rides historical_freeform
            tx.families[idx] = (_freeform_ordinal(conn, name),)  # (the old name stays derivable)
        final_name = name if renamed else row["chain_name"]
    if members is not None:
        # the map phase: each NEWLY inserted membership mints an
        # `intention / attach` ride-along row (user ruling 2026-12-06 --
        # the attach rows follow the header: intention exists, chain
        # exists, link the two); an already-mapped membership mints
        # NOTHING (the no-op check). The owning chain's updated sidekick
        # rides only on an actual row change (no entity update, no map
        # insert -> no bump: a no-op chain_put is a zero-event write,
        # the 2026-12-01 timestamp guard).
        map_changed = _map_intentions(conn, tx, cid, members, final_name)
        if ent_changed or map_changed:
            conn.execute("UPDATE chains SET updated = ? WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                         (tx.now, cid))
    # The host-side `rulings` array (ruled 2026-12-03, §4.2): entries
    # upserted by NAME (rulings are created by name, host side), each
    # fresh entry riding the host's primary row (array order).
    out = _chain_composite(conn, cid)
    if args.get("rulings") is not None:
        out["rulings"] = _host_rulings(conn, tx, cid, args["rulings"])
    return out


def _h_chain_delete(conn, args, tx):
    """chain_delete: the actual-deletion forensic surface (the J6
    precedent stands) -- the SUBJECT ROW ONLY (ruling 2026-12-01 18:11,
    "cascades ride on the verb"): the header's death claims ONE
    identity-only forensic row (op + subject; the name no longer rides
    the row). The cascade-consequence rows -- the blades,
    the intention-map rows, and the OUTGOING reblades (the header's and
    the blades') -- are modified-but-unclaimed: re-derived on replay
    from verb + subject + state (rewinds cut at write_id boundaries).
    The cascade DELETEs run as before; incoming reblades are preserved
    and carry no rows."""
    row = _find_chain(conn, args, "chain_id", "name")
    if row is None:
        raise VerbError("not_found", "chain not found (chain_id or name required)")
    cid, cname = row["chain_id"], row["chain_name"]
    incoming = conn.execute(
        "SELECT s.uuid AS src_uuid, d.uuid AS dst_uuid, r.note, r.created, k.reblade_kind AS kind FROM reblades r "
        "JOIN reblade_kinds k ON k.reblade_kind_ordinal = r.reblade_kind_ordinal "
        "JOIN uuids s ON s.uuid_ordinal = r.src_uuid_ordinal "
        "JOIN uuids d ON d.uuid_ordinal = r.dst_uuid_ordinal "
        "WHERE d.uuid = ?", (cid,)).fetchall()
    # the cascade blades' ids: they feed tx.deleted, which is
    # functionally load-bearing -- _run_write executes the
    # autoexport-register cleanup DELETE over it (SPEC 3.18). NO
    # history rows for the cascade (cascades ride on the verb).
    blade_ids = [
        r["blade_id"] for r in conn.execute(
            "SELECT g.uuid AS blade_id FROM blades b "
            "JOIN uuids g ON g.uuid_ordinal = b.blade_uuid_ordinal "
            "WHERE b.chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (cid,))
    ]
    # The ruling cascade (ruled 2026-12-03: the trigger set is EXACTLY the
    # three delete verbs): the chain and its cascade blades die as
    # parents; child rulings left with zero live parents die with them
    # (inherent, unclaimed). Runs BEFORE the outgoing reblades (the
    # ruled-at edges) are gone.
    killed_rulings = _ruling_cascade(conn, [cid] + blade_ids)
    conn.execute("DELETE FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (cid,))  # outgoing (header)
    conn.execute(
        "DELETE FROM reblades WHERE src_uuid_ordinal IN "
        "(SELECT blade_uuid_ordinal FROM blades "
        "WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?))",
        (cid,),
    )
    conn.execute("DELETE FROM chains WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (cid,))   # blades + map cascade
    tx.deleted.add(cid)
    _rev(tx, cid)  # survives the entity (the forensic surface)
    for bid in blade_ids:  # cascade blades: the delete set only, no rows
        tx.deleted.add(bid)
    return {"incoming": [_reblade_dict(r) for r in incoming],
            "killed_rulings": killed_rulings}


def _h_chain_split(conn, args, tx):
    src = _resolve_chain_ref(conn, args.get("source"))
    sid = src["chain_id"]
    blades_arg = args.get("blades")
    if not isinstance(blades_arg, list) or not blades_arg:
        raise VerbError("validation_failed", "blades must be a non-empty array of uuids")
    name = args.get("name")
    _need_str(name, "name")
    dup = conn.execute("SELECT u.uuid AS chain_id FROM chains c JOIN uuids u ON u.uuid_ordinal = c.chain_uuid_ordinal WHERE c.chain_name = ?", (name,)).fetchone()
    if dup is not None:
        raise VerbError("duplicate_name", f"chain name {name!r} is taken (id {dup['chain_id']})")
    by_id = {b["blade_id"]: b for b in _ordered_blades(conn, sid)}
    moved = []
    for bid in blades_arg:
        if not isinstance(bid, str) or bid not in by_id:
            existing = conn.execute(
                # walk 2 pass D: uuid-gated ordinal probe (existence-only)
                "SELECT blade_uuid_ordinal FROM blades "
                "WHERE blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                ((bid,) if isinstance(bid, str) else (None,)),
            ).fetchone()
            if existing is None:
                raise VerbError("not_found", f"blade {bid!r} not found")
            raise VerbError("validation_failed", f"blade {bid} does not belong to source chain {sid}")
        if bid in moved:
            raise VerbError("validation_failed", f"blade {bid} listed more than once")
        moved.append(bid)
    # The ruling disposition (ruled 2026-12-03, §4.1): the clone set =
    # the rulings carrying the SOURCE chain as a live parent (the source
    # parentage specifically; a ruling's other parents are untouched).
    # Default = automatic duplication (clone: keeps S, gains S', one
    # `ruling / put / parent` row); move_rulings = a parentage transfer S -> S'
    # (one `ruling / move` row -- the BASE token, user ruling 2026-12-26 pass 2); stay_rulings = zero rows (stays under S
    # only). A split NEVER cascade-kills a ruling (every path ends with
    # >= 1 parent).
    def _check_ruling_list(value, what):
        if value is None:
            return []
        if not isinstance(value, list):
            raise VerbError("validation_failed", f"{what} must be an array of ruling uuids")
        out = []
        for r in value:
            if not isinstance(r, str) or not _UUID_RE.match(r):
                raise VerbError("validation_failed", f"{what} entries must be uuid strings")
            if r in out:
                raise VerbError("validation_failed", f"ruling {r} listed more than once")
            out.append(r)
        return out

    move_rulings = _check_ruling_list(args.get("move_rulings"), "move_rulings")
    stay_rulings = _check_ruling_list(args.get("stay_rulings"), "stay_rulings")
    if set(move_rulings) & set(stay_rulings):
        raise VerbError(
            "validation_failed",
            "move_rulings and stay_rulings must be disjoint: "
            + ", ".join(sorted(set(move_rulings) & set(stay_rulings))))
    clone_set = _parent_list(conn, sid)  # the live S -> R edges, slot order
    for r in move_rulings + stay_rulings:
        if conn.execute("SELECT 1 FROM rulings WHERE ruling_uuid_ordinal = "
                        "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (r,)).fetchone() is None:
            raise VerbError("not_found", f"ruling {r} not found")
        if r not in clone_set:
            raise VerbError(
                "validation_failed",
                f"ruling {r} does not carry the source chain as a live parent")
    move_set, stay_set = set(move_rulings), set(stay_rulings)
    clones = [r for r in clone_set if r not in move_set and r not in stay_set]
    # The four-phase shape (user-ruled 2026-12-01): 1 -> 2 -> 3, referent
    # rows lead the rows that reference them.
    # Phase 1: the supplied intention entities (absent ones created; the
    # entity rows carry the family op `intention`).
    members = []
    supplied = args.get("intentions")
    if supplied is not None:
        members, _ent_changed = _intention_entries(conn, tx, supplied)
    # Inheritance + additions (user ruling 2026-12-01 21:25): the new
    # chain starts tied to EVERY intention the source chain is tied to,
    # plus the supplied additions -- split and merge are map-symmetric
    # (merge unions the dissolved chain's memberships into the survivor).
    # Inherited rows lead (name order); a supplied intention already in
    # the source's membership maps once, at the inherited slot
    # (INSERT OR IGNORE dedupes the second occurrence).
    inherited = [
        (r["intention_id"], r["intention_name"], r["no_autolink"])
        for r in conn.execute(
            "SELECT w.uuid AS intention_id, s.intention_name, s.no_autolink FROM chain_intention_map m "
            "JOIN intentions s ON s.intention_uuid_ordinal = m.intention_uuid_ordinal "
            "JOIN uuids w ON w.uuid_ordinal = s.intention_uuid_ordinal "
            "WHERE m.chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) ORDER BY s.intention_name COLLATE NOCASE", (sid,))
    ]
    # Phase 2: the effective chain_put. The header birth IS recorded
    # by the `chain / split` driver row (phase 3a): that row IS the
    # birth --
    # and (user ruling 2026-12-07: the new chain is a standard
    # header) its name rides the chain-header family table on the
    # driver's history_ordinal (historical_chains -- no specialized
    # table). The map phase's RECORDING splits in two (user ruling
    # 2026-12-25, correcting the 2026-12-06 ruling's scope): the
    # INHERITED memberships are verb-inherent (the duplication -- NO
    # attach rows, unclaimed, re-derived on replay by re-firing the
    # verb, like chain_merge's map union); the SUPPLIED memberships are
    # PARAMETER-DRIVEN and mint their `intention / attach` ride-alongs
    # exactly like chain_put's map phase -- but AFTER the driver row
    # (phase 3a): THE CHAIN MUST EXIST BEFORE ANYTHING CAN ATTACH
    # (user ruling 2026-12-25 -- the emission principle applied to the
    # recording: a reference is never emitted before its referent's
    # birth record). The ride-along entity mints
    # of phase 1 are the write's other rows.
    nid = new_uuid7()
    # walk 2 pass C: lockstep registration (the split's new header)
    nid_ord = _main_uuid_ordinal(conn, nid)
    conn.execute(
        "INSERT INTO chains (chain_uuid_ordinal, chain_name, created, updated) VALUES (?, ?, ?, ?)",
        (nid_ord, name, tx.now, tx.now),
    )
    # the name-ref sync (user ruling 2026-12-25): directly after the
    # core mint, before the map phase's row-generating work
    _sync_mint(conn, tx, nid, name)
    # inherited memberships: INTRINSIC -- disk-only, no rows
    _map_intentions(conn, tx, nid, inherited, name, mint_rows=False)
    # Phase 3: the split proper.
    # 3a: the driver row -- THIS IS THE BIRTH of phase 2's chain: the
    # subject is the source ("it is being split from") and the row is
    # IDENTITY-ONLY (the Phase-3 condensation dropped the value slots;
    # the new chain's uuid is re-derived on replay -- the verb is
    # deterministic from its recorded parameters). This row is the
    # historical_split_travel anchor (M4 recording, user ruling
    # 2026-12-25 -- the split's travel rows pin to this driver) AND
    # carries the new chain's name as its family payload
    # (historical_chains, on this row's history_ordinal -- user ruling
    # 2026-12-07: a standard header, no specialized table).
    tx.set_anchor()
    idx = len(tx.revisions)
    _rev(tx, sid, op=_op_token("chain_split", None, ""))
    # walk 1 pass 4: the new chain's name rides historical_freeform
    tx.families[idx] = (_freeform_ordinal(conn, name),)
    # 3a1: the SUPPLIED memberships' attach ride-alongs -- AFTER the
    # driver row (the chain's birth record): the chain must exist
    # before anything can attach (user ruling 2026-12-25 -- the
    # emission principle applied to the recording). The no-op check
    # holds: a supplied intention already mapped via inheritance was
    # inserted at the inherited slot and mints nothing here.
    _map_intentions(conn, tx, nid, members, name, mint_rows=True)
    # 3a2: the ruling disposition rows -- the clone rows (deterministic
    # order: the source's slot list) then the move rows (param order);
    # stay rulings mint nothing. The edges + slots are disk work; the
    # rows are the CLAIMED events (the clone's parent-gain =
    # `ruling / put / parent`; the transfer = `ruling / move`
    # -- they do not join
    # the unclaimed set). The recording redesign (2026-12-20), revised
    # by user ruling 2026-12-26: the clone's parentage face is ONE admin
    # row (gained parent = the new chain, extra NULL) anchored on the
    # clone's own row; the move's face is ONE admin row per
    # moved ruling (parent = the source chain, extra = the new chain)
    # anchored on the MOVE'S OWN row (user ruling 2026-12-26 -- the
    # uniform-shape fix: the driver anchor piled every move's admin row
    # onto one row, recoverable only by param order); the reorder sets
    # are RETIRED (pass 2). The driver anchors the split_travel blade
    # rows. The kind ordinal (normalization step 2):
    # the ruled-at edge writes carry the register's ordinal.
    ruled_ord = _kind_ordinal(conn, RULED_AT)
    for r in clones:
        idx = len(tx.revisions)
        _rev(tx, r, op=_ruling_put_token("parent"))
        _ruled_at_edge(conn, nid, r, tx.now)
        _rebuild_ruling_order(conn, nid, _parent_list(conn, nid) + [r])
        # the clone's gained parent rides the ADMIN log anchored on the
        # clone's own row (user ruling 2026-12-26)
        tx.admin_ruling(nid, None, anchor_idx=idx)
    for r in move_rulings:
        idx = len(tx.revisions)
        # user ruling 2026-12-26 (pass 2): the BASE token -- every move
        # writes the SAME footprint (the admin row); the reorder face is
        # retired (the departed parent's gapless renumbering re-derives
        # on replay by re-firing the verb).
        _rev(tx, r, op=_op_token("ruling", "move", ""))
        # the admin row (2026-12-20): the OLD parent rides `parent` (the
        # departing side), the new chain `extra` -- replacing the retired
        # note-on-historical_reblades datum (the transfer's lossless
        # shape now lives here). Anchored on the MOVE'S OWN row (user
        # ruling 2026-12-26 -- the uniform-shape fix: the standalone
        # move anchors its admin row on itself; the driver anchor piled
        # every move's row onto one, recoverable only by param order).
        tx.admin_ruling(sid, nid, anchor_idx=idx)
        conn.execute(
            "DELETE FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND dst_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "AND reblade_kind_ordinal = ?",
            (sid, r, ruled_ord))
        _ruled_at_edge(conn, nid, r, tx.now)
        _rebuild_ruling_order(conn, sid, [x for x in _parent_list(conn, sid) if x != r])
        _rebuild_ruling_order(conn, nid, _parent_list(conn, nid) + [r])
    # 3b: the travels (blade UUIDs and their reblades travel intact; the
    # moved blade rows are a derived consequence -- NO rows, ruled
    # 2026-12-02; the post-verb order lives in the snapshot below).
    moved_set = set(moved)
    for bid in moved:
        conn.execute(
            "UPDATE blades SET chain_uuid_ordinal = ?, updated = ? "
            "WHERE blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
            (_main_uuid_ordinal(conn, nid), tx.now, bid),
        )
    # 3c: name-refs from the traveling blades to THE SPLIT'S OWN SUPPLIED
    # INTENTIONS (registry semantics: word-boundary exact, no_autolink
    # excluded, idempotent (src,dst,kind) dedupe) -- the same-request
    # stratum-backlink case; full-registry back-linking stays the pending
    # SYNC option, out of this build.
    if members:
        aliases = [
            {"alias": mname, "id": msid, "space": "intention"}
            for msid, mname, mflag in members if not mflag
        ]
        if aliases:
            for bid in moved:
                exact, _cands = analyze(by_id[bid]["text"], aliases)
                if exact:
                    # disk-only (NO rows -- the autolink consequence,
                    # ruled 2026-12-02; re-derived on replay)
                    mint_name_refs(conn, bid, exact, tx.now,
                                   _kind_ordinal(conn, "name-ref"),
                                   _main_uuid_ordinal)
    _rebuild_order(conn, sid, [b["blade_id"] for b in by_id.values() if b["blade_id"] not in moved_set])
    _rebuild_order(conn, nid, moved)
    # M4 split-travel recording (user ruling 2026-12-25): ONE row per moved
    # blade -- the travel list is the split's ONLY non-derivable datum. This
    # REPLACES the as-is twin firing (tx.snapshot_order([sid, nid])): the
    # source's post-state re-derives on replay (re-fire the verb), and the
    # new chain's order IS the blades[] argument order (travel_rank 1-based).
    tx.record_split_travel(nid, moved)
    # the ruling-order recording (2026-12-20 redesign, revised by user
    # ruling 2026-12-26 pass 2): the move's reorder face is RETIRED --
    # the source's gapless renumbering re-derives on replay by re-firing
    # the verb (NO snapshot). The new chain's gained-parent faces ride
    # the clones' own admin rows; moved rulings land as tail appends.
    return {
        "source": _chain_composite(conn, sid),
        "new": _chain_composite(conn, nid),
        "cloned": clones,
        "moved": move_rulings,
    }


def _h_chain_merge(conn, args, tx):
    survivor = _resolve_chain_ref(conn, args.get("into"))
    dissolved = _resolve_chain_ref(conn, args.get("fold"))
    vid, did = survivor["chain_id"], dissolved["chain_id"]
    if vid == did:
        raise VerbError("validation_failed", "cannot merge a chain into itself")
    # Row set (ruled 2026-12-02, one user-requestable verb = one
    # history_id; supersedes the 2026-12-01 22:21 sub-row set): a single
    # chain_merge mints EXACTLY ONE row -- the driver (subject = the
    # dying chain, op = chain / merge; identity-only since the
    # Phase-3 condensation -- the survivor rides the family row below).
    # The verb is a single
    # logical action (put the fold with the survivor) and the replay unit
    # is the verb, so the record carries it and nothing derived: the
    # travels, the map union (inserts on the survivor, deaths on the
    # fold), the retarget pairs, and the fold's outgoing reblades are all
    # automatic consequences inherent to the verb -- unclaimed, re-derived
    # when the driver is re-fired on replay; the post-merge order is the
    # same (a full automatic append -- merge is TWIN-EXEMPT, user ruling
    # 2026-12-07). The dissolved header is claimed by the driver (it IS
    # the chain_merge).
    tx.set_anchor()
    idx = len(tx.revisions)
    _rev(tx, did, op=_op_token("chain_merge", None, ""))
    # The field sweep's gap-fix (user ruling 2026-12-18, option A): the
    # driver's family row carries the survivor's uuid -- the merge's
    # `into` parameter, whose pre-stamp value-slot carrier died with
    # the 2026-12-07 COMPLETE flip (the stamps themselves are gone with
    # the Phase-3 condensation; the merge is twin-exempt; the
    # ruling-order twin fires only on a relink change).
    # The ROW SET is unchanged -- the driver remains the merge's ONLY
    # history row; the family payload rides historical_chain_merges so
    # replay can re-fire the verb with `into` recovered.
    tx.families[idx] = (vid,)
    vid_ids = [b["blade_id"] for b in _ordered_blades(conn, vid)]
    did_ids = [b["blade_id"] for b in _ordered_blades(conn, did)]
    epithet_deduped = []
    for bid in did_ids:  # appended in the dissolved chain's order
        # (the travel is a derived consequence -- NO rows, ruled 2026-12-02)
        # The DDL UNIQUE attempts each travel ONCE: a folded blade whose
        # epithet collides in the survivor retries with `epithet::blade_id`;
        # the mangled ids flag the response (user ruling 2026-12-28).
        try:
            conn.execute(
                "UPDATE blades SET chain_uuid_ordinal = ?, updated = ? "
                "WHERE blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                (_main_uuid_ordinal(conn, vid), tx.now, bid),
            )
        except sqlite3.IntegrityError:
            ep = conn.execute(
                "SELECT e.epithet AS epithet FROM blades b "
                "LEFT JOIN epithets e ON e.epithet_ordinal = b.blade_epithet_ordinal "
                "WHERE b.blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                (bid,)).fetchone()["epithet"]
            if ep is None:
                raise  # NULL never collides -- a different fault
            mangled = _mangle_epithet(ep, bid)
            conn.execute(
                "UPDATE blades SET chain_uuid_ordinal = ?, blade_epithet_ordinal = ?, updated = ? "
                "WHERE blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                (_main_uuid_ordinal(conn, vid), _epithet_ordinal(conn, mangled),
                 tx.now, bid),
            )
            epithet_deduped.append(bid)
    _rebuild_order(conn, vid, vid_ids + did_ids)
    # intention memberships are unioned into the survivor
    fold_secs = [
        # walk 2 pass B: the ordinal IS the datum (the union
        # INSERT writes it straight into intention_uuid_ordinal)
        (r["intention_uuid_ordinal"], r["intention_name"])
        for r in conn.execute(
            "SELECT m.intention_uuid_ordinal, i.intention_name FROM chain_intention_map m "
            "JOIN intentions i ON i.intention_uuid_ordinal = m.intention_uuid_ordinal "
            "WHERE m.chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) ORDER BY i.intention_name COLLATE NOCASE", (did,)
        )
    ]
    for sec_id, _sname in fold_secs:
        # (the map union is a derived consequence -- NO rows, ruled 2026-12-02)
        conn.execute(
            "INSERT OR IGNORE INTO chain_intention_map (chain_uuid_ordinal, intention_uuid_ordinal) VALUES (?, ?)",
            (_main_uuid_ordinal(conn, vid), sec_id),
        )
    # reblades aimed at the dissolved header are retargeted onto the
    # survivor: the dst change is the death + birth pair the framework
    # already covers (no new op tokens; disk-only -- the driver
    # re-derives it on replay).
    incoming = conn.execute(
        "SELECT s.uuid AS src_uuid, d.uuid AS dst_uuid, r.note, r.created, k.reblade_kind AS kind FROM reblades r "
        "JOIN reblade_kinds k ON k.reblade_kind_ordinal = r.reblade_kind_ordinal "
        "JOIN uuids s ON s.uuid_ordinal = r.src_uuid_ordinal "
        "JOIN uuids d ON d.uuid_ordinal = r.dst_uuid_ordinal "
        "WHERE d.uuid = ?", (did,)).fetchall()
    retargeted = []
    for p in incoming:
        p_ord = _kind_ordinal(conn, p["kind"])
        clash = conn.execute(
            "SELECT 1 FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND dst_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "AND reblade_kind_ordinal = ?",
            (p["src_uuid"], vid, p_ord),
        ).fetchone()
        # (the retarget is a derived consequence -- NO rows, ruled 2026-12-02)
        conn.execute(
            "DELETE FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND dst_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "AND reblade_kind_ordinal = ?",
            (p["src_uuid"], did, p_ord),
        )
        if clash is None:  # (src, survivor, kind) absent: the new link is born
            conn.execute(
                "INSERT INTO reblades (src_uuid_ordinal, dst_uuid_ordinal, reblade_kind_ordinal, "
                "note, created) VALUES (?, ?, ?, ?, ?)",
                (_main_uuid_ordinal(conn, p["src_uuid"]),
                 _main_uuid_ordinal(conn, vid),
                 p_ord, p["note"], p["created"]),
            )
            retargeted.append(
                _pd(p["src_uuid"], vid, p["kind"], p["note"], p["created"])
            )
        # else: clash-dedupe -- the remove half only
    # The ruling relink (ruled 2026-12-03): the fold's live rulings move
    # onto the survivor -- the edge retargets (the fold's outgoing
    # ruled-at edge dies, the survivor's is born) and the slot is
    # appended in the fold's relative order. A (survivor, ruling) pair
    # already present in the survivor's sequence keeps its original
    # position (the duplicate slot is dropped). DISK-ONLY: no rows
    # (ruled 2026-12-02 -- the driver is the merge's only row; the
    # relink re-derives when the driver is re-fired on replay).
    fold_rulings = _parent_list(conn, did)
    vid_list = _parent_list(conn, vid)
    pre_vid = list(vid_list)
    have = set(vid_list)
    ruled_ord = _kind_ordinal(conn, RULED_AT)
    for r in fold_rulings:
        if r in have:
            continue  # the duplicate slot is dropped; the original position keeps
        conn.execute(
            "DELETE FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND dst_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "AND reblade_kind_ordinal = ?",
            (did, r, ruled_ord))
        _ruled_at_edge(conn, vid, r, tx.now)
        vid_list.append(r)
        have.add(r)
    if vid_list != pre_vid:
        _rebuild_ruling_order(conn, vid, vid_list)
    # NO twin rows (2026-12-20 redesign): the relink only ever tail-
    # appends the fold's rulings onto the survivor (duplicate slots drop
    # without renumbering) -- a tail append changes no remaining
    # positions, so the shift gate fires nothing. The relink itself
    # stays disk-only (the driver is the merge's only row; it
    # re-derives on replay).
    # The fold's OUTGOING reblades are RE-SOURCED onto the survivor
    # (user ruling 2026-12-07: "the dissolving chain's outgoing reblades
    # should get re-sourced to the target chain. Otherwise it's not
    # actually a merge" -- the incoming treatment mirrored outward).
    # The ruling relink above already moved the ruled-at family; what
    # remains here is every other kind. Same clash-dedupe as the
    # incoming pass: a (survivor, dst, kind) pair already present keeps
    # the survivor's link (the remove half only). Still DISK-ONLY --
    # NO rows (the one-verb row set is unchanged: the driver alone).
    outgoing = conn.execute(
        "SELECT s.uuid AS src_uuid, d.uuid AS dst_uuid, r.note, r.created, k.reblade_kind AS kind FROM reblades r "
        "JOIN reblade_kinds k ON k.reblade_kind_ordinal = r.reblade_kind_ordinal "
        "JOIN uuids s ON s.uuid_ordinal = r.src_uuid_ordinal "
        "JOIN uuids d ON d.uuid_ordinal = r.dst_uuid_ordinal "
        "WHERE s.uuid = ?", (did,)).fetchall()
    for p in outgoing:
        p_ord = _kind_ordinal(conn, p["kind"])
        clash = conn.execute(
            "SELECT 1 FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND dst_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "AND reblade_kind_ordinal = ?",
            (vid, p["dst_uuid"], p_ord),
        ).fetchone()
        conn.execute(
            "DELETE FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND dst_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "AND reblade_kind_ordinal = ?",
            (did, p["dst_uuid"], p_ord),
        )
        if clash is None:  # (survivor, dst, kind) absent: the new link is born
            conn.execute(
                "INSERT INTO reblades (src_uuid_ordinal, dst_uuid_ordinal, reblade_kind_ordinal, note, created) "
                "VALUES (?, ?, ?, ?, ?)",
                (_main_uuid_ordinal(conn, vid),
                 _main_uuid_ordinal(conn, p["dst_uuid"]),
                 p_ord, p["note"], p["created"]),
            )
            retargeted.append(
                _pd(vid, p["dst_uuid"], p["kind"], p["note"], p["created"]))
        # else: clash-dedupe -- the remove half only
    # the fold's map rows die with the header (cascade; NO rows -- ruled
    # 2026-12-02; the driver claims the dissolved header)
    conn.execute("DELETE FROM chains WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (did,))   # stops resolving
    # the fold's ruling slots die with the header (the relinked rulings'
    # slots now live under the survivor; the deduped ones' drop)
    conn.execute("DELETE FROM ruling_order WHERE parent_uuid_ordinal = "
                 "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (did,))
    tx.deleted.add(did)
    # MERGE TWIN EXEMPT (user ruling 2026-12-07): merge writes NO
    # historical_blade_order rows -- the append is intrinsic behavior and
    # the replay unit is the verb itself (a full automatic append,
    # deterministic from the recorded into/fold parameters), so the
    # survivor's post-merge slot list carries nothing replay needs.
    # (Supersedes the as-is did_ids-conditional snapshot; split's twins
    # stay -- they are the ONLY record of which blades traveled.)
    out = {"survivor": _chain_composite(conn, vid), "retargeted": retargeted}
    if epithet_deduped:
        out["epithet_deduped"] = epithet_deduped
    return out


def _h_blade_insert(conn, args, tx):
    chain = _resolve_chain_ref(conn, args.get("chain"))
    cid = chain["chain_id"]
    text = args.get("text")
    _need_str(text, "text")
    index = _check_index(args.get("index"), "index")
    ordered = _ordered_blades(conn, cid)
    count = len(ordered)
    if index is None:
        index = count
    if index > count:
        raise VerbError(
            "invalid_index",
            f"index {index} out of range: chain {chain['chain_name']!r} has {count} blades (valid 0..{count})",
        )
    bid = new_uuid7()
    # walk 2 pass D: lockstep registration -- the new blade's uuid
    # seats in the registry before the row references it
    bid_ord = _main_uuid_ordinal(conn, bid)
    # the epithet (user ruling 2026-12-28): absent normalization (empty /
    # whitespace-only == None), the register ordinal resolves in-tx
    # (verb-assigned growth), and the DDL UNIQUE attempts the write ONCE --
    # a per-chain collision retries with `epithet::blade_id` and flags
    # the response.
    epithet = _norm_epithet(args.get("epithet"))
    epithet_deduped = False
    epithet_ord = _epithet_ordinal(conn, epithet) if epithet is not None else None
    _ins = ("INSERT INTO blades (blade_uuid_ordinal, chain_uuid_ordinal, blade_body, "
            "blade_epithet_ordinal, created, updated) VALUES (?, ?, ?, ?, ?, ?)")
    try:
        conn.execute(_ins, (bid_ord, _main_uuid_ordinal(conn, cid), text,
                            epithet_ord, tx.now, tx.now))
    except sqlite3.IntegrityError:
        if epithet is None:
            raise  # NULL never collides (SQLite UNIQUE) -- a different fault
        epithet = _mangle_epithet(epithet, bid)
        epithet_ord = _epithet_ordinal(conn, epithet)
        epithet_deduped = True
        conn.execute(_ins, (bid_ord, _main_uuid_ordinal(conn, cid), text,
                            epithet_ord, tx.now, tx.now))
    # Shift gate (visit 5, ruled 2026-12-07): a mid-chain insert shifts
    # existing blades (full live reorder; the RECORDING rides
    # historical_blade_inserts -- user ruling 2026-12-26, the as-is twin
    # retired for the insert); a tail append (index == count) changes no
    # order -- plain INSERT at pos=count, ZERO recording rows ("a write
    # that changes no order writes nothing").
    reordered = index < count
    idx = len(tx.revisions)
    # phase 4 (ruled 2026-12-24): the token carries the shift-gate
    # aggregate -- the qualifier IS the twin-firing footprint.
    _rev(tx, bid, op=_op_token("blade_insert", None,
                               "reordered" if reordered else "simple"))
    # walk 1 pass 2: the body rides historical_freeform as a verb-aware
    # ordinal (the reblade pass's note_ordinal precedent)
    tx.families[idx] = (cid, bid, _freeform_ordinal(conn, text),
                        _hist_epithet_ordinal(conn, epithet)
                        if epithet is not None else None)
    ids = [b["blade_id"] for b in ordered]
    if reordered:
        ids.insert(index, bid)
        _rebuild_order(conn, cid, ids)
    else:
        conn.execute(
            "INSERT INTO blade_order (chain_uuid_ordinal, blade_uuid_ordinal, blade_pos) VALUES (?, ?, ?)",
            (_main_uuid_ordinal(conn, cid), bid_ord, count),
        )
    conn.execute("UPDATE chains SET updated = ? WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (tx.now, cid))
    _, minted, candidates = _autolink(conn, tx, bid, text)
    if reordered:
        # mid-chain insert (user ruling 2026-12-26): the insert position
        # argument rides historical_blade_inserts (ONE row, anchor-tagged);
        # the as-is twin snapshot is RETIRED for the insert -- the shift
        # cascade re-derives on replay by re-firing the verb. A tail
        # append changes no order -> writes nothing here either.
        tx.record_blade_insert(index)
    # The host-side `rulings` array (ruled 2026-12-03, §4.2): the
    # ride-alongs FOLLOW the blade's primary row (array order); the
    # default block anchor (the primary) tags the host's ride-along
    # admin rows (the gained-parent faces; user ruling 2026-12-26).
    out = {
        "blade": {"blade_id": bid, "pos": index,
                  "text": _blade_text_payload(text, epithet), "chain_id": cid},
        "minted": minted,
        "candidates": candidates,
    }
    if epithet_deduped:
        out["epithet_deduped"] = True
    if args.get("rulings") is not None:
        out["rulings"] = _host_rulings(conn, tx, bid, args["rulings"])
    return out


def _h_blade_edit(conn, args, tx):
    bid = args.get("blade_id")
    if not isinstance(bid, str) or not bid:
        raise VerbError("validation_failed", "blade_id is required")
    row = conn.execute("SELECT b.*, u.uuid AS chain_id, e.epithet AS epithet FROM blades b JOIN uuids u ON u.uuid_ordinal = b.chain_uuid_ordinal LEFT JOIN epithets e ON e.epithet_ordinal = b.blade_epithet_ordinal WHERE b.blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (bid,)).fetchone()
    if row is None:
        raise VerbError("not_found", f"blade {bid} not found")
    text = args.get("text")
    _need_str(text, "text")
    cid = row["chain_id"]
    # the epithet (user ruling 2026-12-28): a supplied epithet is a CONTENT
    # change (the rename's natural home); an empty/whitespace-only supply
    # CLEARS it (absent == the NULL ordinal); an omitted parameter leaves
    # it unchanged. Case-sensitive comparison -- the register's BINARY keys.
    if "epithet" in args:
        new_epithet = _norm_epithet(args.get("epithet"))
    else:
        new_epithet = row["epithet"]
    epithet_changed = new_epithet != row["epithet"]
    # Reconciliation (SPEC 1.6): outgoing name-refs recomputed from scratch.
    old_dsts = [
        r["dst_uuid"]
        for r in conn.execute(
            "SELECT d.uuid AS dst_uuid FROM reblades r "
            "JOIN uuids d ON d.uuid_ordinal = r.dst_uuid_ordinal "
            "WHERE r.src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "AND r.reblade_kind_ordinal = ?",
            (bid, _kind_ordinal(conn, "name-ref")),
        )
    ]
    expected, minted, candidates = _autolink(conn, tx, bid, text)
    deleted = [
        {"src": bid, "dst": d, "kind": "name-ref"}
        for d in old_dsts
        if d not in expected
    ]
    for p in deleted:
        # (the stale-ref deletion is an autolink consequence -- NO rows,
        # ruled 2026-12-02; the write still claims its one primary below)
        conn.execute(
            "DELETE FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND dst_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "AND reblade_kind_ordinal = ?",
            (p["src"], p["dst"], _kind_ordinal(conn, "name-ref")),
        )
    # Timestamp guard (2026-12-01, the CHANGEREQ wart): the UPDATE runs
    # only when the text or the epithet actually differs (user ruling
    # 2026-12-28: an epithet change is a CONTENT change; a stale-ref
    # deletion still counts as a change); text AND epithet identical
    # with no stale refs is a ZERO-EVENT write -- nothing updates,
    # nothing mints (a successful write modifying no in-scope row). The
    # header `updated` sidekick rides only on that actual change.
    text_changed = row["blade_body"] != text
    epithet_deduped = False
    if text_changed or epithet_changed or deleted:
        # the DDL UNIQUE attempts the write ONCE: a rename onto a
        # colliding per-chain epithet retries with `epithet::blade_id`
        # and flags the response (user ruling 2026-12-28).
        epithet_ord = (_epithet_ordinal(conn, new_epithet)
                       if new_epithet is not None else None)
        _upd = ("UPDATE blades SET blade_body = ?, blade_epithet_ordinal = ?, updated = ? "
                "WHERE blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)")
        try:
            conn.execute(_upd, (text, epithet_ord, tx.now, bid))
        except sqlite3.IntegrityError:
            if new_epithet is None:
                raise  # NULL never collides -- a different fault
            new_epithet = _mangle_epithet(new_epithet, bid)
            epithet_ord = _epithet_ordinal(conn, new_epithet)
            epithet_deduped = True
            conn.execute(_upd, (text, epithet_ord, tx.now, bid))
        idx = len(tx.revisions)
        if text_changed or epithet_changed:
            _rev(tx, bid)   # the primary
        else:
            # a state-changing edit with identical text AND epithet
            # (stale-ref reconciliation only): the row was modified -> the
            # verb still claims its ONE history_id (ruled 2026-12-02;
            # identity-only since the Phase-3 condensation -- op + subject)
            tx.revisions.append((tx.op, bid))
        # family row (visit 5, ruled 2026-12-07): edit ALWAYS mints a
        # history row + a family row -- "nothing changes except text
        # value". No order axis: the base `blade / edit` token stands
        # (phase 4 retired the flag column; an edit never twins).
        # walk 1 pass 2: the body rides historical_freeform.
        tx.families[idx] = (cid, bid, _freeform_ordinal(conn, text),
                            _hist_epithet_ordinal(conn, new_epithet)
                            if new_epithet is not None else None)
        conn.execute(
            "UPDATE chains SET updated = ? WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (tx.now, cid))
    pos = conn.execute(
        "SELECT blade_pos FROM blade_order WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
        "AND blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (cid, bid)
    ).fetchone()["blade_pos"]
    out = {
        "blade": {"blade_id": bid, "pos": pos,
                  "text": _blade_text_payload(text, new_epithet), "chain_id": cid},
        "minted": minted,
        "deleted": deleted,
        "candidates": candidates,
    }
    if epithet_deduped:
        out["epithet_deduped"] = True
    return out


def _h_blade_move(conn, args, tx):
    bid = args.get("blade_id")
    if not isinstance(bid, str) or not bid:
        raise VerbError("validation_failed", "blade_id is required")
    row = conn.execute("SELECT b.*, u.uuid AS chain_id, e.epithet AS epithet FROM blades b JOIN uuids u ON u.uuid_ordinal = b.chain_uuid_ordinal LEFT JOIN epithets e ON e.epithet_ordinal = b.blade_epithet_ordinal WHERE b.blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (bid,)).fetchone()
    if row is None:
        raise VerbError("not_found", f"blade {bid} not found")
    src_cid = row["chain_id"]
    # the epithet (user ruling 2026-12-28): a cross-chain travel can
    # collide with a destination-chain label; stored_epithet tracks the
    # post-dedupe value for the response.
    stored_epithet = row["epithet"]
    epithet_deduped = False
    to = args.get("to_chain")
    if to is None:
        dst_cid = src_cid
    else:
        dst_cid = _resolve_chain_ref(conn, to)["chain_id"]
    index = _check_index(args.get("index"), "index")
    if dst_cid == src_cid:
        limit = len([b for b in _ordered_blades(conn, src_cid) if b["blade_id"] != bid])
    else:
        limit = len(_ordered_blades(conn, dst_cid))
    if index is None:
        index = limit
    if index > limit:
        raise VerbError(
            "invalid_index",
            f"index {index} out of range: destination has {limit} blades after removal (valid 0..{limit})",
        )
    pre_src = [b["blade_id"] for b in _ordered_blades(conn, src_cid)]
    if dst_cid == src_cid and index == pre_src.index(bid):
        # true no-op (2026-12-01 ruling): the blade is already at its
        # destination -- the normalized index already encodes the
        # omitted index as end -- so the disk has not changed and there
        # is literally nothing to record: zero events, no order churn,
        # no timestamp bumps. The zero-event shape of the no-op
        # chain_put / identical-text blade_edit: the write_id stays
        # minted-but-unrecorded and is returned by _run_write.
        return {"blade": {"blade_id": bid, "pos": index,
                          "text": _blade_text_payload(row["blade_body"],
                                                      stored_epithet),
                          "chain_id": dst_cid}}
    if dst_cid != src_cid:
        # the DDL UNIQUE attempts the travel ONCE: a collision with a
        # destination-chain epithet retries with `epithet::blade_id` and
        # flags the response (user ruling 2026-12-28).
        try:
            conn.execute(
                "UPDATE blades SET chain_uuid_ordinal = ?, updated = ? "
                "WHERE blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                (_main_uuid_ordinal(conn, dst_cid), tx.now, bid),
            )
        except sqlite3.IntegrityError:
            if stored_epithet is None:
                raise  # NULL never collides -- a different fault
            mangled = _mangle_epithet(stored_epithet, bid)
            conn.execute(
                "UPDATE blades SET chain_uuid_ordinal = ?, blade_epithet_ordinal = ?, updated = ? "
                "WHERE blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                (_main_uuid_ordinal(conn, dst_cid), _epithet_ordinal(conn, mangled),
                 tx.now, bid),
            )
            stored_epithet = mangled
            epithet_deduped = True
        # the travel: the blade row claims the move (identity-only:
        # op + subject). User ruling 2026-12-26: the BASE token --
        # every move writes the SAME footprint (ONE
        # historical_blade_moves row), so the qualified pair is dead
        # under the shape rule.
        _rev(tx, bid, op=_op_token("blade_move", None, ""))
        src_ids = [b["blade_id"] for b in _ordered_blades(conn, src_cid)]
        dst_ids = [b["blade_id"] for b in _ordered_blades(conn, dst_cid)]
        conn.execute("UPDATE chains SET updated = ? WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (tx.now, src_cid))
        # Shift gate (visit 5, ruled 2026-12-07) -- LIVE side only now
        # (user ruling 2026-12-26: the twin is retired, the recording
        # rides historical_blade_moves): the source shifts only when
        # the blade departs from NOT its tail (the remaining blades
        # stay gapless -- a targeted delete); the destination shifts
        # only when the landing is NOT its tail (a plain INSERT at
        # pos=index).
        src_shift = bid != pre_src[-1]
        if src_shift:
            _rebuild_order(conn, src_cid, src_ids)
        else:
            conn.execute(
                "DELETE FROM blade_order WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
                "AND blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                (src_cid, bid),
            )
        dst_shift = index < len(dst_ids)
        if dst_shift:
            dst_ids.insert(index, bid)
            _rebuild_order(conn, dst_cid, dst_ids)
        else:
            conn.execute(
                "INSERT INTO blade_order (chain_uuid_ordinal, blade_uuid_ordinal, blade_pos) VALUES (?, ?, ?)",
                (_main_uuid_ordinal(conn, dst_cid), _main_uuid_ordinal(conn, bid), index),
            )
        conn.execute("UPDATE chains SET updated = ? WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (tx.now, dst_cid))
        # user ruling 2026-12-26: the move leaves historical_blades
        # entirely (no family row -- the text stands in the blade's own
        # insert/edit rows) and the twin is RETIRED; the landing rides
        # ONE historical_blade_moves row (dst chain + the resolved
        # index -- `index` is already resolved above, omitted = tail).
        tx.record_blade_move(dst_cid, index)
    else:
        # same-chain reposition: no `chain_id` change, but the move
        # still claims the blade row (identity-only: op + subject).
        # User ruling 2026-12-26: the BASE token -- every move writes
        # the SAME footprint (ONE historical_blade_moves row).
        tx.revisions.append((_op_token("blade_move", None, ""), bid))
        dst_ids = [b for b in pre_src if b != bid]
        dst_ids.insert(index, bid)
        _rebuild_order(conn, dst_cid, dst_ids)
        conn.execute("UPDATE chains SET updated = ? WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (tx.now, dst_cid))
        # the landing rides ONE historical_blade_moves row (dst chain +
        # the resolved index); no family row, no twin.
        tx.record_blade_move(dst_cid, index)
    out = {"blade": {"blade_id": bid, "pos": index,
                     "text": _blade_text_payload(row["blade_body"], stored_epithet),
                     "chain_id": dst_cid}}
    if epithet_deduped:
        out["epithet_deduped"] = True
    return out


def _h_blade_delete(conn, args, tx):
    """blade_delete: the CLAIMED ROW ALONE (ruling 2026-12-01 18:11,
    "cascades ride on the verb"; user ruling 2026-12-26: delete records
    NOTHING beyond it -- no family row, no twin). The replay contract
    is fully carried by the identity row (subject = the blade) + the
    verb's mechanics: the chain resolves from the blade, the gapless
    shift re-derives, the cascade rides the verb. The base token
    `blade / delete` never varies its footprint. The cascade-deleted
    OUTGOING reblades are modified-but-unclaimed: re-derived on replay
    from verb + subject + state (rewinds cut at write_id boundaries).
    The cascade DELETE runs as before; incoming reblades are preserved
    and reported, no rows."""
    bid = args.get("blade_id")
    if not isinstance(bid, str) or not bid:
        raise VerbError("validation_failed", "blade_id is required")
    row = conn.execute("SELECT b.*, u.uuid AS chain_id, e.epithet AS epithet FROM blades b JOIN uuids u ON u.uuid_ordinal = b.chain_uuid_ordinal LEFT JOIN epithets e ON e.epithet_ordinal = b.blade_epithet_ordinal WHERE b.blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (bid,)).fetchone()
    if row is None:
        raise VerbError("not_found", f"blade {bid} not found")
    cid = row["chain_id"]
    incoming = conn.execute(
        "SELECT s.uuid AS src_uuid, d.uuid AS dst_uuid, r.note, r.created, k.reblade_kind AS kind FROM reblades r "
        "JOIN reblade_kinds k ON k.reblade_kind_ordinal = r.reblade_kind_ordinal "
        "JOIN uuids s ON s.uuid_ordinal = r.src_uuid_ordinal "
        "JOIN uuids d ON d.uuid_ordinal = r.dst_uuid_ordinal "
        "WHERE d.uuid = ?", (bid,)).fetchall()
    # Shift gate (visit 5, ruled 2026-12-07): a TAIL delete leaves the
    # remaining blades gapless (a targeted delete); a mid-chain delete
    # shifts the tail up (full reorder). The gate is LIVE-side only now
    # (user ruling 2026-12-26): delete records NOTHING beyond its
    # claimed row -- no twin fires on either leg, the shift re-derives
    # on replay.
    pos_row = conn.execute(
        "SELECT blade_pos FROM blade_order WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
        "AND blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
        (cid, bid)).fetchone()
    at_tail = (pos_row is not None
               and pos_row["blade_pos"] == len(_ordered_blades(conn, cid)) - 1)
    reordered = not at_tail
    # The ruling cascade (one of the EXACTLY three delete-verb triggers,
    # ruled 2026-12-03): the blade dies as a parent; child rulings left
    # with zero live parents die with it (inherent, unclaimed). Runs
    # BEFORE the outgoing reblades (the ruled-at edges) are gone.
    killed_rulings = _ruling_cascade(conn, [bid])
    conn.execute("DELETE FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (bid,))  # outgoing
    conn.execute("DELETE FROM blades WHERE blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (bid,))
    # user ruling 2026-12-26: the BASE token -- delete's footprint
    # never varies (no family row, no twin; the phase-4 qualified pair
    # is dead under the shape rule).
    _rev(tx, bid, op=_op_token("blade_delete", None, ""))
    remaining = [b["blade_id"] for b in _ordered_blades(conn, cid)]
    if reordered:
        _rebuild_order(conn, cid, remaining)
    else:
        conn.execute(
            "DELETE FROM blade_order WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "AND blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
            (cid, bid),
        )
    conn.execute("UPDATE chains SET updated = ? WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (tx.now, cid))
    tx.deleted.add(bid)
    # user ruling 2026-12-26: NO twin fires for delete (mid-chain or
    # tail) -- the claimed row is delete's entire recording.
    return {"incoming": [_reblade_dict(r) for r in incoming],
            "killed_rulings": killed_rulings}


def _check_kind(conn, kind):
    if not isinstance(kind, str) or conn.execute(
        "SELECT 1 FROM reblade_kinds WHERE reblade_kind = ?", (kind,)
    ).fetchone() is None:
        known = [r["reblade_kind"] for r in conn.execute(
            "SELECT reblade_kind FROM reblade_kinds ORDER BY reblade_kind")]
        raise VerbError("validation_failed", f"unknown reblade kind {kind!r} (known: {known})")


# The kind-ordinal resolution (normalization step 2, user ruling
# 2026-12-18): reblades carries the register's ORDINAL, not the value.
# Per-VAMBRACE cache {main db path: {value: ordinal}} -- the register
# grows only at acquire (frozen per vambrace thereafter: no user-facing
# register writes exist), so a lazily-built entry is valid for the
# process lifetime; a future register-write path MUST invalidate it.
# Miss raises (fail-closed net -- the validation layer already rejects
# unknown kinds). The READ direction needs no cache: render sites JOIN
# the register and alias the value back (the user-approved shape).
_KIND_CACHE = {}


def _kind_ordinal(conn, value):
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    cache = _KIND_CACHE.setdefault(path, {})
    ordinal = cache.get(value)
    if ordinal is None:
        row = conn.execute(
            "SELECT reblade_kind_ordinal FROM reblade_kinds "
            "WHERE reblade_kind = ?", (value,)).fetchone()
        if row is None:
            raise VerbError("validation_failed", f"unknown reblade kind {value!r}")
        ordinal = row["reblade_kind_ordinal"]
        cache[value] = ordinal
    return ordinal


# The open-item state resolver (normalization pass 1, user rulings
# 2026-12-19): same per-vambrace cache shape as _kind_ordinal, bound to
# ITS OWN register -- the resolver discipline (user: the cache function
# "must not be used generically for all ordinals. We'll have more
# ordinals later as we normalize content"): register-specific resolvers
# only, no generic funnel.
_OI_STATE_CACHE = {}


def _open_item_state_ordinal(conn, value):
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    cache = _OI_STATE_CACHE.setdefault(path, {})
    ordinal = cache.get(value)
    if ordinal is None:
        row = conn.execute(
            "SELECT open_item_state_ordinal FROM open_item_states "
            "WHERE open_item_state = ?", (value,)).fetchone()
        if row is None:
            raise VerbError("validation_failed", f"unknown open item state {value!r}")
        ordinal = row["open_item_state_ordinal"]
        cache[value] = ordinal
    return ordinal


# The ruling-state resolver (normalization pass 2, user rulings
# 2026-12-19): same per-vambrace cache shape, bound to ITS OWN register
# -- the resolver discipline: register-specific resolvers only, no
# generic funnel.
_RULING_STATE_CACHE = {}


def _ruling_state_ordinal(conn, value):
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    cache = _RULING_STATE_CACHE.setdefault(path, {})
    ordinal = cache.get(value)
    if ordinal is None:
        row = conn.execute(
            "SELECT ruling_state_ordinal FROM ruling_states "
            "WHERE ruling_state = ?", (value,)).fetchone()
        if row is None:
            raise VerbError("validation_failed", f"unknown ruling state {value!r}")
        ordinal = row["ruling_state_ordinal"]
        cache[value] = ordinal
    return ordinal


# The freeform resolver (content-normalization walk 1, pass 1, ruled
# 2026-12-19): VERB-AWARE registration -- unlike the static lookups
# above, this register carries NO seeds; the verb REGISTERS the value
# on demand inside the spanning tx, and the per-vambrace cache makes
# repeat registrations free within the process. Register-specific (the
# resolver discipline: no generic funnel). Targets the SIDECAR (hist.*).
# PK0 lives at the call sites (a CLEARED value mints ordinal 0 directly;
# an ABSENT one is NULL -- neither touches the register).
#
# STORAGE-CLASS PRESERVATION (the approved solution report,
# user-ratified 2026-12-19): the register is a STRICT table with an ANY
# column -- values store AS-IS (no affinity conversion), and the
# registration/lookup pair is typeof()-gated so INTEGER 5, REAL 5.0 and
# TEXT '5' resolve as DISTINCT rows. The value is bound in its ORIGINAL
# Python type (converting to str before binding would defeat the design).
# The cache key is TYPE-AWARE: a plain {value: ordinal} dict collides 5
# with 5.0 (5 == 5.0, equal hashes), so the key is (typeof-class, value).
_FREEFORM_CACHE = {}

_TYPEOF_NAMES = {int: "integer", float: "real", str: "text", bytes: "blob"}


def _freeform_ordinal(conn, value):
    if not _hist_attached(conn):
        return None  # bare unit-level conn: no family row mints anyway
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    cache = _FREEFORM_CACHE.setdefault(path, {})
    key = (_TYPEOF_NAMES[type(value)], value)
    ordinal = cache.get(key)
    if ordinal is None:
        conn.execute(
            "INSERT INTO hist.historical_freeform (freeform_value) VALUES (?1) "
            "ON CONFLICT(typeof(freeform_value), freeform_value) DO NOTHING",
            (value,))
        ordinal = conn.execute(
            "SELECT freeform_ordinal FROM hist.historical_freeform "
            "WHERE typeof(freeform_value) = typeof(?1) AND freeform_value = ?1",
            (value,)).fetchone()["freeform_ordinal"]
        cache[key] = ordinal
    return ordinal


# The HISTORY-db uuid resolver (content-normalization walk 1, pass 1;
# the uuid leg of walk 2 builds on it): same verb-aware shape as
# _freeform_ordinal -- on-demand registration (INSERT OR IGNORE +
# lookup; the lookup finds existing registrations, so assignments stay
# consistent). Renamed _uuid_ordinal -> _history_uuid_ordinal (user
# ruling 2026-12-19, walk 2 op 2: the pair mirrors the db aliases --
# main / hist). Register-specific; targets the SIDECAR (hist.*).
_HISTORY_UUID_CACHE = {}


def _history_uuid_ordinal(conn, value):
    if not _hist_attached(conn):
        return None  # bare unit-level conn: no family row mints anyway
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    cache = _HISTORY_UUID_CACHE.setdefault(path, {})
    ordinal = cache.get(value)
    if ordinal is None:
        conn.execute(
            "INSERT OR IGNORE INTO hist.historical_uuids (uuid) VALUES (?)",
            (value,))
        ordinal = conn.execute(
            "SELECT uuid_ordinal FROM hist.historical_uuids "
            "WHERE uuid = ?", (value,)).fetchone()["uuid_ordinal"]
        cache[value] = ordinal
    return ordinal


# The MAIN-db uuid resolver (walk 2 op 2): the pair with
# _history_uuid_ordinal mirrors the db aliases (main / hist -- user
# ruling 2026-12-19). Same verb-aware shape: on-demand registration
# (INSERT OR IGNORE + lookup), per-vambrace cache, targeting the main
# db's `uuids` registry.
_MAIN_UUID_CACHE = {}


def _main_uuid_ordinal(conn, value):
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    cache = _MAIN_UUID_CACHE.setdefault(path, {})
    ordinal = cache.get(value)
    if ordinal is None:
        conn.execute("INSERT OR IGNORE INTO uuids (uuid) VALUES (?)", (value,))
        ordinal = conn.execute(
            "SELECT uuid_ordinal FROM uuids WHERE uuid = ?",
            (value,)).fetchone()["uuid_ordinal"]
        cache[value] = ordinal
    return ordinal


# The MAIN-db epithet resolver (user ruling 2026-12-28): the pair with
# _hist_epithet_ordinal mirrors the db aliases (main / hist). VERB-ASSIGNED
# GROWTH (the _main_uuid_ordinal shape, NOT a seeded register): the resolver
# REGISTERS the value on demand inside the spanning tx and looks it up --
# per-vambrace cache, register-specific (the resolver discipline: no
# generic funnel). CASE-SENSITIVE: the register keys on exact text (BINARY
# -- "Name" and "name" are distinct entries; Python str equality is
# case-sensitive, so the cache key inherits it).
_EPITHET_CACHE = {}


def _epithet_ordinal(conn, value):
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    cache = _EPITHET_CACHE.setdefault(path, {})
    ordinal = cache.get(value)
    if ordinal is None:
        conn.execute("INSERT OR IGNORE INTO epithets (epithet) VALUES (?)", (value,))
        ordinal = conn.execute(
            "SELECT epithet_ordinal FROM epithets WHERE epithet = ?",
            (value,)).fetchone()["epithet_ordinal"]
        cache[value] = ordinal
    return ordinal


# The SIDECAR epithet resolver: the twin of _epithet_ordinal for the
# history db's historical_epithets register -- verb-aware registration
# (the _history_uuid_ordinal shape), NEVER cross-file (the two uuid
# registries' independence lesson applies to every register pair).
_HIST_EPITHET_CACHE = {}


def _hist_epithet_ordinal(conn, value):
    if not _hist_attached(conn):
        return None  # bare unit-level conn: no family row mints anyway
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    cache = _HIST_EPITHET_CACHE.setdefault(path, {})
    ordinal = cache.get(value)
    if ordinal is None:
        conn.execute(
            "INSERT OR IGNORE INTO hist.historical_epithets (epithet) VALUES (?)",
            (value,))
        ordinal = conn.execute(
            "SELECT epithet_ordinal FROM hist.historical_epithets "
            "WHERE epithet = ?", (value,)).fetchone()["epithet_ordinal"]
        cache[value] = ordinal
    return ordinal


# The op-token resolver (walk 2 pass H, user rulings 2026-12-19): stage 2
# of the two-stage op-token ruling -- history.op records the register
# ORDINAL of the event's op token. Register-specific (the resolver
# discipline: no generic funnel). The register is SEEDED at sidecar
# bootstrap and FROZEN per vambrace -- the vocabulary is CLOSED
# (2026-12-01 ruling), so unlike the value registers' validation_failed
# a miss is a CODE BUG and RAISES fail-closed; there is NO verb-aware
# registration here. The token STRING remains the vocabulary source:
# _OP_TOKENS / _OP_CLASSES stay.
# The op-qualifier rulings (2026-12-24): phase 1 gave tokens a THIRD
# component -- `class / action / qualifier`; phase 2 made the
# vocabulary UNIFORM -- every token is three-component, every op passes
# all three parameters explicitly (the base form carries an EMPTY
# qualifier: explicit, never assumed), and the resolver is THREE-ONLY
# (two-component tokens are form errors). Rendering appends
# ` / qualifier` when non-empty, so base tokens render exactly as
# before. The closed-vocabulary guard is UNCHANGED: seeded rows only,
# a miss is still a code bug.
_OP_CACHE = {}


def _op_id(conn, token):
    if not _hist_attached(conn):
        return None  # bare unit-level conn: no history row mints anyway
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    cache = _OP_CACHE.setdefault(path, {})
    ordinal = cache.get(token)
    if ordinal is None:
        parts = token.split(" / ")
        # phase 2 (ruled 2026-12-24): THREE-ONLY -- every op passes all
        # three parameters; the base form carries an EMPTY qualifier, so
        # parts[2] may be ''; class and action are never empty.
        # Two-component tokens are FORM ERRORS.
        if len(parts) != 3 or not parts[0] or not parts[1]:
            raise RuntimeError(
                f"op token {token!r} is not `class / action / qualifier` "
                "form (three-only, phase 2) -- tokens are minted by "
                "_op_token")
        cls, action, qualifier = parts
        row = conn.execute(
            "SELECT op_id FROM hist.historical_ops "
            "WHERE op_class = ? AND op_action = ? AND op_qualifier = ?",
            (cls, action, qualifier)).fetchone()
        if row is None:
            raise RuntimeError(
                f"op token {token!r} is absent from the historical_ops "
                "register -- the vocabulary is CLOSED (2026-12-01 ruling); "
                "an unknown token is a code bug")
        ordinal = row["op_id"]
        cache[token] = ordinal
    return ordinal


def _register_write_id(conn, write_id):
    """Lockstep birth registration (walk 2 op 2): the request's uuid
    into BOTH registries (main always; sidecar when attached -- the
    bare-conn guard lives in _history_uuid_ordinal), same spanning tx.
    Op 2 seats the registry: every write_id exists there before any row
    references it (columns still store the TEXT uuid until op 3).
    Returns (main_ordinal, history_ordinal) for the callers that need
    them (op 3+)."""
    main_ord = _main_uuid_ordinal(conn, write_id)
    hist_ord = None
    if _hist_attached(conn):
        hist_ord = _history_uuid_ordinal(conn, write_id)
    return main_ord, hist_ord


def _h_reblade_put(conn, args, tx):
    src, dst = args.get("src"), args.get("dst")
    kind, note = args.get("kind"), args.get("note")
    # The reblade closure (ruled 2026-12-03): ruled-at edges live in the
    # ruling verb family plus the structural verbs, never the public
    # reblade surface -- reject + deflect (protected_kind). The guard
    # sits at the public verb dispatch, so a batch op of this kind fails
    # the batch (rollback + deflection) exactly like any other op
    # failure; it stands regardless of the kind register (stale or
    # hand-rolled calls). The ruling handlers' internal edge path is
    # server-side SQL in their own spanning txs, unaffected.
    if kind == RULED_AT:
        raise VerbError(
            "protected_kind",
            "kind 'ruled-at' is protected: ruling parentage lives in the "
            "ruling verb family (put / move / detach / delete) and the "
            "structural verbs, not the public reblade surface")
    for label, v in (("src", src), ("dst", dst)):
        if not isinstance(v, str) or not v:
            raise VerbError("validation_failed", f"{label} is required (uuid)")
    _check_kind(conn, kind)
    ord_kind = _kind_ordinal(conn, kind)
    if note is not None and not isinstance(note, str):
        raise VerbError("validation_failed", "note must be a string")
    if _resolve_endpoint(conn, src) is None:
        raise VerbError("unresolvable_endpoint", f"src {src} does not resolve in any entity space")
    if _resolve_endpoint(conn, dst) is None:
        raise VerbError("unresolvable_endpoint", f"dst {dst} does not resolve in any entity space")
    existing = conn.execute(
        "SELECT s.uuid AS src_uuid, d.uuid AS dst_uuid, r.note, r.created, k.reblade_kind AS kind FROM reblades r "
        "JOIN reblade_kinds k ON k.reblade_kind_ordinal = r.reblade_kind_ordinal "
        "JOIN uuids s ON s.uuid_ordinal = r.src_uuid_ordinal "
        "JOIN uuids d ON d.uuid_ordinal = r.dst_uuid_ordinal "
        "WHERE s.uuid = ? AND d.uuid = ? "
        "AND r.reblade_kind_ordinal = ?",
        (src, dst, ord_kind),
    ).fetchone()
    if existing is not None:
        # put semantics (user ruling 2026-12-09): create-or-UPDATE -- the
        # note is presence-masked (open_item's shape): absent = unchanged,
        # explicit null = clear, string = set. The endpoints and kind are
        # never changed (remove the edge and re-add to change them). A
        # note change MODIFIES the live row -> the full bijection claims
        # exactly ONE history row (identity-only: op + subject) + the
        # family row's POST-IMAGE (ruled 2026-12-09: the new value is
        # in-hand on the write -- unlike delete, nothing is cached from
        # the live). An identical re-put is a true no-op (zero rows,
        # the S27b shape).
        if "note" in args:
            new_note = args["note"]
            if new_note != existing["note"]:
                conn.execute(
                    "UPDATE reblades SET note = ? "
                    "WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
                    "AND dst_uuid_ordinal = "
                    "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
                    "AND reblade_kind_ordinal = ?",
                    (new_note, src, dst, ord_kind))
                idx = len(tx.revisions)
                tx.revisions.append((tx.op, src))
                # walk 1 pass 1: the POST-IMAGE note rides the freeform
                # register -- PK0 (a clear mints ordinal 0; the register
                # holds only real values >= 1).
                tx.families[idx] = (ord_kind, dst,
                                    _freeform_ordinal(conn, new_note)
                                    if new_note is not None else 0)
                existing = conn.execute(
                    "SELECT s.uuid AS src_uuid, d.uuid AS dst_uuid, r.note, r.created, k.reblade_kind AS kind FROM reblades r "
                    "JOIN reblade_kinds k ON k.reblade_kind_ordinal = r.reblade_kind_ordinal "
                    "JOIN uuids s ON s.uuid_ordinal = r.src_uuid_ordinal "
                    "JOIN uuids d ON d.uuid_ordinal = r.dst_uuid_ordinal "
                    "WHERE s.uuid = ? AND d.uuid = ? "
                    "AND r.reblade_kind_ordinal = ?",
                    (src, dst, ord_kind),
                ).fetchone()
        return {"reblade": _reblade_dict(existing)}
    conn.execute(
        "INSERT INTO reblades (src_uuid_ordinal, dst_uuid_ordinal, reblade_kind_ordinal, note, created) "
        "VALUES (?, ?, ?, ?, ?)",
        (_main_uuid_ordinal(conn, src), _main_uuid_ordinal(conn, dst),
        ord_kind, note, tx.now),
    )
    idx = len(tx.revisions)
    _rev(tx, src)
    # the family row (visit 6): the kind ORDINAL (normalization step 2)
    # + dst + the note (the reclaimed loss); the subject (src) rides the
    # anchor, never repeated. Walk 1 pass 1: the note text rides
    # historical_freeform as a verb-aware ORDINAL (absent = NULL).
    tx.families[idx] = (ord_kind, dst,
                        _freeform_ordinal(conn, note) if note is not None else None)
    return {"reblade": _pd(src, dst, kind, note, tx.now)}


def _h_reblade_delete(conn, args, tx):
    src, dst, kind = args.get("src"), args.get("dst"), args.get("kind")
    # The reblade closure (ruled 2026-12-03): the public surface never touches
    # ruled-at edges -- reject + deflect (protected_kind), as on reblade_put.
    if kind == RULED_AT:
        raise VerbError(
            "protected_kind",
            "kind 'ruled-at' is protected: ruling parentage lives in the "
            "ruling verb family (put / move / detach / delete) and the "
            "structural verbs, not the public reblade surface")
    for label, v in (("src", src), ("dst", dst)):
        if not isinstance(v, str) or not v:
            raise VerbError("validation_failed", f"{label} is required (uuid)")
    _check_kind(conn, kind)
    ord_kind = _kind_ordinal(conn, kind)
    row = conn.execute(
        "SELECT s.uuid AS src_uuid, d.uuid AS dst_uuid, r.note, r.created, k.reblade_kind AS kind FROM reblades r "
        "JOIN reblade_kinds k ON k.reblade_kind_ordinal = r.reblade_kind_ordinal "
        "JOIN uuids s ON s.uuid_ordinal = r.src_uuid_ordinal "
        "JOIN uuids d ON d.uuid_ordinal = r.dst_uuid_ordinal "
        "WHERE s.uuid = ? AND d.uuid = ? "
        "AND r.reblade_kind_ordinal = ?",
        (src, dst, ord_kind),
    ).fetchone()
    if row is None:
        raise VerbError("not_found", f"reblade ({src}, {dst}, {kind}) not found")
    conn.execute(
        "DELETE FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND dst_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
        "AND reblade_kind_ordinal = ?",
        (src, dst, ord_kind),
    )
    idx = len(tx.revisions)
    _rev(tx, src)
    # the family row (visit 6): the dead edge's kind ORDINAL (the
    # normalization step 2) + dst complete the triple for replay's
    # re-fire; the note is NULL (ruled 2026-12-09 -- replay doesn't
    # care, and caching the live note onto an otherwise straightforward
    # delete would make it care)
    tx.families[idx] = (ord_kind, dst, None)
    return {"reblade": _reblade_dict(row)}


_BATCH_OPS = (
    "chain_put", "chain_delete", "chain_split", "chain_merge",
    "blade_insert", "blade_edit", "blade_move", "blade_delete",
    "reblade_put", "reblade_delete",
)


def _h_batch(conn, args, tx):
    """One transaction spanning N ops, applied in order (SPEC 1.4/3.9)."""
    ops = args.get("ops")
    if not isinstance(ops, list) or not ops:
        raise VerbError("validation_failed", "ops must be a non-empty array")
    results = []
    for i, op in enumerate(ops):
        name = op.get("op") if isinstance(op, dict) else None
        if name not in _BATCH_OPS:
            raise VerbError("not_found", f"op {i}: unknown op {name!r}")
        # Per-op args keys (user ruling 2026-12-10, PERMANENT):
        # args_<verb> is the interface-reachable shape (the MCP client
        # serializes the fields it can see declared in the schema; the
        # bare nested `args` shape arrives EMPTIED through the agent
        # tool-call path); the nested `args` shape is still accepted as
        # a fallback (wire callers / battery). TWO-PLACE DISCIPLINE: any
        # tool-surface change updates the standalone schema AND the
        # batch args_<verb> schema together.
        oargs = op.get("args_" + name)
        if oargs is None:
            oargs = op.get("args")
        if oargs is None:
            oargs = {}
        if not isinstance(oargs, dict):
            raise VerbError("validation_failed", f"op {i}: args must be an object")
        saved_op = tx.op
        tx.op = _op_token(name, oargs.get("action"), "")
        tx.start_block()  # each op instance anchors its own event set / recording buffers
        try:
            res = _WRITE_DISPATCH[name](conn, oargs, tx)
        except VerbError as e:
            tx.op = saved_op
            wrapped = VerbError(e.code, f"op {i} ({name}): {e.message}")
            wrapped.op_index = i  # internal: batch failure attribution for the deflection cache
            raise wrapped from None
        tx.op = saved_op
        results.append(res)
    return {"ops": results}


# -------------------------------------------------------------- open_item

# Contract (SPEC freeform paragraph): all fields except the addressing key are
# OPTIONAL and presence-masked; explicit null clears a stored field, absent
# leaves it unchanged. Column map: contract field -> storage column.
_OI_INT_FIELDS = ("current", "pending", "total")      # freeform_<f> INTEGER
_OI_STR_FIELDS = ("next", "last", "due", "priority")  # freeform_<f> TEXT


def _oi_column(field):
    return "open_item_body" if field == "text" else f"freeform_{field}"


def _oi_family_row(conn, row):
    """The historical_open_items payload for a put that claims this
    item's row (ruled 2026-12-05, wide snapshot): the COMPLETE POST-PUT
    image of the row's ten content columns (open_item_name /
    open_item_state_ordinal /
    open_item_body /
    freeform_*) as they stand AFTER the put, whether or not this put
    touched them -- the recorded datum is the state after the verb, not
    the delta (the historical_blade_order species). A clear records
    NULL. id / created / updated are not recorded (the anchor row
    carries the uuid and created; updated is a machine-timestamp
    sidekick, never an independent claim). Replay re-fires the put with
    all ten columns supplied (NULL where the snapshot is NULL); the
    live verb's presence-masked diffing absorbs the unchanged columns
    and reproduces exactly the changed ones, clears included.

    Walk 1 pass 5 (ruled 2026-12-19): the snapshot is NORMALIZED -- the
    nine content columns EXCEPT state ride historical_freeform as
    verb-aware ordinals (NULL stays NULL: every row is a complete
    snapshot of the live row, just now normalized -- no clear-tracking;
    the open_item columns are not type-bound, so a quantity registers
    as text like any value). State stays on its seeded register."""
    def _ord(v):
        return _freeform_ordinal(conn, v) if v is not None else None
    return (_ord(row["open_item_name"]), row["open_item_state_ordinal"],
            _ord(row["open_item_body"]),
            _ord(row["freeform_current"]), _ord(row["freeform_pending"]),
            _ord(row["freeform_total"]), _ord(row["freeform_next"]),
            _ord(row["freeform_last"]),
            _ord(row["freeform_due"]), _ord(row["freeform_priority"]))


def _oi_check_state(conn, state):
    """state validates against the open_item_states register (not a
    hardcoded set); state is NOT NULL, so an explicit null is rejected."""
    if state is None:
        raise VerbError("validation_failed", "state is not clearable (explicit null rejected)")
    if not isinstance(state, str):
        raise VerbError("validation_failed", "state must be a string")
    if conn.execute("SELECT 1 FROM open_item_states WHERE open_item_state = ?", (state,)).fetchone() is None:
        known = [r["open_item_state"] for r in conn.execute("SELECT open_item_state FROM open_item_states ORDER BY open_item_state")]
        raise VerbError("validation_failed", f"unknown state {state!r} (known: {known})")
    return state


def _oi_validate_fields(conn, args):
    """Validate the supplied optional fields. Returns (state, {field: value})
    with only the supplied fields; state is None when absent (default applies
    on mint only)."""
    state = _oi_check_state(conn, args["state"]) if "state" in args else None
    sets = {}
    if "text" in args:
        v = args["text"]
        if v is not None and not isinstance(v, str):
            raise VerbError("validation_failed", "text must be a string")
        sets["text"] = v
    for f in _OI_INT_FIELDS:
        if f in args:
            v = args[f]
            if v is not None and (not isinstance(v, int) or isinstance(v, bool)):
                raise VerbError("validation_failed", f"{f} must be an integer")
            sets[f] = v
    for f in _OI_STR_FIELDS:
        if f in args:
            v = args[f]
            if v is not None and not isinstance(v, str):
                raise VerbError("validation_failed", f"{f} must be a string")
            sets[f] = v
    return state, sets


def _oi_render(conn, row):
    """The item's row as all non-null fields (NULLs omitted, not zero-filled);
    created/updated rendered as ISO-8601 (as _bare does). The state slot
    is the register's ORDINAL (normalization pass 1) -- rendered under the
    API's "state" key as its VALUE via a direct register read (the read
    direction needs no cache; the register is tiny)."""
    out = {}
    for k in row.keys():
        v = row[k]
        if v is None:
            continue
        if k == "open_item_uuid_ordinal":
            continue  # the storage ordinal never leaks (walk 2 pass A)
        if k == "open_item_state_ordinal":
            out["state"] = conn.execute(
                "SELECT open_item_state FROM open_item_states "
                "WHERE open_item_state_ordinal = ?", (v,)).fetchone()[0]
            continue
        out[{"open_item_name": "name",
          "open_item_body": "text"}.get(k, k)] = (
            ns_to_iso(v) if k in ("created", "updated") else v)
    return out


def _h_open_item(conn, args, tx):
    """open_item: the single action-driven write verb for the open_item space.

    put = create-or-update (presence-masked, idempotent by name, hard
    nameless guard); delete = by open_item_id or name, incoming reblades reported.
    """
    action = args.get("action")
    if action not in ("put", "delete"):
        raise VerbError("validation_failed", f"open_item action must be 'put' or 'delete', got {action!r}")
    if action == "put":
        return _h_open_item_put(conn, args, tx)
    return _h_open_item_delete(conn, args, tx)


def _h_open_item_put(conn, args, tx):
    """Presence-masked create-or-update (SPEC freeform paragraph).

    Addressing: id (shape-checked) takes precedence over name; neither
    supplied -> validation_failed. HARD GUARD: a missing or empty name never
    mints -- a nameless put is an update of a resolvable id or not_found.
    A name-addressed put whose name resolves to an existing item is
    idempotent: no clobber, no error, supplied fields applied as an update.

    No-op put: nothing changes -- no events (a no-op write's write_id is
    minted-but-unrecorded), and updated is NOT bumped.
    """
    name = args.get("name")
    if name is not None:
        if not isinstance(name, str):
            raise VerbError("validation_failed", "name must be a string")
        if not name:
            name = None  # hard guard: an empty name is a missing name
    i = args.get("open_item_id")
    if i is not None and (not isinstance(i, str) or not _UUID_RE.match(i)):
        raise VerbError("validation_failed", "open_item_id must be a uuid string")
    if name is None and i is None:
        raise VerbError("validation_failed", "open_item put requires open_item_id or name")

    row = None
    if i is not None:
        row = conn.execute("SELECT o.*, u.uuid AS open_item_id FROM open_items o JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal WHERE o.open_item_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (i,)).fetchone()
        if row is None:
            # hard guard: an id that does not resolve to an open item is
            # rejected, with or without a name (creation needs a non-empty
            # name; an id-addressed put never mints).
            raise VerbError("not_found", f"open_item_id {i} does not resolve to an open item")
    elif name is not None:
        row = conn.execute("SELECT o.*, u.uuid AS open_item_id FROM open_items o JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal WHERE o.open_item_name = ?", (name,)).fetchone()

    state, sets = _oi_validate_fields(conn, args)

    fresh = None
    if row is None:
        # Mint: always through a non-empty name.
        oid = new_uuid7()
        # walk 2 pass A: lockstep registration -- the new item's
        # uuid seats in the registry before the row references it
        oid_ord = _main_uuid_ordinal(conn, oid)
        final_state = state if state is not None else "open"
        conn.execute(
            "INSERT INTO open_items (open_item_uuid_ordinal, open_item_name, open_item_state_ordinal, open_item_body, created, updated, "
            "freeform_current, freeform_pending, freeform_total, "
            "freeform_next, freeform_last, freeform_due, freeform_priority) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (oid_ord, name, _open_item_state_ordinal(conn, final_state),
             sets.get("text"), tx.now, tx.now,
             sets.get("current"), sets.get("pending"), sets.get("total"),
             sets.get("next"), sets.get("last"), sets.get("due"), sets.get("priority")),
        )
        # Row-grain event (per-row ruling 2026-11-30): a mint is ONE
        # modified row -> exactly ONE history_id, whatever the optional
        # fields carry (identity-only: op + subject; the fields ride
        # the family row).
        # the name-ref sync (user ruling 2026-12-25): directly after the
        # core mint, before the next row-generating step
        _sync_mint(conn, tx, oid, name)
        # Phase 2 visit 2 family row (ruled 2026-12-05, wide snapshot):
        # the complete post-put image of the ten content columns,
        # anchored on the primary row (a mint's post-state is the
        # supplied columns over the NOT NULL defaults).
        idx = len(tx.revisions)
        _rev(tx, oid)
        fresh = conn.execute(
            "SELECT o.*, u.uuid AS open_item_id FROM open_items o JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal WHERE o.open_item_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (oid,)).fetchone()
        tx.families[idx] = _oi_family_row(conn, fresh)
        final_name, created = name, True
    else:
        oid = row["open_item_id"]
        created = False
        changed = []
        renamed = name is not None and row["open_item_name"].casefold() != name.casefold()
        if renamed:
            # id-addressed put with a differing name = rename (as chain_put).
            dup = conn.execute(
                "SELECT u.uuid AS open_item_id FROM open_items o JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal WHERE o.open_item_name = ? AND o.open_item_uuid_ordinal <> (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (name, oid)
            ).fetchone()
            if dup is not None:
                raise VerbError("duplicate_name", f"open item name {name!r} is taken (id {dup['open_item_id']})")
            changed.append(("open_item_name", name))
        if state is not None:
            oi_state_ord = _open_item_state_ordinal(conn, state)
            if row["open_item_state_ordinal"] != oi_state_ord:
                changed.append(("open_item_state_ordinal", oi_state_ord))
        for f, v in sets.items():
            if row[_oi_column(f)] != v:
                changed.append((_oi_column(f), v))
        if changed:
            cols = ", ".join(c + " = ?" for c, _ in changed)
            conn.execute(
                f"UPDATE open_items SET {cols}, updated = ? WHERE open_item_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                [v for _, v in changed] + [tx.now, oid],
            )
            # Row-grain event: the modified row mints exactly ONE
            # history_id (identity-only since the Phase-3 condensation --
            # op + subject; appended directly).
            # Phase 2 visit 2 family row (ruled 2026-12-05, wide
            # snapshot): the complete post-put image of the ten content
            # columns (untouched columns carry their pre-put values; a
            # clear records NULL), anchored on the primary row.
            idx = len(tx.revisions)
            tx.revisions.append((tx.op, oid))
            fresh = conn.execute(
                "SELECT o.*, u.uuid AS open_item_id FROM open_items o JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal WHERE o.open_item_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (oid,)).fetchone()
            tx.families[idx] = _oi_family_row(conn, fresh)
        # A no-op put changes nothing: no row event, updated untouched.
        final_name = name if renamed else row["open_item_name"]

    # The host-side `rulings` array (ruled 2026-12-03, §4.2): the
    # ride-alongs FOLLOW the host's primary row (array order) -- a no-op
    # host (no primary row minted) anchors them via the default position.
    host_rulings = None
    if args.get("rulings") is not None:
        host_rulings = _host_rulings(conn, tx, oid, args["rulings"])
    if fresh is None:
        # A no-op put mints no row event and no family row, but its
        # response still renders the live row.
        fresh = conn.execute(
            "SELECT o.*, u.uuid AS open_item_id FROM open_items o JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal WHERE o.open_item_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (oid,)).fetchone()
    out = _oi_render(conn, fresh)
    if i is None:
        # Name-addressed call (the mint path: fresh mint or found-existing):
        # the created-vs-found marker is ALWAYS present on this path only.
        # It carries the key "created", so on a name-addressed response it
        # stands in for the row's created timestamp (recoverable via get).
        out["created"] = created
    if host_rulings is not None:
        out["rulings"] = host_rulings
    return out


def _find_open_item(conn, args):
    """open_item delete addressing: open_item_id takes precedence (as _find_chain)."""
    i = args.get("open_item_id")
    n = args.get("name")
    if i is not None:
        if not isinstance(i, str) or not _UUID_RE.match(i):
            raise VerbError("validation_failed", "open_item_id must be a uuid string")
        row = conn.execute("SELECT o.*, u.uuid AS open_item_id FROM open_items o JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal WHERE o.open_item_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (i,)).fetchone()
        if row is None:
            raise VerbError("not_found", f"open item {i} not found")
        if n is not None:
            _need_str(n, "name")
            if row["open_item_name"].casefold() != n.casefold():
                raise VerbError(
                    "validation_failed",
                    f"name {n!r} does not match open item {i} (current name {row['open_item_name']!r})",
                )
        return row
    if n is not None:
        _need_str(n, "name")
        row = conn.execute("SELECT o.*, u.uuid AS open_item_id FROM open_items o JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal WHERE o.open_item_name = ?", (n,)).fetchone()
        if row is None:
            raise VerbError("not_found", f"open item {n!r} not found")
        return row
    raise VerbError("not_found", "open_item delete requires open_item_id or name")


def _h_open_item_delete(conn, args, tx):
    row = _find_open_item(conn, args)
    oid, oname = row["open_item_id"], row["open_item_name"]
    incoming = conn.execute(
        "SELECT s.uuid AS src_uuid, d.uuid AS dst_uuid, r.note, r.created, k.reblade_kind AS kind FROM reblades r "
        "JOIN reblade_kinds k ON k.reblade_kind_ordinal = r.reblade_kind_ordinal "
        "JOIN uuids s ON s.uuid_ordinal = r.src_uuid_ordinal "
        "JOIN uuids d ON d.uuid_ordinal = r.dst_uuid_ordinal "
        "WHERE d.uuid = ?", (oid,)).fetchall()
    # The ruling cascade (one of the EXACTLY three delete-verb triggers,
    # ruled 2026-12-03): the item dies as a parent; child rulings left
    # with zero live parents die with it (inherent, unclaimed). Runs
    # BEFORE the outgoing reblades (the ruled-at edges) are gone.
    killed_rulings = _ruling_cascade(conn, [oid])
    conn.execute("DELETE FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (oid,))  # outgoing
    conn.execute("DELETE FROM open_items WHERE open_item_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (oid,))
    tx.deleted.add(oid)
    # SUBJECT ROW ONLY (ruling 2026-12-01 18:11, "cascades ride on the
    # verb"): the deleted row mints exactly ONE history_id (identity-only
    # since the Phase-3 condensation: the row keeps the op + uuid; replay
    # re-fires the delete by uuid, so the forensic name value no longer
    # rides the row). ZERO family rows (replay walks the main history as
    # the source of truth; the row is the record). The cascade-deleted OUTGOING reblades are
    # modified-but-unclaimed (re-derived on replay from verb + subject +
    # state).
    _rev(tx, oid)
    return (
        {"open_item_id": oid, "name": oname, "incoming": [_reblade_dict(r) for r in incoming],
         "killed_rulings": killed_rulings}
    )


# ----------------------------------------------------------------- read verbs

# ------------------------------------------------------- read-surface keys (P5)
# SPEC, "Read-surface keys" (the section after 3.17): count / emit_path /
# emit_format on the six read verbs. A result can be counted before it is
# fetched, or spilled to a file instead of the agent's context. No new
# verbs -- the tool surface stays 21.

# The window a fetch renders: the verb's own default (the normal branch,
# limit omitted), no cap (the emit branch, limit omitted), or an explicit
# limit int.
_DEFAULT = object()
_FULL = object()


def _emit_file(emit_path, emit_format, payload, ndjson_records):
    """Write the bare payload to emit_path (atomic temp + os.replace, the
    snapshot pattern). The parent directory must exist. json = one
    document; ndjson = one record per line -- a non-list payload (get's
    record, history's object) is the single line. No envelope, no
    exported_at: provenance lives in the tool response. Returns the bytes
    written."""
    parent = os.path.dirname(emit_path)
    if parent and not os.path.isdir(parent):
        raise VerbError("validation_failed",
                        f"emit_path parent directory does not exist: {parent!r}")
    if ndjson_records:
        rendered = "".join(
            json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n"
            for rec in payload)
    elif emit_format == "json":
        rendered = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    else:
        rendered = json.dumps(payload, ensure_ascii=False,
                              separators=(",", ":")) + "\n"
    tmp = f"{emit_path}.tmp-{secrets.token_hex(8)}"
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(rendered)
        os.replace(tmp, emit_path)
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise VerbError("db_error", f"emit write failed: {type(e).__name__}: {e}") from None
    return os.path.getsize(emit_path)


def _read_surface(args, fetch, count_total, wrap, ndjson_records=False):
    """Branch one of the six read verbs over the read-surface keys.

    fetch(window) -> (records, count): the bare result-set records for
    the window (_DEFAULT | _FULL | an explicit limit int) plus their
    window-honest count ("would have shown up", including limit/offset/
    window effects) -- a list of records (list / search / reblades_of /
    follow), the single record (get), or the {genesis, history, trace}
    object (history). count_total() -> (count, total) for the count
    branch; total is the unwindowed count (the genesis frame is never
    counted; per-verb, by construction). wrap(records) -> the
    normal-branch body: the container verbs wrap their records in their
    one keyed field; get and history are identity. The emit branch
    writes the bare records -- never the wrap, never an envelope.

    count + emit_path = validation_failed (a record set and a count are
    mutually exclusive; the emit receipt already carries count); a lone
    emit_format is validation_failed too. The emit branch is read-only
    against the armory: no timeline row, no signature, no register, no
    vambrace mutation."""
    count = args.get("count")
    if count is not None and not isinstance(count, bool):
        raise VerbError("validation_failed", "count must be a boolean")
    emit_path = args.get("emit_path")
    if emit_path is not None and (not isinstance(emit_path, str) or not emit_path):
        raise VerbError("validation_failed", "emit_path must be a non-empty string")
    emit_format = args.get("emit_format")
    if emit_format is not None and emit_format not in ("json", "ndjson"):
        raise VerbError(
            "validation_failed",
            "emit_format must be 'json' or 'ndjson' (md/csv stay with furnish "
            "stack renders)")
    if count and emit_path is not None:
        raise VerbError(
            "validation_failed",
            "count and emit_path are mutually exclusive (the emit receipt "
            "already carries count)")
    if emit_format is not None and emit_path is None:
        raise VerbError("validation_failed", "emit_format requires emit_path")
    limit = args.get("limit")
    if limit is not None:
        limit = _check_int(limit, "limit", 1)
    if count:
        c, t = count_total()
        return {"count": c, "total": t}
    if emit_path is not None:
        payload, n_full = fetch(_FULL)
        if limit is None:
            c = n_full
        else:
            payload, c = fetch(limit)
        nbytes = _emit_file(emit_path, emit_format, payload, ndjson_records)
        return {
            "emitted": True,
            "emit_path": emit_path,
            "emit_format": emit_format,
            "count": c,
            "bytes": nbytes,
            "truncated": limit is not None and c < n_full,
        }
    return wrap(fetch(_DEFAULT if limit is None else limit)[0])


# get's per-table select override: the intention / open_item branches
# alias the renamed columns back to the API's `name` key (deferred-API
# convention -- render keys stay, storage columns move).
_INTENTION_GET_SELECT = (
    "SELECT u.uuid AS intention_id, i.intention_name AS name, "
    "i.no_autolink AS no_autolink, i.created AS created, i.updated AS updated "
    "FROM intentions i JOIN uuids u ON u.uuid_ordinal = i.intention_uuid_ordinal")
_OPEN_ITEM_GET_SELECT = (
    "SELECT u.uuid AS open_item_id, o.open_item_name AS name, "
    "k.open_item_state AS state, o.open_item_body AS text, "
    "o.created AS created, o.updated AS updated, "
    "freeform_current AS freeform_current, freeform_pending AS freeform_pending, "
    "freeform_total AS freeform_total, freeform_next AS freeform_next, "
    "freeform_last AS freeform_last, freeform_due AS freeform_due, "
    "freeform_priority AS freeform_priority "
    "FROM open_items o JOIN open_item_states k "
    "ON k.open_item_state_ordinal = o.open_item_state_ordinal "
    "JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal")
_RULING_GET_SELECT = (
    "SELECT g.uuid AS ruling_id, r.ruling_name AS name, "
    "k.ruling_state AS state, r.ruling_body AS body, "
    "r.created AS created, r.updated AS updated "
    "FROM rulings r JOIN ruling_states k "
    "ON k.ruling_state_ordinal = r.ruling_state_ordinal "
    "JOIN uuids g ON g.uuid_ordinal = r.ruling_uuid_ordinal")


def _h_get(conn, args):
    uid = args.get("id")
    if not isinstance(uid, str) or not uid:
        raise VerbError("validation_failed", "id is required")
    if conn.execute("SELECT 1 FROM chains c WHERE c.chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (uid,)).fetchone() is not None:
        rec = _chain_composite(conn, uid)
        # the probe keeps the bare id + names the resolved space (API pass B)
        rec = {"id": rec.pop("chain_id"), "space": "chain", **rec}
        size = len(rec["blades"])
    else:
        row = conn.execute(
            "SELECT g.uuid AS id, w.uuid AS chain_id, b.blade_body AS text, e.epithet AS epithet, b.created, b.updated, h.chain_name AS chain_name "
            "FROM blades b JOIN chains h ON h.chain_uuid_ordinal = b.chain_uuid_ordinal "
            "JOIN uuids w ON w.uuid_ordinal = b.chain_uuid_ordinal "
            "JOIN uuids g ON g.uuid_ordinal = b.blade_uuid_ordinal "
            "LEFT JOIN epithets e ON e.epithet_ordinal = b.blade_epithet_ordinal "
            "WHERE b.blade_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
            (uid,),
        ).fetchone()
        if row is not None:
            rec = _bare(row)
            rec["text"] = _blade_text_payload(rec["text"], rec.pop("epithet"))
            rec = {"id": rec["id"], "space": "blade",
                   **{k: v for k, v in rec.items() if k != "id"}}
            size = 1
        else:
            rec, size = None, 0
            for table, idcol in (("intentions", "intention_id"),
                                ("open_items", "open_item_id"), ("rulings", "ruling_id")):
                sel = {"intentions": _INTENTION_GET_SELECT,
                       "open_items": _OPEN_ITEM_GET_SELECT,
                       "rulings": _RULING_GET_SELECT}.get(
                    table, f"SELECT * FROM {table}")
                where = {"open_items": "o.open_item_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                    "intentions": "i.intention_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                    "rulings": "r.ruling_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)"
                    }.get(table, f"{idcol} = ?")
                row = conn.execute(f"{sel} WHERE {where}", (uid,)).fetchone()
                if row is not None:
                    rec = _bare(row)
                    if idcol != "id":
                        rec = {"id" if k == idcol else k: v
                               for k, v in rec.items()}
                    space_name = {"intention_id": "intention",
                                  "open_item_id": "open_item",
                                  "ruling_id": "ruling"}[idcol]
                    rec = {"id": rec["id"], "space": space_name,
                           **{k: v for k, v in rec.items() if k != "id"}}
                    rec, size = rec, 1
                    break

    def fetch(window):
        if rec is None:
            raise VerbError("not_found", f"no tracked entity with id {uid}")
        return rec, size

    def count_total():
        # the count branch answers an unresolved UUID with 0 (not not_found)
        return size, size

    return _read_surface(args, fetch, count_total, lambda p: p,
                         ndjson_records=False)


_SEARCH_SPACES = ("chain", "blade", "intention", "open_item", "ruling", "log")
# space -> (table, value column, name column) probes
_SEARCH_SOURCES = {
    "chain": [("chains", "chain_name", "chain_name")],
    "blade": [("blades", "blade_body", "chain_name")],
    "intention": [("intentions", "intention_name", "intention_name")],
    "open_item": [("open_items", "open_item_name", "open_item_name"), ("open_items", "open_item_body", "open_item_name")],
    "ruling": [("rulings", "ruling_name", "ruling_name"), ("rulings", "ruling_body", "ruling_name")],
}
# the timeline probe (SPEC 3.17): the sidecar's event rows -- matched
# on the op TOKEN only (the Phase-3 condensation dropped the
# field / old_val / new_val value slots; a timeline entry carries no
# value payload). A hit's id is the request's write_id, its name the
# event's op. A bare conn has no sidecar, so the log probe yields
# nothing (like the other sidecar-backed reads).


def _search_rows(conn, space, probes):
    """id -> {"v": matched text, "n": entity name} for one space (OR'd probes)."""
    if space == "log":
        if not _hist_attached(conn):
            return {}
        out = {}
        # walk 2 pass H: the op column renders through the register --
        # the probe hits the rendered TOKEN STRING (the
        # pre-normalization probe semantics; `class / action` with
        # ` / qualifier` appended when non-empty), never the ordinal.
        op_expr = "o.op_class || ' / ' || o.op_action || CASE WHEN o.op_qualifier <> '' THEN ' / ' || o.op_qualifier ELSE '' END"
        for probe in probes:
            for r in conn.execute(
                "SELECT u.uuid AS id, (" + op_expr + ") AS v, (" + op_expr + ") AS n "
                "FROM hist.history r "
                "JOIN hist.historical_ops o ON o.op_id = r.op_id "
                "JOIN hist.historical_uuids u ON u.uuid_ordinal = r.write_uuid_ordinal "
                "WHERE lower((" + op_expr + ")) LIKE lower('%' || ? || '%') ESCAPE '\\'",
                (_like_escaped(probe),),
            ):
                v = r["v"]
                out.setdefault(r["id"], {"v": str(v) if v is not None else "",
                                         "n": r["n"]})
        return out
    out = {}
    for table, vcol, ncol in _SEARCH_SOURCES[space]:
        idcol = {"chains": "chain_id",
                 "intentions": "intention_id",
                 "open_items": "open_item_id",
                 "rulings": "ruling_id"}.get(table, "id")
        if space == "intention":
            # walk 2 pass B: the id renders as the uuid string
            base = (f"SELECT w.uuid AS id, i.{vcol} AS v, i.{ncol} AS n "
                    "FROM intentions i JOIN uuids w "
                    "ON w.uuid_ordinal = i.intention_uuid_ordinal")
            where = f"lower({vcol}) LIKE lower('%' || ? || '%') ESCAPE '\\'"
        elif space == "open_item":
            # walk 2 pass A: the id renders as the uuid string
            base = (f"SELECT u.uuid AS id, o.{vcol} AS v, o.{ncol} AS n "
                    "FROM open_items o JOIN uuids u "
                    "ON u.uuid_ordinal = o.open_item_uuid_ordinal")
            where = f"lower({vcol}) LIKE lower('%' || ? || '%') ESCAPE '\\'"
        elif space == "ruling":
            # walk 2 pass E: the id renders as the uuid string
            base = (f"SELECT g.uuid AS id, r.{vcol} AS v, r.{ncol} AS n "
                    "FROM rulings r JOIN uuids g "
                    "ON g.uuid_ordinal = r.ruling_uuid_ordinal")
            where = f"lower(r.{vcol}) LIKE lower('%' || ? || '%') ESCAPE '\\'"
        elif space == "blade":
            # walk 2 pass D: the id renders as the uuid string
            base = (
                f"SELECT g.uuid AS id, b.{vcol} AS v, h.chain_name AS n "
                "FROM blades b JOIN chains h ON h.chain_uuid_ordinal = b.chain_uuid_ordinal "
                "JOIN uuids g ON g.uuid_ordinal = b.blade_uuid_ordinal"
            )
            where = f"lower(b.{vcol}) LIKE lower('%' || ? || '%') ESCAPE '\\'"
        elif space == "chain":
            # walk 2 pass C: the id renders as the uuid string
            base = (f"SELECT u.uuid AS id, c.{vcol} AS v, c.{vcol} AS n "
                    "FROM chains c JOIN uuids u "
                    "ON u.uuid_ordinal = c.chain_uuid_ordinal")
            where = f"lower(c.{vcol}) LIKE lower('%' || ? || '%') ESCAPE '\\'"
        elif ncol == vcol:
            base = f"SELECT {idcol} AS id, {vcol} AS v, {vcol} AS n FROM {table}"
            where = f"lower({vcol}) LIKE lower('%' || ? || '%') ESCAPE '\\'"
        else:
            base = f"SELECT {idcol} AS id, {vcol} AS v, {ncol} AS n FROM {table}"
            where = f"lower({vcol}) LIKE lower('%' || ? || '%') ESCAPE '\\'"
        for probe in probes:
            for r in conn.execute(base + " WHERE " + where, (_like_escaped(probe),)):
                out.setdefault(r["id"], {"v": r["v"], "n": r["n"]})
    return out


def _window(text, probe, ctx):
    pos = text.casefold().find(probe.casefold())
    if pos < 0:
        return ""
    lo = max(0, pos - ctx)
    hi = min(len(text), pos + len(probe) + ctx)
    return text[lo:hi]


def _h_search(conn, args):
    probes = args.get("probes")
    if (
        not isinstance(probes, list)
        or not probes
        or not all(isinstance(p, str) and p for p in probes)
    ):
        raise VerbError("validation_failed", "probes must be a non-empty array of non-empty strings")
    spaces = args.get("spaces")
    if spaces is None:
        active = list(_SEARCH_SPACES)
    else:
        if not isinstance(spaces, list) or any(s not in _SEARCH_SPACES for s in spaces):
            raise VerbError("validation_failed", f"spaces must be a subset of {list(_SEARCH_SPACES)}")
        active = list(dict.fromkeys(spaces))
    context = args.get("context", 120)
    _check_int(context, "context", 0)
    cache = {}

    def ordered():
        if "hits" not in cache:
            hits = {}
            for space in active:
                for uid, info in _search_rows(conn, space, probes).items():
                    text = info["v"] or ""
                    probe = next((p for p in probes if p.casefold() in text.casefold()), "")
                    if space == "log":
                        # timeline hit: id = the request's write_id
                        # (UUIDv7 string), name = the event's op
                        hid = str(uid)
                        name = info["n"]
                    else:
                        hid = uid
                        name = info["n"] or ""
                    hits[(space, uid)] = {
                        "space": space,
                        "id": hid,
                        "name": name,
                        "context": _window(text, probe, context) if probe else "",
                    }
            cache["hits"] = sorted(
                hits.values(),
                key=lambda h: (h["space"], h["id"]))
        return cache["hits"]

    def fetch(window):
        if window is _FULL:
            lim = None
        elif window is _DEFAULT:
            lim = 50
        else:
            lim = window
        page = ordered() if lim is None else ordered()[:lim]
        return page, len(page)

    def count_total():
        all_hits = ordered()
        lim = args.get("limit")
        lim = 50 if lim is None else lim
        return len(all_hits[:lim]), len(all_hits)

    return _read_surface(args, fetch, count_total,
                         lambda p: {"hits": p}, ndjson_records=True)


_LIST_SPACES = ("chain", "intention", "open_item", "ruling", "log", "deflected_write")
_LIST_APPLICABLE = {
    "chain": {"intention", "name_prefix"},
    "intention": {"name_prefix"},
    "open_item": {"state", "name_prefix"},
    "ruling": {"state", "name_prefix"},
    "log": {"uuid", "since", "until"},
    "deflected_write": {"state", "since", "until"},
}


def _h_list(conn, args):
    space = args.get("space")
    if space not in _LIST_SPACES:
        raise VerbError("validation_failed", f"space must be one of {list(_LIST_SPACES)}")
    filt = args.get("filter") or {}
    if not isinstance(filt, dict):
        raise VerbError("validation_failed", "filter must be an object")
    include_blades = bool(args.get("include_blades", False))
    offset = _check_int(args.get("offset", 0), "offset", 0)
    ignored = sorted(k for k in filt if k not in _LIST_APPLICABLE[space])

    where_parts = ["1=1"]
    params = []
    if space == "chain":
        select = ("SELECT u.uuid AS chain_id, h.chain_name AS name, "
                  "h.created AS created, h.updated AS updated FROM chains h "
                  "JOIN uuids u ON u.uuid_ordinal = h.chain_uuid_ordinal WHERE ")
        from_where = "FROM chains h JOIN uuids u ON u.uuid_ordinal = h.chain_uuid_ordinal WHERE "
        order = "ORDER BY h.created, h.chain_uuid_ordinal"
        if "intention" in filt:
            where_parts.append(
                "EXISTS (SELECT 1 FROM chain_intention_map m "
                "JOIN intentions s ON s.intention_uuid_ordinal = m.intention_uuid_ordinal "
                "WHERE m.chain_uuid_ordinal = h.chain_uuid_ordinal AND s.intention_name = ?)")
            params.append(filt["intention"])
        if "name_prefix" in filt:
            where_parts.append("lower(h.chain_name) LIKE lower(?) ESCAPE '\\'")
            params.append(_like_escaped(str(filt["name_prefix"])) + "%")

        def render(r):
            rec = _bare(r)
            rec["intentions"] = _intention_names(conn, r["chain_id"])
            if include_blades:
                rec["blades"] = [
                    {"blade_id": b["blade_id"], "pos": b["pos"],
                  "text": _blade_text_payload(b["text"], b["epithet"])}
                    for b in _ordered_blades(conn, r["chain_id"])
                ]
            return rec
    elif space == "intention":
        select = ("SELECT u.uuid AS intention_id, i.intention_name AS name, "
                  "i.no_autolink AS no_autolink, i.created AS created, "
                  "i.updated AS updated FROM intentions i JOIN uuids u "
                  "ON u.uuid_ordinal = i.intention_uuid_ordinal WHERE ")
        from_where = "FROM intentions i WHERE "
        order = "ORDER BY i.created, i.intention_uuid_ordinal"
        if "name_prefix" in filt:
            where_parts.append("lower(i.intention_name) LIKE lower(?) ESCAPE '\\'")
            params.append(_like_escaped(str(filt["name_prefix"])) + "%")

        def render(r):
            return _bare(r)
    elif space in ("open_item", "ruling"):
        table = {"open_item": "open_items", "ruling": "rulings"}[space]
        # 2026-12-18 naming pass: open_items' storage column renamed
        # (name -> open_item_name); the render key stays "name"
        # (deferred-API), so those selects alias them back (ruling joined the
        # 2026-12-18 pass)
        namecol = {"open_item": "open_item_name", "ruling": "ruling_name"}[space]
        # normalization pass 1: open_items carries the state ORDINAL --
        # the list select JOINs the register and renders the VALUE under
        # the API's "state" key (ruling joins the normalization in pass 2)
        select = (f"SELECT u.uuid AS open_item_id, o.open_item_name AS name, k.open_item_state AS state, "
                  "o.open_item_body AS text, "
                  "o.created, o.updated, o.freeform_current, o.freeform_pending, "
                  "o.freeform_total, o.freeform_next, o.freeform_last, o.freeform_due, "
                  "o.freeform_priority FROM open_items o JOIN open_item_states k "
                  "ON k.open_item_state_ordinal = o.open_item_state_ordinal "
                  "JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal WHERE "
                  if space == "open_item" else (
                  "SELECT g.uuid AS ruling_id, r.ruling_name AS name, k.ruling_state AS state, "
                  "r.ruling_body AS body, r.created, r.updated "
                  "FROM rulings r JOIN ruling_states k "
                  "ON k.ruling_state_ordinal = r.ruling_state_ordinal "
                  "JOIN uuids g ON g.uuid_ordinal = r.ruling_uuid_ordinal WHERE "))
        from_where = (f"FROM open_items o JOIN open_item_states k "
                      f"ON k.open_item_state_ordinal = o.open_item_state_ordinal WHERE "
                      if space == "open_item" else
                      f"FROM rulings r JOIN ruling_states k "
                      f"ON k.ruling_state_ordinal = r.ruling_state_ordinal WHERE ")
        order = {"open_item": "ORDER BY created, open_item_id",
                 "ruling": "ORDER BY created, ruling_id"}.get(
                     space, "ORDER BY created, id")
        if "state" in filt:
            if space == "open_item":
                # QUALIFIED: the JOIN puts open_item_state_ordinal on BOTH
                # tables (the item's column + the register's PK)
                where_parts.append("o.open_item_state_ordinal = ?")
                params.append(_open_item_state_ordinal(conn, filt["state"]))
            else:
                # pass 2: same qualification (ruling_state_ordinal on both
                # tables -- the ruling's column + the register's PK)
                where_parts.append("r.ruling_state_ordinal = ?")
                params.append(_ruling_state_ordinal(conn, filt["state"]))
        if "name_prefix" in filt:
            where_parts.append(f"lower({namecol}) LIKE lower(?) ESCAPE '\\'")
            params.append(_like_escaped(str(filt["name_prefix"])) + "%")

        def render(r):
            return _bare(r)
    elif space == "deflected_write":
        select = "SELECT * FROM deflected_writes WHERE "
        from_where = "FROM deflected_writes WHERE "
        order = "ORDER BY deflected_write_ordinal"
        if "state" in filt:
            where_parts.append("state = ?")
            params.append(filt["state"])
        if "since" in filt:
            where_parts.append("created >= ?")
            params.append(_iso_ns(filt["since"], "since"))
        if "until" in filt:
            where_parts.append("created <= ?")
            params.append(_iso_ns(filt["until"], "until"))
        render = _deflected_record
    else:  # log -- the write timeline (SPEC 3.17 "Timeline access"): one
        # entry per request (write_id UUIDv7), from the 1:1 mirror
        # (history_refs) deepened with the request's event rows (the
        # sidecar's history). A bare unit-level conn stores no timeline
        # rows at all, so the space is empty there (the mirror must stay
        # 1:1 with the sidecar).
        attached = _hist_attached(conn)
        if attached:
            # the mirror is 1:1, so the sidecar alone is total; first =
            # the request's first history_ordinal, its emission coordinate
            # walk 2 op 3: the timeline stores the request's uuid as a
            # registry ordinal; the entry renders the uuid string back
            # (the API key stays write_id) and deepens on the ordinal.
            cands = (
                "SELECT u.uuid AS write_id, r.write_uuid_ordinal AS write_ord, "
                "MAX(r.timestamp) AS created, "
                "MIN(r.history_ordinal) AS first "
                "FROM hist.history r "
                "JOIN hist.historical_uuids u ON u.uuid_ordinal = r.write_uuid_ordinal "
                "GROUP BY r.write_uuid_ordinal"
            )
        else:
            cands = (
                "SELECT u.uuid AS write_id, r.write_uuid_ordinal AS write_ord, "
                "NULL AS created, "
                "MIN(r.history_ordinal) AS first "
                "FROM history_refs r "
                "JOIN uuids u ON u.uuid_ordinal = r.write_uuid_ordinal "
                "GROUP BY r.write_uuid_ordinal"
            )
        select = "SELECT * FROM (" + cands + ") l WHERE "
        from_where = "FROM (" + cands + ") l WHERE "
        order = "ORDER BY l.first"
        if "uuid" in filt:
            where_parts.append(
                "EXISTS (SELECT 1 FROM history_refs hr "
                "WHERE hr.write_uuid_ordinal = l.write_ord "
                "AND hr.subject_uuid_ordinal = "
                "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?))")
            params.append(filt["uuid"])
        if "since" in filt:
            where_parts.append("l.created >= ?")
            params.append(_iso_ns(filt["since"], "since"))
        if "until" in filt:
            where_parts.append("l.created <= ?")
            params.append(_iso_ns(filt["until"], "until"))

        def render(r):
            # walk 2 op 3: the deepening runs on the registry ordinal
            # (write_ord); the response's write_id key renders the uuid
            # string from the JOIN.
            wid = r["write_ord"]
            created = r["created"]
            if attached:
                events = [
                    {
                        "uuid": e["uuid"],
                        "op": e["op"],
                        "created": ns_to_iso(e["created"]),
                    }
                    for e in conn.execute(
                        "SELECT s.uuid AS uuid, "
                        "o.op_class || ' / ' || o.op_action || CASE WHEN o.op_qualifier <> '' THEN ' / ' || o.op_qualifier ELSE '' END AS op, "
                        "r.timestamp AS created "
                        "FROM hist.history r "
                        "JOIN hist.historical_ops o ON o.op_id = r.op_id "
                        "JOIN hist.historical_uuids s "
                        "ON s.uuid_ordinal = r.subject_uuid_ordinal "
                        "WHERE r.write_uuid_ordinal = ? "
                        "ORDER BY r.history_ordinal", (wid,))
                ]
            else:
                events = [
                    {"uuid": x["uuid"]}
                    for x in conn.execute(
                        "SELECT s.uuid AS uuid FROM history_refs r "
                        "JOIN uuids s ON s.uuid_ordinal = r.subject_uuid_ordinal "
                        "WHERE r.write_uuid_ordinal = ? "
                        "ORDER BY r.history_ordinal", (wid,))
                ]
            ops = []
            for e in events:
                op = e.get("op")
                if op is not None and op not in ops:
                    ops.append(op)
            # ops/created stay present as null: the shape is self-describing
            return {
                "write_id": r["write_id"],  # the uuid STRING (registry JOIN)
                "ops": ops,
                "created": ns_to_iso(created) if created is not None else None,
                "events": events,
            }
    where_sql = " AND ".join(where_parts)

    def fetch(window):
        if window is _FULL:
            lim = None
        elif window is _DEFAULT:
            lim = 50
        else:
            lim = window
        sql = select + where_sql + " " + order
        ps = list(params)
        if lim is not None:
            sql += " LIMIT ? OFFSET ?"
            ps.extend((lim, offset))
        items = [render(r) for r in conn.execute(sql, ps)]
        return items, len(items)

    def wrap(records):
        out = {"items": records, "count": len(records)}
        if ignored:
            out["warning"] = (f"filter keys inapplicable to space "
                              f"'{space}' ignored: {', '.join(ignored)}")
        return out

    def count_total():
        total = conn.execute(
            "SELECT COUNT(*) c " + from_where + where_sql, params).fetchone()["c"]
        lim = args.get("limit")
        lim = 50 if lim is None else lim
        return min(lim, max(0, total - offset)), total

    return _read_surface(args, fetch, count_total, wrap, ndjson_records=True)


def _h_reblades_of(conn, args):
    uid = args.get("id")
    if not isinstance(uid, str) or not uid:
        raise VerbError("validation_failed", "id is required")
    direction = args.get("direction", "both")
    if direction not in ("in", "out", "both"):
        raise VerbError("validation_failed", "direction must be 'in', 'out', or 'both'")
    kind = args.get("kind")
    if kind is not None:
        _check_kind(conn, kind)
    rows = []
    ord_kind = _kind_ordinal(conn, kind) if kind is not None else None
    for col in (["src_uuid_ordinal", "dst_uuid_ordinal"] if direction == "both" else [direction == "out" and "src_uuid_ordinal" or "dst_uuid_ordinal"]):
        sql = (f"SELECT s.uuid AS src_uuid, d.uuid AS dst_uuid, r.note, r.created, "
               f"k.reblade_kind AS kind FROM reblades r "
               f"JOIN reblade_kinds k ON k.reblade_kind_ordinal = r.reblade_kind_ordinal "
               f"JOIN uuids s ON s.uuid_ordinal = r.src_uuid_ordinal "
               f"JOIN uuids d ON d.uuid_ordinal = r.dst_uuid_ordinal "
               f"WHERE r.{col} = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)")
        params = [uid]
        if kind is not None:
            sql += " AND r.reblade_kind_ordinal = ?"
            params.append(ord_kind)
        rows.extend(conn.execute(sql, params))
    seen = set()
    edges = []
    for r in rows:
        key = (r["src_uuid"], r["dst_uuid"], r["kind"])
        if key in seen:
            continue
        seen.add(key)
        s = _resolve_endpoint(conn, r["src_uuid"])
        d = _resolve_endpoint(conn, r["dst_uuid"])
        e = _reblade_dict(r)
        e["src_space"] = s["space"] if s else None
        e["src_name"] = s["name"] if s else None
        e["dst_space"] = d["space"] if d else None
        e["dst_name"] = d["name"] if d else None
        edges.append(e)

    def fetch(window):
        return edges, len(edges)

    def count_total():
        # no limit today, so count = total
        return len(edges), len(edges)

    return _read_surface(args, fetch, count_total,
                         lambda p: {"edges": p}, ndjson_records=True)


def _neighbors(conn, u, direction, kinds):
    """(neighbor uuid, edge kind) pairs one hop from u."""
    if kinds is not None and not kinds:
        return []
    out = []
    kind_sql = ""
    params = []
    if kinds is not None:
        kind_sql = " AND r.reblade_kind_ordinal IN (" + ",".join("?" * len(kinds)) + ")"
        params = [_kind_ordinal(conn, k) for k in kinds]
    join_sql = ("FROM reblades r JOIN reblade_kinds k "
                "ON k.reblade_kind_ordinal = r.reblade_kind_ordinal "
                "JOIN uuids s ON s.uuid_ordinal = r.src_uuid_ordinal "
                "JOIN uuids d ON d.uuid_ordinal = r.dst_uuid_ordinal")
    if direction in ("out", "both"):
        for r in conn.execute(
            f"SELECT d.uuid AS dst_uuid, k.reblade_kind AS kind {join_sql} WHERE s.uuid = ?{kind_sql}",
            (u, *params)
        ):
            out.append((r["dst_uuid"], r["kind"]))
    if direction in ("in", "both"):
        for r in conn.execute(
            f"SELECT s.uuid AS src_uuid, k.reblade_kind AS kind {join_sql} WHERE d.uuid = ?{kind_sql}",
            (u, *params)
        ):
            out.append((r["src_uuid"], r["kind"]))
    return out


def _h_follow(conn, args):
    start = args.get("from")
    if not isinstance(start, str) or not start:
        raise VerbError("validation_failed", "from is required")
    if _resolve_endpoint(conn, start) is None:
        raise VerbError("not_found", f"start {start} does not resolve in any entity space")
    direction = args.get("direction", "out")
    if direction not in ("out", "in", "both"):
        raise VerbError("validation_failed", "direction must be 'out', 'in', or 'both'")
    kinds = args.get("kinds")
    if kinds is not None:
        if not isinstance(kinds, list) or not all(isinstance(k, str) for k in kinds):
            raise VerbError("validation_failed", "kinds must be an array of kind strings")
    max_hops = args.get("max_hops", 2)
    if not isinstance(max_hops, int) or isinstance(max_hops, bool) or max_hops < 1 or max_hops > 5:
        raise VerbError("validation_failed", "max_hops must be an integer between 1 and 5")
    expand = bool(args.get("expand_chains", False))

    def _node(uuid, depth, edge_kind):
        res = _resolve_endpoint(conn, uuid)
        n = {
            "uuid": uuid,
            "name": res["name"] if res else None,
            "space": res["space"] if res else None,
            "depth": depth,
            "edge_kind": edge_kind,
        }
        if expand and res is not None and res["space"] == "chain":
            n["blades"] = [b["blade_id"] for b in _ordered_blades(conn, uuid)]
        return n

    nodes = [_node(start, 0, None)]
    visited = {start}
    frontier = [start]
    for depth in range(1, max_hops + 1):
        nxt = []
        for u in frontier:
            for v, ek in _neighbors(conn, u, direction, kinds):
                if v not in visited:  # cycle-pruned: first visit wins
                    visited.add(v)
                    nodes.append(_node(v, depth, ek))
                    nxt.append(v)
        frontier = nxt

    def fetch(window):
        return nodes, len(nodes)

    def count_total():
        # no window today, so count = total
        return len(nodes), len(nodes)

    return _read_surface(args, fetch, count_total,
                         lambda p: {"nodes": p}, ndjson_records=True)


def _h_history(conn, args):
    """history (SPEC 3.17): the full {genesis, history, trace} shape.

    genesis = the sidecar's birth-frame index as an ordered array (one
    frame per lineage birth; empty when the sidecar was bootstrapped at
    open without a birth, or is not attached) -- present even for
    dissolved entities, and never counted by count / total. history =
    the limit-governed page of event rows (default 20), newest first;
    each row is self-describing (op, write_id, write_index, history_id,
    created) -- IDENTITY-ONLY since the Phase-3 condensation dropped
    the field / old_val / new_val value slots (the payload lives in
    each op's family tables) -- a plain WHERE on the subject ordinal
    (the id resolves through the sidecar's uuid registry): no join on the
    page itself, no body. trace = every request touching the UUID via
    history_refs, each deepened with that request's event rows (the
    identity rows across every uuid the request touched) -- the write is
    the why, one truth. Window: the same time window as the history page
    when the page is non-empty (a range over the request's created;
    entries with NULL created are excluded from a range window); else
    default 20 entries ordered by (created DESC NULLS LAST, emission
    order via the request's first history_ordinal DESC). No live state in the
    response.

    Bare-connection degradation: with the sidecar not attached, genesis
    is the empty array, history is empty, and the trace is empty (the
    bare conn stores no timeline rows at all: the mirror must stay
    1:1)."""
    uid = args.get("id")
    if not isinstance(uid, str) or not uid:
        raise VerbError("validation_failed", "id is required")
    attached = _hist_attached(conn)
    if attached:
        genesis = [
            {
                "kind": g["kind"],
                "detail": g["detail"],
                "history_id": g["history_id"],
                "created": ns_to_iso(g["created"]),
            }
            for g in conn.execute(
                "SELECT kind, detail, history_ordinal AS history_id, created FROM hist.genesis "
                "ORDER BY created, history_ordinal").fetchall()
        ]
    else:
        genesis = []

    def _history_rows(limit):
        if not attached:
            return []
        sql = (
            "SELECT o.op_class || ' / ' || o.op_action || CASE WHEN o.op_qualifier <> '' THEN ' / ' || o.op_qualifier ELSE '' END AS op, "
            "u.uuid AS write_id, r.write_rank_ordinal AS write_index, "
            "r.history_ordinal AS history_id, r.timestamp AS created "
            "FROM hist.history r "
            "JOIN hist.historical_ops o ON o.op_id = r.op_id "
            "JOIN hist.historical_uuids u ON u.uuid_ordinal = r.write_uuid_ordinal "
            "WHERE r.subject_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM hist.historical_uuids WHERE uuid = ?) "
            "ORDER BY r.timestamp DESC, r.history_ordinal DESC")
        ps = [uid]
        if limit is not None:
            sql += " LIMIT ?"
            ps.append(limit)
        return conn.execute(sql, ps).fetchall()

    def _write_meta(write_id):
        """(ops, created) of one request's event rows; a request with no
        sidecar rows (the bare conn stores nothing) carries ([], None).
        Walk 2 op 3 + pass A fix: keyed by the write_id STRING -- the
        main and sidecar registries hold DIFFERENT ordinal sequences
        (sidecar-only registrations like move-notes vs main-only ones
        like entity mints), so the resolver bridges: the uuid resolves
        to the sidecar's ordinal for the query."""
        w_ord = _history_uuid_ordinal(conn, write_id)
        row = conn.execute(
            "SELECT MAX(timestamp) AS created FROM hist.history "
            "WHERE write_uuid_ordinal = ?", (w_ord,)).fetchone()
        if row is None:
            return [], None
        ops = []
        for r in conn.execute(
                "SELECT o.op_class || ' / ' || o.op_action || CASE WHEN o.op_qualifier <> '' THEN ' / ' || o.op_qualifier ELSE '' END AS op "
                "FROM hist.history h "
                "JOIN hist.historical_ops o ON o.op_id = h.op_id "
                "WHERE h.write_uuid_ordinal = ? "
                "ORDER BY h.history_ordinal", (w_ord,)):
            if r["op"] not in ops:
                ops.append(r["op"])
        return ops, row["created"]

    def _write_rows(write_id):
        """ALL of one request's event rows, across every uuid it touched.
        Walk 2 op 3 + pass A fix: the write_id STRING (the resolver
        bridges the ordinal spaces -- see _write_meta)."""
        w_ord = _history_uuid_ordinal(conn, write_id)
        return [
            {
                "uuid": r["uuid"],
                "op": r["op"],
                "created": ns_to_iso(r["created"]),
            }
            for r in conn.execute(
                "SELECT s.uuid AS uuid, "
                "o.op_class || ' / ' || o.op_action || CASE WHEN o.op_qualifier <> '' THEN ' / ' || o.op_qualifier ELSE '' END AS op, "
                "r.timestamp AS created "
                "FROM hist.history r "
                "JOIN hist.historical_ops o ON o.op_id = r.op_id "
                "JOIN hist.historical_uuids s "
                "ON s.uuid_ordinal = r.subject_uuid_ordinal "
                "WHERE r.write_uuid_ordinal = ? ORDER BY r.history_ordinal",
                (w_ord,))
        ]

    def _trace(rows):
        if not attached:
            return []
        # each request carries its emission coordinate (first history_ordinal):
        # write_id value-order is random within a millisecond, so ties on
        # created break by history_ordinal order, never by the UUID itself
        # walk 2 op 3: the emission coordinate groups by the registry
        # ORDINAL; the uuid string rides the JOIN for the response key.
        cand = [
            (r["write_ord"], r["uuid"], r["first"])
            for r in conn.execute(
                "SELECT r.write_uuid_ordinal AS write_ord, u.uuid AS uuid, "
                "MIN(r.history_ordinal) AS first "
                "FROM history_refs r "
                "JOIN uuids u ON u.uuid_ordinal = r.write_uuid_ordinal "
                "WHERE r.subject_uuid_ordinal = "
                "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
                "GROUP BY r.write_uuid_ordinal",
                (uid,))
        ]
        # the metas key on the uuid STRING (the ordinal spaces differ
        # between the registries -- _write_meta bridges)
        metas = {uuid: _write_meta(uuid) for _ord, uuid, _ in cand}
        if rows:
            # the same time window as the history page: a range over
            # the request's created; a NULL created is excluded from a
            # range window
            lo = min(r["created"] for r in rows)
            hi = max(r["created"] for r in rows)
            entries = [
                e for e in cand
                if metas[e[1]][1] is not None and lo <= metas[e[1]][1] <= hi
            ]
            # created DESC, ties by emission (first history_ordinal) DESC
            entries.sort(key=lambda e: (-metas[e[1]][1], -e[2]))
        else:
            # default 20 entries, (created DESC NULLS LAST, emission DESC)
            entries = sorted(
                cand,
                key=lambda e: (metas[e[1]][1] is None,
                               -(metas[e[1]][1] or 0), -e[2]))
            entries = entries[:20]
        out = []
        for _ord, uuid, _first in entries:
            ops, created = metas[uuid]
            out.append({
                "write_id": uuid,  # the uuid STRING (registry JOIN)
                "ops": ops,
                "created": ns_to_iso(created) if created is not None else None,
                "rows": _write_rows(uuid),
            })
        return out

    def fetch(window):
        if window is _FULL:
            lim = None
        elif window is _DEFAULT:
            lim = 20
        else:
            lim = window
        rows = _history_rows(lim)
        payload = {
            "genesis": genesis,
            "history": [
                {
                    "op": r["op"],
                    "write_id": r["write_id"],
                    "write_index": r["write_index"],
                    "history_id": r["history_id"],
                    "created": ns_to_iso(r["created"]),
                }
                for r in rows
            ],
            "trace": _trace(rows),
        }
        return payload, len(rows)

    def count_total():
        lim = args.get("limit")
        lim = 20 if lim is None else lim
        rows = _history_rows(lim)
        total = (
            conn.execute(
                "SELECT COUNT(*) c FROM hist.history r "
                "WHERE r.subject_uuid_ordinal = "
                "(SELECT uuid_ordinal FROM hist.historical_uuids WHERE uuid = ?)",
                (uid,)).fetchone()["c"]
            if attached else 0)
        return len(rows), total

    return _read_surface(args, fetch, count_total, lambda p: p,
                         ndjson_records=False)


# ---------------------------------------------------------- deflected writes

def _deflected_record(row):
    """A deflected_writes row as a bare record: NULLs omitted, ns rendered
    ISO-8601 at the surface, args re-parsed from canonical JSON to an object.
    The ordinal column renders under its API key 'id' (the dedicated API
    pass -- user ruling 2026-12-18: the API returns the actual type, e.g.
    chain_id -- is deferred until the columns are solidified)."""
    rec = {}
    for k in row.keys():
        v = row[k]
        if v is None:
            continue
        if k in ("created", "cleared_at"):
            v = ns_to_iso(v)
        elif k == "args":
            try:
                v = json.loads(v)
            except (TypeError, ValueError):
                pass  # leave the raw canonical string (should never happen)
        rec["id" if k == "deflected_write_ordinal" else k] = v
    return rec


def _h_deflected_write(conn, args, tx):
    """deflected_write: erase from the deflected-writes cache (20th tool).

    action=clear: exactly one of id (a single row) or group_id (a whole
    deflected batch). Idempotent on already-cleared rows (the rows are
    returned, no error); not_found if no row matches at all. The cache is
    MEMORY, not an execution queue (SPEC deflected_writes 6): re-issue
    deflected writes deliberately — replay is not a verb, and no target means
    no implicit bulk wipe.
    """
    action = args.get("action")
    if action != "clear":
        raise VerbError("validation_failed", f"deflected_write action must be 'clear', got {action!r}")
    row_id = args.get("id")
    group_id = args.get("group_id")
    if row_id is not None and (not isinstance(row_id, int) or isinstance(row_id, bool) or row_id < 1):
        raise VerbError("validation_failed", "id must be an integer >= 1")
    if group_id is not None and (not isinstance(group_id, str) or not group_id):
        raise VerbError("validation_failed", "group_id must be a uuid string")
    if (row_id is None) == (group_id is None):
        raise VerbError("validation_failed", "deflected_write clear requires exactly one of id or group_id")
    if row_id is not None:
        cond, where = "deflected_write_ordinal = ?", (row_id,)
        target = f"id {row_id}"  # the message speaks the API's term; the
                                 # column is the ordinal (API pass deferred)
    else:
        cond, where = "group_id = ?", (group_id,)
        target = f"group {group_id}"
    any_rows = conn.execute(f"SELECT * FROM deflected_writes WHERE {cond}", where).fetchall()
    if not any_rows:
        raise VerbError("not_found", f"no deflected write matches {target}")
    pending = [r for r in any_rows if r["state"] == "pending"]
    if pending:
        conn.execute(
            f"UPDATE deflected_writes SET state = 'cleared', cleared_at = ? "
            f"WHERE state = 'pending' AND {cond}",
            (tx.now, *where),
        )
        any_rows = conn.execute(f"SELECT * FROM deflected_writes WHERE {cond}", where).fetchall()
    n = len(any_rows)
    return {"cleared": [_deflected_record(r) for r in any_rows], "count": n}


# --------------------------------------------------------------- intention


def _h_intention(conn, args, tx):
    """The intention tool (SPEC 3.21): the write surface for the intention
    space. Actions: put | rename | detach | attach | move | delete. Only put
    mints the entity row; move relocates chain membership(s) from the source
    to a destination and mints the destination itself (a put ride-along) when
    its to_intention is a fresh name. Every call occupies one write id; a
    no-op put / detach / attach / move mints no rows of its own and bumps
    nothing, as a found open_item put does.
    """
    action = args.get("action")
    if action not in ("put", "rename", "detach", "attach", "move", "delete"):
        raise VerbError(
            "unsupported_action",
            f"unsupported intention action {action!r} - supported: put, rename, "
            "detach, attach, move, delete")
    if action == "put":
        return _h_intention_put(conn, args, tx)
    if action == "rename":
        return _h_intention_rename(conn, args, tx)
    if action == "detach":
        return _h_intention_detach(conn, args, tx)
    if action == "attach":
        return _h_intention_attach(conn, args, tx)
    if action == "move":
        return _h_intention_move(conn, args, tx)
    return _h_intention_delete(conn, args, tx)


def _find_intention(conn, args):
    """Shared id/name addressing for the non-put intention actions. Both
    missing is not_found; intention_id takes precedence and must agree with a supplied
    name (rename is the name-change path, not this guard)."""
    i = args.get("intention_id")
    n = args.get("name")
    if i is not None:
        if not isinstance(i, str):
            raise VerbError("validation_failed", "intention_id must be a uuid string")
        row = conn.execute(
            "SELECT i.*, u.uuid AS intention_id FROM intentions i JOIN uuids u ON u.uuid_ordinal = i.intention_uuid_ordinal WHERE i.intention_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (i,)).fetchone()
        if row is None:
            raise VerbError("not_found", f"intention {i} not found")
        if n is not None:
            _need_str(n, "name")
            if row["intention_name"].casefold() != n.casefold():
                raise VerbError(
                    "validation_failed",
                    f"intention id {i} is named {row['intention_name']!r}, not {n!r}")
        return row
    if n is not None:
        _need_str(n, "name")
        row = conn.execute(
            "SELECT i.*, u.uuid AS intention_id FROM intentions i JOIN uuids u ON u.uuid_ordinal = i.intention_uuid_ordinal WHERE i.intention_name = ?", (n,)).fetchone()
        if row is None:
            raise VerbError("not_found", f"intention {n!r} not found")
        return row
    raise VerbError("not_found", "intention requires intention_id or name")


def _intention_rec(row):
    """An intention row rendered for responses: the name column
    `intention_name` re-exposed under the API's `name` key; `intention_id`
    renders as-is (the API pass -- type-specific id keys)."""
    return {"name" if k == "intention_name" else k: v
            for k, v in _bare(row).items()
            if k != "intention_uuid_ordinal"}  # walk 2 pass B: no ordinal leak


def _h_intention_put(conn, args, tx):
    """put: open_item-style presence-masked upsert by name. A nameless put
    can never mint: missing/empty name plus an unresolvable intention_id is
    not_found. The created marker rides the name-addressed response only
    (true fresh mint / false found), as for open_item. no_autolink changes
    only if supplied; the mint default is 0. A no-op put mints nothing
    (no events) and does not bump updated.
    """
    name = args.get("name")
    if name is not None:
        if not isinstance(name, str):
            raise VerbError("validation_failed", "name must be a string")
        if not name:
            name = None
    i = args.get("intention_id")
    if i is not None and not isinstance(i, str):
        raise VerbError("validation_failed", "intention_id must be a uuid string")
    if name is None and i is None:
        raise VerbError("validation_failed", "intention put requires intention_id or name")
    no_autolink = args.get("no_autolink")
    if no_autolink is not None and no_autolink not in (0, 1):
        raise VerbError("validation_failed", f"no_autolink must be 0 or 1, got {no_autolink!r}")
    row = None
    if i is not None:
        row = conn.execute(
            "SELECT i.*, u.uuid AS intention_id FROM intentions i JOIN uuids u ON u.uuid_ordinal = i.intention_uuid_ordinal WHERE i.intention_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (i,)).fetchone()
        if row is None:
            raise VerbError(
                "not_found", f"intention_id {i} does not resolve to an intention")
        if name is not None and row["intention_name"].casefold() != name.casefold():
            # an id-addressed put is not a rename: name is the name-change path
            raise VerbError(
                "validation_failed",
                f"intention_id {i} is named {row['intention_name']!r}, not {name!r}")
    elif name is not None:
        row = conn.execute(
            "SELECT i.*, u.uuid AS intention_id FROM intentions i JOIN uuids u ON u.uuid_ordinal = i.intention_uuid_ordinal WHERE i.intention_name = ?", (name,)).fetchone()
    if row is None:
        sid = new_uuid7()
        # walk 2 pass B: lockstep registration
        sid_ord = _main_uuid_ordinal(conn, sid)
        conn.execute(
            "INSERT INTO intentions (intention_uuid_ordinal, intention_name, no_autolink, "
            "created, updated) VALUES (?, ?, ?, ?, ?)",
            (sid_ord, name, no_autolink or 0, tx.now, tx.now),
        )
        # the name-ref sync (user ruling 2026-12-25): directly after the
        # core mint, before the next row-generating step; a flagged mint
        # skips (not in the name-ref space)
        _sync_mint(conn, tx, sid, name, no_autolink or 0)
        # The name always mints on a fresh mint (a first appearance is a
        # change); the visit-3 spin-out records the POST-MINT snapshot
        # (intention_name + no_autolink -- the row's entire content surface) in
        # historical_intentions, anchored on this revision's
        # minted history_ordinal at flush.
        idx = len(tx.revisions)
        _rev(tx, sid)
        # walk 1 pass 3: the name rides historical_freeform
        tx.families[idx] = (_freeform_ordinal(conn, name), no_autolink or 0)
        created = True
    else:
        sid = row["intention_id"]
        created = False
        changed = []
        if no_autolink is not None and row["no_autolink"] != no_autolink:
            changed.append(("no_autolink", no_autolink))
        if changed:
            # The row was modified (refining-variable-only: no identity
            # column changed) -> it claims exactly ONE event,
            # identity-only (op + subject) (the full-bijection ruling
            # of 2026-12-01 resolved the open_item/intention
            # disagreement in favor of the open_item shape; J1
            # superseded). The visit-3 spin-out records the POST-image
            # (the unchanged name + the new no_autolink) -- replay
            # re-fires put(name, no_autolink) and the live verb's
            # presence-masked diffing reproduces exactly the change.
            cols = ", ".join(c + " = ?" for c, _ in changed)
            conn.execute(
                f"UPDATE intentions SET {cols}, updated = ? WHERE intention_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                [v for _, v in changed] + [tx.now, sid],
            )
            idx = len(tx.revisions)
            tx.revisions.append((_op_token("intention", "put", ""), sid))
            # walk 1 pass 3: the name rides historical_freeform
            tx.families[idx] = (_freeform_ordinal(conn, row["intention_name"]),
                                no_autolink)
    fresh = conn.execute(
        "SELECT i.*, u.uuid AS intention_id FROM intentions i JOIN uuids u ON u.uuid_ordinal = i.intention_uuid_ordinal WHERE i.intention_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (sid,)).fetchone()
    out = _intention_rec(fresh)
    if i is None:
        out["created"] = created
    return out


def seed_intentions(conn, write_id, now, rank_offset):
    """The intention phase of the seed-guarantee pass (user ruling
    2026-12-24): each backbone term through the NORMAL PUT path (upsert
    semantics: create / no-op / flip) on a seed tx whose op IS
    intention/put -- the 2026-11-30 pitfall honored (each row carries
    its own event identity, never the request-level op). The pen is NOT
    part of the seed set (user ruling 2026-12-25). The flush CONTINUES
    the write's ranks at rank_offset (the birth frame mints ranks
    1..rank_offset directly). Call inside the request's spanning tx."""
    tx = _Tx(now, _op_token("intention", "put", ""))
    for name in BACKBONE_INTENTIONS:
        _h_intention_put(conn, {"name": name, "no_autolink": 1}, tx)
    _mint_events(conn, write_id, tx, rank_offset=rank_offset)


def _h_intention_rename(conn, args, tx):
    """rename: by intention_id or name; new_name required. Case-insensitive collision
    with ANOTHER intention is duplicate_name (self excluded). Only the name
    column changes: the membership rows and the no_autolink flag travel
    (membership is keyed by intention id), and a no_autolink=0 intention
    aliases under the new name automatically (the registry reads live rows).
    """
    row = _find_intention(conn, args)
    new_name = args.get("new_name")
    if not isinstance(new_name, str) or not new_name:
        raise VerbError(
            "validation_failed", "new_name is required (non-empty string)")
    sid = row["intention_id"]
    dup = conn.execute(
        "SELECT u.uuid AS intention_id FROM intentions i JOIN uuids u ON u.uuid_ordinal = i.intention_uuid_ordinal WHERE i.intention_name = ? AND i.intention_uuid_ordinal <> (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
        (new_name, sid)).fetchone()
    if dup is not None:
        raise VerbError(
            "duplicate_name",
            f"intention name {new_name!r} is taken (id {dup['intention_id']})")
    old = row["intention_name"]
    if old.casefold() != new_name.casefold():
        conn.execute(
            "UPDATE intentions SET intention_name = ?, updated = ? WHERE intention_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
            (new_name, tx.now, sid),
        )
        # visit 3 spin-out: the rename's post-image rides the SAME
        # family table (the new name + the traveling no_autolink --
        # rename touches only the name); replay
        # re-fires rename(uuid, new_name) off the snapshot
        idx = len(tx.revisions)
        _rev(tx, sid)  # the name row (SPEC 3.17)
        # walk 1 pass 3: the rename's post-image name rides historical_freeform
        tx.families[idx] = (_freeform_ordinal(conn, new_name), row["no_autolink"])
    fresh = conn.execute(
        "SELECT i.*, u.uuid AS intention_id FROM intentions i JOIN uuids u ON u.uuid_ordinal = i.intention_uuid_ordinal WHERE i.intention_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (sid,)).fetchone()
    return _intention_rec(fresh)


def _h_intention_detach(conn, args, tx):
    """detach: delete one chain membership, if present. Idempotent: the
    response carries detached true|false and a no-op still occupies its
    write id (mints no rows). An actual removal moves the owning chain's
    updated and mints the membership-event row UNDER THE INTENTION (the
    subject; identity-only since the Phase-3 condensation -- op +
    subject; SPEC 3.17) --
    the intention's entity row is untouched. (Ruling 2026-12-06: the
    intention is the subject in the mapping -- the chain-subject shape
    was an overlooked artifact of the tool surface's later build.)
    """
    row = _find_intention(conn, args)
    sid = row["intention_id"]
    chain = args.get("chain")
    if chain is None:
        raise VerbError("validation_failed", "detach requires a chain")
    crow = _resolve_chain_ref(conn, chain)
    cid = crow["chain_id"]
    exists = conn.execute(
        "SELECT 1 FROM chain_intention_map WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND intention_uuid_ordinal = "
        "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
        (cid, sid)).fetchone()
    if exists is not None:
        conn.execute(
            "DELETE FROM chain_intention_map WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND intention_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
            (cid, sid))
        conn.execute(
            "UPDATE chains SET updated = ? WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (tx.now, cid))
        # the membership event's SUBJECT is the intention (ruling
        # 2026-12-06); the visit-3 spin-out records the row and the
        # non-subject endpoint rides the family table (chain_uuid_ordinal --
        # the typed replay datum; the chain's name stays derivable)
        idx = len(tx.revisions)
        _rev(tx, sid)
        tx.families[idx] = (cid,)
        detached = True
    else:
        detached = False
    out = _intention_rec(row)
    out["detached"] = detached
    return out


def _h_intention_attach(conn, args, tx):
    """attach: add one chain membership, if absent. Idempotent: the
    response carries attached true|false and a no-op still occupies its
    write id (mints no rows). An actual addition moves the owning
    chain's updated and mints the membership-event row UNDER THE
    INTENTION (the subject, ruling 2026-12-06 -- symmetric with
    detach; identity-only since the Phase-3 condensation -- op +
    subject; SPEC 3.17) --
    the intention's entity row is untouched. The visit-3 spin-out
    records the row; the non-subject endpoint (chain_uuid_ordinal -- the typed
    replay datum) rides historical_chain_intention_map. (User ruling
    2026-12-06: any recorded op needs a visible tool surface -- the
    chain_put ride-along's attach mint hooks in, built the same day.)
    """
    row = _find_intention(conn, args)
    sid = row["intention_id"]
    chain = args.get("chain")
    if chain is None:
        raise VerbError("validation_failed", "attach requires a chain")
    crow = _resolve_chain_ref(conn, chain)
    cid = crow["chain_id"]
    exists = conn.execute(
        "SELECT 1 FROM chain_intention_map WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND intention_uuid_ordinal = "
        "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
        (cid, sid)).fetchone()
    if exists is None:
        conn.execute(
            "INSERT INTO chain_intention_map (chain_uuid_ordinal, intention_uuid_ordinal) "
            "VALUES (?, ?)", (_main_uuid_ordinal(conn, cid), _main_uuid_ordinal(conn, sid)))
        conn.execute(
            "UPDATE chains SET updated = ? WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (tx.now, cid))
        # the membership event's SUBJECT is the intention (ruling
        # 2026-12-06); the chain endpoint rides the family table
        idx = len(tx.revisions)
        _rev(tx, sid)
        tx.families[idx] = (cid,)
        attached = True
    else:
        attached = False
    out = _intention_rec(row)
    out["attached"] = attached
    return out


def _h_intention_move(conn, args, tx):
    """move: relocate chain membership(s) from the addressed SOURCE
    intention to a destination intention -- the membership-side mirror of
    blade_move (ruled 2026-12-06). The source is the addressed intention
    (id/name -- the membership being popped); `chain` is the mover (a chain
    id-or-name, or an ARRAY of them for a batch move); `to_intention` is the
    destination (id-or-name -- a NAME that does not resolve is MINTED,
    spawning an `intention / put` ride-along emitted BEFORE the move rows;
    an unresolvable ID stays not_found -- ids reference, they do not mint).
    Each moved chain detaches from the source and attaches to the
    destination; ONE `intention / move` row mints per chain (subject = the
    source intention; the two non-subject endpoints --
    chain_uuid_ordinal + to_intention_uuid_ordinal -- ride
    historical_intention_moves).

    Edges (ruled 2026-12-06):
      - to == from (source == destination): a TRUE NO-OP -- zero events,
        nothing bumped (the J1 shape); the response carries moved: 0.
      - a chain NOT under the source: DEFLECT (not_found) -- the call is
        acting on bad data. ATOMIC: one spanning tx, so a single bad chain
        fails the WHOLE call (rollback + deflection); no partial success
        ever lands. (A duplicate chain in the batch trips this: the second
        hit finds the chain no longer under the source.)
      - a chain ALREADY under the destination: non-blocking dedupe -- the
        detach leg runs, the attach leg no-ops; the move row still mints
        (no marker).
    """
    src = _find_intention(conn, args)
    sid = src["intention_id"]
    # the mover(s): a chain id-or-name, or an array of them
    chain = args.get("chain")
    if chain is None:
        raise VerbError("validation_failed", "move requires a chain")
    refs = chain if isinstance(chain, list) else [chain]
    if not refs:
        raise VerbError(
            "validation_failed", "move requires at least one chain")
    chains = [_resolve_chain_ref(conn, ref) for ref in refs]
    # the destination: id-or-name; a fresh name mints (the put ride-along)
    to = args.get("to_intention")
    if not isinstance(to, str) or not to:
        raise VerbError(
            "validation_failed",
            "move requires to_intention (an intention id or name)")
    dest = None
    if _UUID_RE.match(to):
        dest = conn.execute(
            "SELECT i.*, u.uuid AS intention_id FROM intentions i JOIN uuids u ON u.uuid_ordinal = i.intention_uuid_ordinal WHERE i.intention_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (to,)).fetchone()
        if dest is None:
            raise VerbError("not_found", f"to_intention {to} not found")
    else:
        dest = conn.execute(
            "SELECT i.*, u.uuid AS intention_id FROM intentions i JOIN uuids u ON u.uuid_ordinal = i.intention_uuid_ordinal WHERE i.intention_name = ?",
            (to,)).fetchone()
    # #1 to == from: a true no-op (zero events)
    if dest is not None and dest["intention_id"] == sid:
        out = _intention_rec(src)
        out["moved"] = 0
        return out
    # mint a fresh destination (the put ride-along, BEFORE the move rows)
    if dest is None:
        dest_id = new_uuid7()
        # walk 2 pass B: lockstep registration
        dest_ord = _main_uuid_ordinal(conn, dest_id)
        conn.execute(
            "INSERT INTO intentions (intention_uuid_ordinal, intention_name, no_autolink, "
            "created, updated) VALUES (?, ?, ?, ?, ?)",
            (dest_ord, to, 0, tx.now, tx.now))
        # the name-ref sync (user ruling 2026-12-25): directly after the
        # core mint, before the next row-generating step
        _sync_mint(conn, tx, dest_id, to)
        idx = len(tx.revisions)
        _rev(tx, dest_id, op=_op_token("intention", "put", ""))
        # walk 1 pass 3: the fresh destination's name rides historical_freeform
        tx.families[idx] = (_freeform_ordinal(conn, to), 0)
    else:
        dest_id = dest["intention_id"]
    # each chain: detach from the source, attach to the destination
    for crow in chains:
        cid = crow["chain_id"]
        under = conn.execute(
            "SELECT 1 FROM chain_intention_map WHERE chain_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "AND intention_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (cid, sid)).fetchone()
        if under is None:
            # #2 bad data: the chain is not under the source -> deflect
            raise VerbError(
                "not_found",
                f"chain {crow['chain_name']!r} is not mapped to intention "
                f"{src['intention_name']!r} - nothing to move")
        conn.execute(
            "DELETE FROM chain_intention_map WHERE chain_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "AND intention_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (cid, sid))
        conn.execute(
            "INSERT OR IGNORE INTO chain_intention_map (chain_uuid_ordinal, "
            "intention_uuid_ordinal) VALUES (?, ?)", (_main_uuid_ordinal(conn, cid), _main_uuid_ordinal(conn, dest_id)))
        conn.execute(
            "UPDATE chains SET updated = ? WHERE chain_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
            (tx.now, cid))
        # the move row: subject = the source intention; the two
        # non-subject endpoints (the mover + the destination) ride the
        # family table (the typed replay datum)
        idx = len(tx.revisions)
        _rev(tx, sid)
        tx.families[idx] = (cid, dest_id)
    out = _intention_rec(src)
    out["moved"] = len(chains)
    return out


def _h_intention_delete(conn, args, tx):
    """delete: while member chains OR ruling parents exist, reject
    not_empty (count + a few names per check; nothing is deleted);
    otherwise delete the row. Returns the deleted record + the minted
    write id.
    """
    row = _find_intention(conn, args)
    sid, sname = row["intention_id"], row["intention_name"]
    members = [
        r["chain_name"] for r in conn.execute(
            "SELECT c.chain_name FROM chain_intention_map m "
            "JOIN chains c ON c.chain_uuid_ordinal = m.chain_uuid_ordinal "
            "WHERE m.intention_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "ORDER BY c.chain_name COLLATE NOCASE",
            (sid,))
    ]
    if members:
        n = len(members)
        few = ", ".join(repr(x) for x in members[:3])
        more = f" and {n - 3} more" if n > 3 else ""
        raise VerbError(
            "not_empty",
            f"intention {sname!r} is not empty: {n} member chain(s): "
            f"{few}{more}")
    # the ruling-parent gate (user ruling 2026-12-18): intentions are
    # valid ruling carriers, so ruling parents block deletion too --
    # the cascade trigger set stays EXACTLY the three delete verbs
    # (a gated intention never dies by delete; its rulings must be
    # detached or moved off first). An empty pen stays deletable; the
    # next orphanage re-mints it (lookup-then-birth).
    ruling_parents = [
        r["ruling_name"] for r in conn.execute(
            "SELECT ru.ruling_name FROM reblades rb "
            "JOIN rulings ru ON ru.ruling_uuid_ordinal = rb.dst_uuid_ordinal "
            "WHERE rb.src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
            "AND rb.reblade_kind_ordinal = ? "
            "ORDER BY ru.ruling_name COLLATE NOCASE",
            (sid, _kind_ordinal(conn, RULED_AT)))
    ]
    if ruling_parents:
        n = len(ruling_parents)
        few = ", ".join(repr(x) for x in ruling_parents[:3])
        more = f" and {n - 3} more" if n > 3 else ""
        raise VerbError(
            "not_empty",
            f"intention {sname!r} is not empty: {n} ruling parent(s): "
            f"{few}{more}")
    rec = _intention_rec(row)
    conn.execute("DELETE FROM intentions WHERE intention_uuid_ordinal = "
                 "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (sid,))
    tx.deleted.add(sid)
    # the deleted row claims ONE forensic event (the J6 precedent:
    # identity-only since the Phase-3 condensation -- op + subject;
    # replay re-fires the delete by uuid; the 2026-12-01
    # full-bijection ruling closes the step-27 violator in this shape)
    _rev(tx, sid, op=_op_token("intention", "delete", ""))
    return rec


# ------------------------------------------------------------------- ruling
#
# The ruling verb family (ruled 2026-12-03): parent -> ruling `ruled-at`
# edges, the fourth ordering axis (the LIVE ruling_order table -- the
# sidecar twin is RETIRED AND DROPPED, user rulings 2026-12-26 passes
# 1-5: tail-only seating is derivable, the parentage events ride the
# admin log), and the orphan rescue.
# Rulings are never autolink targets; the only ruled-at edge ops live in
# this family plus the structural verbs (the reblade closure rejects the
# kind on the public reblade surface: protected_kind). NO state-machine
# logic of any kind: `state` is a plain value; force1 is the sole death
# gate.


# A ruling's parent space: chain / blade / open_item / intention (a
# ruling is not a valid parent; blades have no name -- single
# unambiguous resolution; intentions became valid ruling carriers,
# user ruling 2026-12-18).
_PARENT_SPACES = (
    ("chain", "chains"),
    ("blade", "blades"),
    ("open_item", "open_items"),
    ("intention", "intentions"),
)


def _resolve_parent(conn, uuid):
    """A ruling-parent uuid -> its parent space, or None (unresolvable, or
    a ruling / other entity -- rulings are not valid parents)."""
    for space, table in _PARENT_SPACES:
        idcol = {"chains": "chain_id",
                 "open_items": "open_item_id",
                 "intentions": "intention_id",
                 "blades": "blade_id"}.get(table, "id")
        if table == "open_items":
            # walk 2 pass A: ordinal address, uuid-gated (side-effect-free)
            probe = ("SELECT 1 FROM open_items o WHERE "
                     "o.open_item_uuid_ordinal = "
                     "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)")
        elif table == "intentions":
            # walk 2 pass B: the same shape
            probe = ("SELECT 1 FROM intentions i WHERE "
                     "i.intention_uuid_ordinal = "
                     "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)")
        elif table == "chains":
            # walk 2 pass C: the same shape
            probe = ("SELECT 1 FROM chains c WHERE "
                     "c.chain_uuid_ordinal = "
                     "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)")
        elif table == "blades":
            # walk 2 pass D: the same shape
            probe = ("SELECT 1 FROM blades b WHERE "
                     "b.blade_uuid_ordinal = "
                     "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)")
        else:
            probe = f"SELECT 1 FROM {table} WHERE {idcol} = ?"
        if conn.execute(probe, (uuid,)).fetchone() is not None:
            return space
    return None


def _check_parents(conn, parents, what="parents"):
    """The `parents` param: a UUID-only array, >= 1, deduped silently,
    each entry resolving to a chain / blade / open item / intention."""
    if not isinstance(parents, list) or not parents:
        raise VerbError(
            "validation_failed",
            f"{what} is required (a non-empty array of parent uuids)")
    seen, out = set(), []
    for p in parents:
        if not isinstance(p, str) or not _UUID_RE.match(p):
            raise VerbError(
                "validation_failed", f"{what} entries must be uuid strings")
        if p in seen:
            continue  # dedupe silently
        if _resolve_parent(conn, p) is None:
            raise VerbError(
                "not_found",
                f"parent {p} does not resolve to a chain, blade, open item, or intention")
        seen.add(p)
        out.append(p)
    return out


def _ruling_check_state(conn, state):
    """state validates against the ruling_states register (a plain value:
    no terminality, no transition guards). None = absent (the default
    applies on mint only)."""
    if state is None:
        return None
    if not isinstance(state, str):
        raise VerbError("validation_failed", "state must be a string")
    if conn.execute(
        "SELECT 1 FROM ruling_states WHERE ruling_state = ?", (state,)
    ).fetchone() is None:
        known = [r["ruling_state"] for r in conn.execute(
            "SELECT ruling_state FROM ruling_states ORDER BY ruling_state")]
        raise VerbError(
            "validation_failed", f"unknown state {state!r} (known: {known})")
    return state


def _parent_list(conn, parent_id):
    """A parent's live rulings in slot order (ruling_order ruling_pos)."""
    # walk 2 pass E: the ruling side renders as uuid strings; the parent
    # is uuid-gated (pass C's shape)
    return [r["ruling_id"] for r in conn.execute(
        "SELECT g.uuid AS ruling_id FROM ruling_order o "
        "JOIN uuids g ON g.uuid_ordinal = o.ruling_uuid_ordinal "
        "WHERE o.parent_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
        "ORDER BY o.ruling_pos",
        (parent_id,))]


def _ruling_parents(conn, rid):
    """A ruling's live parents (its slots across parents, deterministic
    slot order)."""
    # walk 2 pass E: the parent side renders as uuid strings via the
    # uuids registry (the shared polymorphic namespace)
    return [r["parent_id"] for r in conn.execute(
        "SELECT p.uuid AS parent_id FROM ruling_order o "
        "JOIN uuids p ON p.uuid_ordinal = o.parent_uuid_ordinal "
        "WHERE o.ruling_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
        "ORDER BY o.ruling_pos, p.uuid", (rid,))]


def _rebuild_ruling_order(conn, parent_id, ruling_ids):
    """Re-establish gapless 0..n-1 order for a parent (the ruling-order
    twin of _rebuild_order)."""
    # walk 2 pass E: BOTH sides are ordinals (lockstep-cached; the
    # _rebuild_order precedent)
    pord = _main_uuid_ordinal(conn, parent_id)
    conn.execute("DELETE FROM ruling_order WHERE parent_uuid_ordinal = ?", (pord,))
    for pos, rid in enumerate(ruling_ids):
        conn.execute(
            "INSERT INTO ruling_order (parent_uuid_ordinal, ruling_uuid_ordinal, ruling_pos) VALUES (?, ?, ?)",
            (pord, _main_uuid_ordinal(conn, rid), pos))


def _ruled_at_edge(conn, parent_id, rid, now):
    """Mint the parent -> ruling ruled-at edge. DISK-ONLY (no history
    rows: replay re-fires the ruling verb). Idempotent; returns 1 iff
    freshly minted."""
    ordinal = _kind_ordinal(conn, RULED_AT)
    cur = conn.execute(
        "INSERT OR IGNORE INTO reblades (src_uuid_ordinal, dst_uuid_ordinal, reblade_kind_ordinal, "
        "note, created) VALUES (?, ?, ?, NULL, ?)",
        (_main_uuid_ordinal(conn, parent_id),
        _main_uuid_ordinal(conn, rid), ordinal, now))
    return cur.rowcount


def _ruling_response(conn, row, parents, orphaned=None):
    """A ruling-verb response: the record's fields (created/updated ISO)
    + the post-verb live parents; `orphaned` (detach only) names the
    holding pen when the rescue fired. The state slot is the register's
    ORDINAL (normalization pass 2) -- rendered under the API's "state"
    key as its VALUE via a direct register read (the read direction
    needs no cache; the register is tiny)."""
    out = {}
    for k in row.keys():
        v = row[k]
        if v is None:
            continue
        if k == "ruling_uuid_ordinal":
            continue  # the storage ordinal never leaks (walk 2 pass E)
        if k == "ruling_state_ordinal":
            out["state"] = conn.execute(
                "SELECT ruling_state FROM ruling_states "
                "WHERE ruling_state_ordinal = ?", (v,)).fetchone()[0]
            continue
        out[("name" if k == "ruling_name" else ("body" if k == "ruling_body" else k))] = (
            ns_to_iso(v) if k in ("created", "updated") else v)
    out["parents"] = parents
    if orphaned is not None:
        out["orphaned"] = orphaned
    return out


def _ruling_cascade(conn, dying_parents):
    """The ruling cascade (ruled 2026-12-03): the trigger set is EXACTLY
    the three delete verbs (chain_delete / blade_delete / open_item
    delete). A dying parent's ruling_order slots die with it (the
    polymorphic parent has no FK); a child ruling whose live parents all
    died dies too -- its row, its OUTGOING reblades, and its slots:
    INHERENT, UNCLAIMED, re-derived on replay (the subject row stays the
    parent's own forensic row). Incoming reblades of OTHER kinds on a
    dying ruling are preserved per the general rule. Call BEFORE the
    dying parents' outgoing reblades (the ruled-at edges) are deleted.
    Returns the killed child rulings (uuid + name) for the response."""
    if not dying_parents:
        return []
    for p in dying_parents:
        # walk 2 pass E: uuid-gated ordinal address
        conn.execute("DELETE FROM ruling_order WHERE parent_uuid_ordinal = "
                     "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (p,))
    killed = []
    seen = set()
    for r in conn.execute(
            "SELECT DISTINCT g.uuid AS ruling_id, r.ruling_name FROM rulings r "
            "JOIN uuids g ON g.uuid_ordinal = r.ruling_uuid_ordinal "
            "JOIN reblades rb ON rb.dst_uuid_ordinal = g.uuid_ordinal "
            "AND rb.reblade_kind_ordinal = ? "
            "WHERE rb.src_uuid_ordinal IN ("
            "SELECT uuid_ordinal FROM uuids WHERE uuid IN ("
            + ",".join("?" * len(dying_parents)) + "))",
            (_kind_ordinal(conn, RULED_AT), *dying_parents)):
        if r["ruling_id"] in seen:
            continue
        seen.add(r["ruling_id"])
        rest = conn.execute(
            "SELECT COUNT(*) c FROM ruling_order WHERE ruling_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
            (r["ruling_id"],)).fetchone()["c"]
        if rest == 0:  # every live parent died: the ruling dies with them
            # walk 2 pass F: the reblade endpoints are ordinals; the sweep
            # is uuid-gated; the rulings DELETE is uuid-gated -- the slots are
            # already swept above (the sweep-first discipline the bare FK
            # requires)
            conn.execute("DELETE FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (r["ruling_id"],))
            conn.execute("DELETE FROM rulings WHERE ruling_uuid_ordinal = "
                         "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                         (r["ruling_id"],))
            killed.append({"ruling_id": r["ruling_id"], "name": r["ruling_name"]})
    return killed


def _host_rulings(conn, tx, host_id, entries):
    """The host-side `rulings` array (ruled 2026-12-03, §4.2) on
    chain_put / blade_insert / open_item put: entries upserted by NAME
    (the put side: rulings are created by name; the ruling put's
    `parents` array is the UUID side). Each FRESH entry = one
    `ruling / put / full` ride-along row (identity-only: op + subject; the
    content rides the family row) FOLLOWING the host's primary row
    (array order) + a disk-only host -> ruling
    ruled-at edge + a host ruling_order slot. An EXISTING entry claims
    its history row on EITHER face changing (the _intention_entries
    precedent; the uniform-shape fix, user ruling 2026-12-27): a
    state/body change (content), a FRESH host edge (parentage -- the
    unchanged entry + fresh-edge case claims `ruling / put / parent`,
    mirroring the standalone parent-gain), or both; only an entry with
    NEITHER change is the deduped idempotent upsert (zero rows). The
    parentage face of a fresh edge is ONE admin row (the gained parent
    = the host, extra NULL) anchored on the entry's OWN row (every
    fresh-edge entry claims one now -- the block-anchor fallback is
    gone); the host's full-list snapshot is retired. Returns the
    upserted rulings (uuid + name)."""
    if not isinstance(entries, list):
        raise VerbError("validation_failed", "rulings must be an array")
    out = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise VerbError(
                "validation_failed", "each ruling entry must be an object with 'name'")
        name = entry.get("name")
        _need_str(name, "ruling name")
        state = _ruling_check_state(conn, entry.get("state"))
        body = entry.get("body")
        if body is not None and not isinstance(body, str):
            raise VerbError("validation_failed", "body must be a string")
        row = conn.execute(
            "SELECT r.*, g.uuid AS ruling_id FROM rulings r "
            "JOIN uuids g ON g.uuid_ordinal = r.ruling_uuid_ordinal "
            "WHERE r.ruling_name = ?", (name,)).fetchone()
        if row is None:
            rid = new_uuid7()
            # walk 2 pass E: lockstep registration -- the new ruling's uuid
            # seats in the registry before the row references it
            rid_ord = _main_uuid_ordinal(conn, rid)
            conn.execute(
                "INSERT INTO rulings (ruling_uuid_ordinal, ruling_name, ruling_state_ordinal, ruling_body, created, updated) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (rid_ord, name, _ruling_state_ordinal(conn, state or "active"),
                 body, tx.now, tx.now))
            # the ride-along: a first appearance is a change (array order)
            idx = len(tx.revisions)
            _rev(tx, rid, op=_ruling_put_token("full"))
            tx.families[idx] = _ruling_family_row(conn, conn.execute(
                "SELECT * FROM rulings WHERE ruling_uuid_ordinal = ?",
                (rid_ord,)).fetchone())
            entry_idx = idx
            final_name = name
        else:
            rid, final_name = row["ruling_id"], row["ruling_name"]
            entry_idx = None
            changed = []
            if state is not None:
                ru_state_ord = _ruling_state_ordinal(conn, state)
                if row["ruling_state_ordinal"] != ru_state_ord:
                    changed.append(("ruling_state_ordinal", ru_state_ord))
            if body is not None and row["ruling_body"] != body:
                changed.append(("ruling_body", body))
            # the host edge's freshness -- determined REGARDLESS of
            # content change: a parent-gain is a change in its own
            # right (the uniform-shape fix, user ruling 2026-12-27:
            # the unchanged-entry + fresh-edge case claims its OWN
            # `ruling / put / parent` row, mirroring the standalone
            # parent-gain -- the zero-history-row block-anchor shape
            # is gone)
            edge_pre_exists = conn.execute(
                "SELECT 1 FROM reblades WHERE src_uuid_ordinal = ? "
                "AND dst_uuid_ordinal = ? AND reblade_kind_ordinal = ?",
                (_main_uuid_ordinal(conn, host_id),
                 _main_uuid_ordinal(conn, rid),
                 _kind_ordinal(conn, RULED_AT))).fetchone() is not None
            if changed or not edge_pre_exists:
                if changed:
                    cols = ", ".join(c + " = ?" for c, _ in changed)
                    conn.execute(
                        f"UPDATE rulings SET {cols}, updated = ? "
                        "WHERE ruling_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                        [v for _, v in changed] + [tx.now, rid])
                # the claimed row's token (op-token shape rule):
                # content + parent-gain -> FULL; content only ->
                # BODY; parent-gain only -> PARENT. The family row
                # rides a CONTENT claim only (a parent-gain claims
                # no content snapshot).
                variant = ("full" if not edge_pre_exists else "body") if changed else "parent"
                entry_idx = len(tx.revisions)
                tx.revisions.append((_ruling_put_token(variant), rid))
                if changed:
                    tx.families[entry_idx] = _ruling_family_row(conn, conn.execute(
                        "SELECT * FROM rulings WHERE ruling_uuid_ordinal = "
                        "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                        (rid,)).fetchone())
        # the host edge + slot: disk-only; a FRESH edge's gained-parent
        # row rides the ADMIN log anchored on the entry's OWN row
        # (every fresh-edge entry claims one now -- user ruling
        # 2026-12-27)
        if _ruled_at_edge(conn, host_id, rid, tx.now):
            _rebuild_ruling_order(
                conn, host_id, _parent_list(conn, host_id) + [rid])
            tx.admin_ruling(host_id, None, anchor_idx=entry_idx)
        out.append({"ruling_id": rid, "name": final_name})
    return out


def _find_ruling(conn, args):
    """Ruling id/name addressing (put + move/detach/delete): ruling_id takes
    precedence and must agree with a supplied name; both missing is
    not_found."""
    i = args.get("ruling_id")
    n = args.get("name")
    if i is not None:
        if not isinstance(i, str) or not _UUID_RE.match(i):
            raise VerbError("validation_failed", "ruling_id must be a uuid string")
        row = conn.execute(
            "SELECT r.*, g.uuid AS ruling_id FROM rulings r "
            "JOIN uuids g ON g.uuid_ordinal = r.ruling_uuid_ordinal "
            "WHERE r.ruling_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (i,)).fetchone()
        if row is None:
            raise VerbError("not_found", f"ruling {i} not found")
        if n is not None:
            _need_str(n, "name")
            if row["ruling_name"].casefold() != n.casefold():
                raise VerbError(
                    "validation_failed",
                    f"name {n!r} does not match ruling {i} "
                    f"(current name {row['ruling_name']!r})")
        return row
    if n is not None:
        _need_str(n, "name")
        row = conn.execute(
            "SELECT r.*, g.uuid AS ruling_id FROM rulings r "
            "JOIN uuids g ON g.uuid_ordinal = r.ruling_uuid_ordinal "
            "WHERE r.ruling_name = ?", (n,)).fetchone()
        if row is None:
            raise VerbError("not_found", f"ruling {n!r} not found")
        return row
    raise VerbError("not_found", "ruling requires ruling_id or name")


def _ruling_family_row(conn, row):
    """The historical_rulings payload for a put that claims this
    ruling's row (ruled 2026-12-18, wide snapshot -- the open_item
    precedent): the COMPLETE POST-PUT image of the row's content
    columns (ruling_name / ruling_state_ordinal / ruling_body) as they stand AFTER the put, whether
    or not this put touched them -- the recorded datum is the state
    after the verb, not the delta. A clear records NULL. id / created
    / updated are not recorded (the anchor row carries the uuid +
    created; updated is the machine-timestamp sidekick). Replay re-
    fires the put with the snapshot's columns supplied; the live
    verb's presence-masked diffing absorbs the unchanged columns and
    reproduces exactly the changed ones.

    Walk 1 pass 6 (ruled 2026-12-19): the snapshot is NORMALIZED -- the
    name + body ride historical_freeform as verb-aware ordinals (NULL
    stays NULL); state stays on its seeded register."""
    def _ord(v):
        return _freeform_ordinal(conn, v) if v is not None else None
    return (_ord(row["ruling_name"]), row["ruling_state_ordinal"],
            _ord(row["ruling_body"]))


def _h_ruling(conn, args, tx):
    """The ruling tool (the 21st tool, ruled 2026-12-03): the write
    surface for the ruling space. Actions: put | move | detach | delete.
    Every call occupies one write id; a no-op put mints no rows and
    bumps nothing, as a found open_item put does."""
    action = args.get("action")
    if action not in ("put", "move", "detach", "delete"):
        raise VerbError(
            "unsupported_action",
            f"unsupported ruling action {action!r} - supported: put, move, "
            "detach, delete")
    if action == "put":
        return _h_ruling_put(conn, args, tx)
    if action == "move":
        return _h_ruling_move(conn, args, tx)
    if action == "detach":
        return _h_ruling_detach(conn, args, tx)
    return _h_ruling_delete(conn, args, tx)


def _h_ruling_put(conn, args, tx):
    """put: {name, state?, body?, parents[]} -- presence-masked upsert by
    name (open_item style; a nameless put can never mint); parents =
    UUID-only array, deduped silently, each a chain / blade / open item
    / intention
    -- REQUIRED on a fresh mint, optional on an update (ruled
    2026-12-04: a found ruling already has at least one parent
    established; supplied = upserts fresh edges, absent = no parent
    change). Fresh = ONE primary history row; a row-changing update (a
    content column OR a gained parent) = ONE row; a no-op = ZERO rows
    -- rows are IDENTITY-ONLY since the condensation (op + subject; no
    field/old/new value slots -- the payloads live in the family table
    + the twin). Parent edges are DISK-ONLY
    ruled-at reblades (unclaimed; replay re-fires the put); a gained
    parent appends a ruling_order slot. The recording redesign
    (2026-12-20), revised by user ruling 2026-12-26: the put's
    parentage face is ONE ADMIN row per GAINED parent (parent + extra
    NULL -- the detach shape; the twin's placement face with its
    derivable pos is RETIRED), anchored on the put's own history row;
    the historical_rulings family payload is set ONLY when the body is
    involved (a fresh mint always; a content change) -- a parents-only
    put's history row claims NO family row. Each row records its
    QUALIFIED token (op-qualifier phase 1, ruled 2026-12-24): full =
    the fresh mint, body = a content change, parent = a parents-only
    gain. `updated` bumps only on an
    actual content change (parentage is not content). No state-machine
    logic: state is a plain value against the ruling_states register,
    default active on mint."""
    name = args.get("name")
    if name is not None:
        if not isinstance(name, str):
            raise VerbError("validation_failed", "name must be a string")
        if not name:
            name = None  # hard guard: an empty name is a missing name
    i = args.get("ruling_id")
    if i is not None and not isinstance(i, str):
        raise VerbError("validation_failed", "ruling_id must be a uuid string")
    if name is None and i is None:
        raise VerbError("validation_failed", "ruling put requires ruling_id or name")
    state = _ruling_check_state(conn, args.get("state"))
    body = args.get("body")
    if body is not None and not isinstance(body, str):
        raise VerbError("validation_failed", "body must be a string")

    row = None
    if i is not None:
        row = conn.execute(
            "SELECT r.*, g.uuid AS ruling_id FROM rulings r "
            "JOIN uuids g ON g.uuid_ordinal = r.ruling_uuid_ordinal "
            "WHERE r.ruling_uuid_ordinal = "
            "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (i,)).fetchone()
        if row is None:
            raise VerbError("not_found", f"ruling_id {i} does not resolve to a ruling")
        if name is not None and row["ruling_name"].casefold() != name.casefold():
            # an id-addressed put is not a rename: name is the creation key
            raise VerbError(
                "validation_failed",
                f"ruling_id {i} is named {row['ruling_name']!r}, not {name!r}")
    elif name is not None:
        row = conn.execute(
            "SELECT r.*, g.uuid AS ruling_id FROM rulings r "
            "JOIN uuids g ON g.uuid_ordinal = r.ruling_uuid_ordinal "
            "WHERE r.ruling_name = ?", (name,)).fetchone()

    # `parents` (ruled 2026-12-04): REQUIRED on a fresh mint (a
    # free-floating ruling cannot exist); OPTIONAL on an update -- a
    # found ruling already has at least one parent established (supplied
    # = upserts fresh edges; absent = no parent change).
    if row is not None and args.get("parents") is None:
        parents = []
    else:
        parents = _check_parents(conn, args.get("parents"))

    if row is None:
        # Mint: always through a non-empty name. ONE primary row -- a
        # first appearance is a change.
        rid = new_uuid7()
        final_state = state if state is not None else "active"
        # walk 2 pass E: lockstep registration -- the new ruling's uuid
        # seats in the registry before the row references it
        rid_ord = _main_uuid_ordinal(conn, rid)
        conn.execute(
            "INSERT INTO rulings (ruling_uuid_ordinal, ruling_name, ruling_state_ordinal, ruling_body, created, updated) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (rid_ord, name, _ruling_state_ordinal(conn, final_state), body, tx.now, tx.now))
        fresh_idx = len(tx.revisions)
        # the qualified token (op-qualifier phase 1, shape rule): a
        # fresh mint provides content + the REQUIRED parents -> the
        # footprint is history + family + twin = FULL. Recorded
        # explicitly, not via tx.op.
        _rev(tx, rid, op=_ruling_put_token("full"))
        created, row_changed = True, False
    else:
        rid = row["ruling_id"]
        created = False
        changed = []
        if state is not None:
            ru_state_ord = _ruling_state_ordinal(conn, state)
            if row["ruling_state_ordinal"] != ru_state_ord:
                changed.append(("ruling_state_ordinal", ru_state_ord))
        if body is not None and row["ruling_body"] != body:
            changed.append(("ruling_body", body))
        if changed:
            cols = ", ".join(c + " = ?" for c, _ in changed)
            conn.execute(
                f"UPDATE rulings SET {cols}, updated = ? "
                "WHERE ruling_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)",
                [v for _, v in changed] + [tx.now, rid])
        row_changed = bool(changed)

    # Parent edges: DISK-ONLY (no history rows). A slot is appended per
    # FRESH edge; a gained parent changes the ruling's state (parentage)
    # -- when the rulings row itself did not change, the update still
    # claims its ONE history row (identity-only: op + subject).
    fresh_parents = []
    for p in parents:
        if _ruled_at_edge(conn, p, rid, tx.now):
            _rebuild_ruling_order(
                conn, p, _parent_list(conn, p) + [rid])
            fresh_parents.append(p)
    o1_idx = None
    if not created and (row_changed or fresh_parents):
        o1_idx = len(tx.revisions)
        # the qualified token follows the SHAPE (op-token shape rule:
        # the token IS the recording footprint): content + parent-gain
        # -> history + family + twin = FULL; content only -> history +
        # family = BODY; parent-gain only -> history + twin = PARENT.
        if row_changed and fresh_parents:
            variant = "full"
        elif row_changed:
            variant = "body"
        else:
            variant = "parent"
        tx.revisions.append((_ruling_put_token(variant), rid))

    fresh = conn.execute(
        "SELECT r.*, g.uuid AS ruling_id FROM rulings r "
        "JOIN uuids g ON g.uuid_ordinal = r.ruling_uuid_ordinal "
        "WHERE r.ruling_uuid_ordinal = "
        "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (rid,)).fetchone()
    # the content row's family payload -- the complete post-put image
    # (wide snapshot) -- ONLY when the body is involved: a fresh row
    # (the name guarantees it) or a content change. A parents-only
    # update claims NO family row (the redesign: historical_rulings = 0;
    # the parentage face rides the admin gained-parent rows below --
    # user ruling 2026-12-26).
    if created:
        tx.families[fresh_idx] = _ruling_family_row(conn, fresh)
    elif o1_idx is not None and row_changed:
        tx.families[o1_idx] = _ruling_family_row(conn, fresh)
    # the parentage face (user ruling 2026-12-26): ONE admin row per
    # GAINED parent (the 2026-12-20 event semantics carry -- supplying a
    # parent the ruling already sits under records nothing), anchored on
    # the put's own history row; the twin's placement face (with its
    # derivable pos) is retired. A no-op put (no row) records nothing --
    # never-neither holds: history=1 implies the content row or the
    # admin rows carry.
    if created:
        admin_anchor = fresh_idx
    elif o1_idx is not None:
        admin_anchor = o1_idx
    else:
        admin_anchor = None
    if admin_anchor is not None:
        for p in fresh_parents:
            tx.admin_ruling(p, None, anchor_idx=admin_anchor)
    out = {}
    for k, v in _bare(fresh).items():
        if k == "ruling_uuid_ordinal":
            continue  # the storage ordinal never leaks (walk 2 pass E)
        if k == "ruling_state_ordinal":
            out["state"] = conn.execute(
                "SELECT ruling_state FROM ruling_states "
                "WHERE ruling_state_ordinal = ?", (v,)).fetchone()[0]
        else:
            out[("name" if k == "ruling_name" else ("body" if k == "ruling_body" else k))] = v
    if i is None:
        out["created"] = created
    out["parents"] = _ruling_parents(conn, rid)
    return out


def _h_ruling_move(conn, args, tx):
    """move: {id/name, to_parent} -- the 1:1 parentage transfer (the
    sole-parent re-parent; the batch remove-then-add footgun on the
    public reblade surface is gone with the reblade closure). ONE row
    claims the transfer (op `ruling / move` -- the BASE token, user
    ruling 2026-12-26 pass 2: every move writes the SAME footprint, the
    admin row; identity-only: op + subject); the old edge dies, the new
    edge is minted (both disk-only), the slots swap, and the rulings row
    is UNMODIFIED (parentage is not content: no updated bump). The
    recording (2026-12-20 redesign, revised by user ruling 2026-12-26):
    the transfer records ONE historical_ruling_admin row (parent =
    moved-from, extra = moved-to) -- the twin REORDER SET is RETIRED
    (the departed parent's gapless renumbering re-derives on replay by
    re-firing the verb); the moved-to parent is always a tail append and
    never reorders. ZERO historical_reblades rows. The cascade is NEVER
    invoked -- a transfer is not a death. Requires EXACTLY ONE live
    parent (a multi-parent transfer has no single old parent); a move
    onto the current parent is a true no-op (zero events, no order
    churn)."""
    row = _find_ruling(conn, args)
    rid, rname = row["ruling_id"], row["ruling_name"]
    to_parent = args.get("to_parent")
    if not isinstance(to_parent, str) or not to_parent:
        raise VerbError("validation_failed", "to_parent is required (a parent uuid)")
    if _resolve_parent(conn, to_parent) is None:
        raise VerbError(
            "not_found",
            f"parent {to_parent} does not resolve to a chain, blade, open item, or intention")
    live = _ruling_parents(conn, rid)
    if len(live) != 1:
        raise VerbError(
            "validation_failed",
            f"ruling {rname!r} has {len(live)} live parent(s); move is a "
            "1:1 parentage transfer and requires exactly one")
    old_parent = live[0]
    if to_parent == old_parent:
        # true no-op (2026-12-01 ruling): the disk has not changed, so
        # there is literally nothing to record.
        return _ruling_response(conn, row, [old_parent])
    # (the reorder gate is RETIRED -- user ruling 2026-12-26, pass 2:
    # the transfer's recording is the admin row + the verb's mechanics;
    # the departed parent's gapless renumbering re-derives on replay.)
    conn.execute(
        "DELETE FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND dst_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
        "AND reblade_kind_ordinal = ?",
        (old_parent, rid, _kind_ordinal(conn, RULED_AT)))
    _ruled_at_edge(conn, to_parent, rid, tx.now)
    _rebuild_ruling_order(
        conn, old_parent, [x for x in _parent_list(conn, old_parent) if x != rid])
    _rebuild_ruling_order(
        conn, to_parent, _parent_list(conn, to_parent) + [rid])
    # user ruling 2026-12-26 (pass 2): the BASE token -- every move
    # writes the SAME footprint (the admin row), so the qualified pair
    # is dead under the shape rule.
    _rev(tx, rid, op=_op_token("ruling", "move", ""))
    # the admin row (the recording redesign replaces the retired
    # note-on-historical_reblades move datum): the moved-from parent
    # rides `parent`, the moved-to `extra`; anchored on the move row
    # (the block anchor).
    tx.admin_ruling(old_parent, to_parent)
    return _ruling_response(conn, row, [to_parent])


def _h_ruling_detach(conn, args, tx):
    """detach: {id/name, parents[]} -- pops the ruling off the listed
    parents WITHOUT destruction; ONE history row per detach call (the
    2026-12-20 recording redesign: the per-parent fan-out lives in the
    admin rows, not the history rows); a listed parent that is not live
    is a no-op pop (nothing to detach: no row, no admin row, no error).
    The rulings row is UNMODIFIED (no updated bump). The recording
    redesign (2026-12-20), revised by user ruling 2026-12-26 (pass 3):
    each popped parent ALSO records ONE historical_ruling_admin row
    (parent = popped, extra NULL); the BASE token `ruling / detach`
    (every detach writes the SAME footprint) -- the twin REORDER SET is
    RETIRED (each popped parent's gapless renumbering re-derives on
    replay by re-firing the verb); ZERO historical_reblades rows. The ORPHAN
    RESCUE (ruled 2026-12-03; the pen migrated to an intention, user
    ruling 2026-12-18): a detach that would leave zero live
    parents, in the one spanning tx, in this emission order -- (1)
    intention_put the server constant `Orphaned Rulings` (a row
    only on the first-ever orphanage: op `intention / put`, seeded
    no_autolink=1, the name riding the family row; a true no-op
    thereafter; a user intention bearing the name is adopted via the
    lookup); (2) the PREEMPTIVE put onto the pen (op `ruling / put / parent`
    -- a parent-gain, recorded as a put with its own history row + a pen
    gained-parent admin row anchored on it; user ruling 2026-12-26) + the
    edge + the pen's slot --
    minted ONLY on an actual parent-gain (a fresh pen, or an existing
    pen that is not already a live parent; the edge + slot of an
    already-live pen stand and are not re-minted); (3) the bulk detach
    rows + admin rows. R is never parentless at any point (the pen is
    gained BEFORE the old parents pop; the would-orphan condition is
    state-derivable at the boundary: replay re-derives the rescue
    identically). The admin rows ride the detach row's anchor. REFUSAL:
    popping the pen as the SOLE live parent (the
    rescue would cancel the detach) -- not_empty-shaped, deflected like
    every guard refusal; the response routes to ruling delete force1
    (the sole death gate)."""
    row = _find_ruling(conn, args)
    rid, rname = row["ruling_id"], row["ruling_name"]
    listed = _check_parents(conn, args.get("parents"))
    live = _ruling_parents(conn, rid)
    live_set = set(live)
    detached = [p for p in listed if p in live_set]
    post = [p for p in live if p not in set(detached)]

    o_row = conn.execute(
        "SELECT u.uuid AS intention_id FROM intentions i "
        "JOIN uuids u ON u.uuid_ordinal = i.intention_uuid_ordinal "
        "WHERE i.intention_name = ?", (ORPHAN_PEN,)
    ).fetchone()
    if o_row is not None and live == [o_row["intention_id"]] and o_row["intention_id"] in detached:
        raise VerbError(
            "not_empty",
            f"ruling {rname!r} is held by {ORPHAN_PEN!r} as its sole "
            "live parent: a detach cannot pop it (the rescue would "
            "re-add it) -- with exactly one parent, ruling delete "
            "force1 is the verb that finishes the job")

    rescue = not post
    orphaned_id = None
    rescue_row = False  # the pen actually GAINED the ruling
    if rescue:
        if o_row is None:
            # (1) the first-ever orphanage: the holding pen is born; its
            # row (family intention / put) precedes the edge that
            # references it (the emission-order principle). Seeded
            # no_autolink=1 (the backbone pattern).
            orphaned_id = new_uuid7()
            # walk 2 pass B: lockstep registration (the constant
            # pen name registers like any other value)
            orphaned_ord = _main_uuid_ordinal(conn, orphaned_id)
            conn.execute(
                "INSERT INTO intentions (intention_uuid_ordinal, intention_name, no_autolink, "
                "created, updated) VALUES (?, ?, 1, ?, ?)",
                (orphaned_ord, ORPHAN_PEN, tx.now, tx.now))
            idx = len(tx.revisions)
            _rev(tx, orphaned_id, op=_op_token("intention", "put", ""))
            # uniform: the token IS the family; walk 1 pass 3: the
            # constant pen name rides historical_freeform like any value
            tx.families[idx] = (_freeform_ordinal(conn, ORPHAN_PEN), 1)
            rescue_row = True  # a fresh pen is by definition a parent-gain
        else:
            orphaned_id = o_row["intention_id"]  # a true no-op: zero rows
            rescue_row = orphaned_id not in live_set  # already live: no gain
        if rescue_row:
            # (2) the preemptive put (the recording redesign, 2026-12-20,
            # revised by user ruling 2026-12-26): a parent-gain =
            # `ruling / put / parent` (its OWN history row) + the disk
            # edge + the pen's slot + the pen GAINED-PARENT admin row
            # anchored on that put row -- the pen is gained BEFORE any
            # detach is processed (the ruling is never parentless at any
            # point). An already-live pen gains nothing -- its edge +
            # slot stand, and re-minting them would be a false claim
            # (and a UNIQUE violation in ruling_order).
            idx = len(tx.revisions)
            _rev(tx, rid, op=_ruling_put_token("parent"))
            _ruled_at_edge(conn, orphaned_id, rid, tx.now)
            _rebuild_ruling_order(
                conn, orphaned_id, _parent_list(conn, orphaned_id) + [rid])
            # the pen's gained parent rides the ADMIN log anchored on the
            # preemptive put's row (user ruling 2026-12-26)
            tx.admin_ruling(orphaned_id, None, anchor_idx=idx)
    # (3) the bulk detach rows, param order. When the rescue fires the pen
    # is the LAST WORD: its re-addition stands, so it is out of the
    # effective detach set -- no detach row / admin row for a parent that
    # ends the verb live (R is never parentless at any point; a pen-pop
    # here would be a false claim the rescue immediately re-derives).
    if rescue:
        detached = [p for p in detached if p != orphaned_id]
    if detached:
        # ONE history row per detach call (the 2026-12-20 recording
        # redesign: the per-parent fan-out moved OUT of the history rows
        # and into the admin rows below -- the verb fired once, the row
        # records the fire). The anchor = this row. User ruling 2026-12-26
        # (pass 3): the BASE token + the reorder face RETIRED -- each
        # popped parent's gapless renumbering re-derives on replay by
        # re-firing the verb.
        tx.set_anchor()
        tx.revisions.append((_op_token("ruling", "detach", ""), rid))
        for p in detached:
            conn.execute(
                "DELETE FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND dst_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
                "AND reblade_kind_ordinal = ?",
                (p, rid, _kind_ordinal(conn, RULED_AT)))
            _rebuild_ruling_order(
                conn, p, [x for x in _parent_list(conn, p) if x != rid])
        # the admin rows (one per popped parent, param order), anchored
        # on the detach row
        for p in detached:
            tx.admin_ruling(p, None)
    return _ruling_response(
        conn, row, post + ([orphaned_id] if rescue else []),
        orphaned=ORPHAN_PEN if rescue else None)


def _h_ruling_delete(conn, args, tx):
    """delete: {id/name, force1?} -- DEFAULT: REJECT with the
    not_empty shape RETURNING ALL LIVE PARENT UUIDS (refusals are
    deflected; the list is the information). force1 succeeds iff
    EXACTLY ONE live parent: the ruling + its last edge die; exactly
    ONE forensic row (op `ruling / delete` -- the BASE token, user
    ruling 2026-12-26 pass 4: every death writes the SAME footprint;
    identity-only: op + subject); the edge removal is verb-inherent
    (disk-only, unclaimed). NO state-machine logic: force1 is the sole
    death gate (detach structurally cannot reach zero parents -- the
    rescue inserts first). The sole slot drops; the parent's reorder
    set is RETIRED (the gapless renumbering re-derives on replay by
    re-firing the delete -- a tail death changes no positions either
    way). A zero-live-parents ruling death is inherent /
    unclaimed / re-derived (the cascade-killed reporting at the
    delete verbs)."""
    row = _find_ruling(conn, args)
    rid, rname = row["ruling_id"], row["ruling_name"]
    live = _ruling_parents(conn, rid)
    if not args.get("force1") or len(live) != 1:
        plist = ", ".join(live) if live else "(none)"
        raise VerbError(
            "not_empty",
            f"ruling {rname!r} is not empty: {len(live)} live parent(s): "
            f"{plist}")
    sole = live[0]
    # the incoming reblades of OTHER kinds are preserved (the general
    # rule) and reported; the sole parent's ruled-at edge dies
    # verb-inherent.
    incoming = [
        r for r in conn.execute(
            "SELECT s.uuid AS src_uuid, d.uuid AS dst_uuid, r.note, r.created, k.reblade_kind AS kind FROM reblades r "
            "JOIN reblade_kinds k ON k.reblade_kind_ordinal = r.reblade_kind_ordinal "
            "JOIN uuids s ON s.uuid_ordinal = r.src_uuid_ordinal "
            "JOIN uuids d ON d.uuid_ordinal = r.dst_uuid_ordinal "
            "WHERE d.uuid = ? AND r.reblade_kind_ordinal <> ?",
            (rid, _kind_ordinal(conn, RULED_AT)))
    ]
    conn.execute(
        "DELETE FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND dst_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) "
        "AND reblade_kind_ordinal = ?",
        (sole, rid, _kind_ordinal(conn, RULED_AT)))
    conn.execute("DELETE FROM reblades WHERE src_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (rid,))
    # (the reorder gate is RETIRED -- user ruling 2026-12-26, pass 4:
    # the death's recording is the claimed row + the verb's mechanics;
    # the sole parent's gapless renumbering re-derives on replay by
    # re-firing the delete.)
    pre_list = _parent_list(conn, sole)
    # the sole parent's slot drops FIRST: the rebuild renumbers the
    # remaining slots gapless AND drops the ruling's slot row (the FK is
    # now ON DELETE CASCADE -- user ruling 2026-12-20, item 16 -- but it
    # never fires here: the rebuild already dropped the row before the
    # death; the cascade is the declarative safety net). (walk 2
    # pass E; the sweep-first discipline the cascade already kept).
    _rebuild_ruling_order(conn, sole, [x for x in pre_list if x != rid])
    conn.execute("DELETE FROM rulings WHERE ruling_uuid_ordinal = "
                 "(SELECT uuid_ordinal FROM uuids WHERE uuid = ?)", (rid,))
    tx.deleted.add(rid)
    # visit 7: ZERO family rows (the visit-2 precedent #5) -- the
    # forensic row is identity-only (op + subject); replay re-fires
    # the delete by uuid off the anchor. User ruling 2026-12-26 (pass
    # 4): the BASE token `ruling / delete` (every death writes the
    # SAME footprint) -- the reorder set is RETIRED (the sole parent's
    # gapless renumbering re-derives on replay by re-firing the verb).
    _rev(tx, rid, op=_op_token("ruling", "delete", ""))
    out = {}
    for k, v in _bare(row).items():
        if k == "ruling_uuid_ordinal":
            continue  # the storage ordinal never leaks (walk 2 pass E)
        if k == "ruling_state_ordinal":
            out["state"] = conn.execute(
                "SELECT ruling_state FROM ruling_states "
                "WHERE ruling_state_ordinal = ?", (v,)).fetchone()[0]
        else:
            out[("name" if k == "ruling_name" else ("body" if k == "ruling_body" else k))] = v
    out["incoming"] = [_reblade_dict(r) for r in incoming]
    return out


# ------------------------------------------------------------------ dispatch

_WRITE_DISPATCH = {
    "chain_put": _h_chain_put,
    "chain_delete": _h_chain_delete,
    "chain_split": _h_chain_split,
    "chain_merge": _h_chain_merge,
    "blade_insert": _h_blade_insert,
    "blade_edit": _h_blade_edit,
    "blade_move": _h_blade_move,
    "blade_delete": _h_blade_delete,
    "reblade_put": _h_reblade_put,
    "reblade_delete": _h_reblade_delete,
    "batch": _h_batch,
    "open_item": _h_open_item,
    "intention": _h_intention,
    "ruling": _h_ruling,
    "deflected_write": _h_deflected_write,
}

_READ_HANDLERS = {
    "get": _h_get,
    "search": _h_search,
    "list": _h_list,
    "reblades_of": _h_reblades_of,
    "follow": _h_follow,
    "history": _h_history,
}

# 15 write + 6 read = 21 verbs
ALL_VERBS = tuple(_WRITE_DISPATCH) + tuple(_READ_HANDLERS)


def execute(conn, verb, args):
    """Dispatch one of the 21 SPEC 3 verbs. Pure JSON-serializable dict, or VerbError."""
    if not isinstance(args, dict):
        args = {}
    read = _READ_HANDLERS.get(verb)
    if read is not None:
        try:
            return read(conn, args)
        except sqlite3.Error as e:
            raise VerbError("db_error", str(e)) from None
    if verb in _WRITE_DISPATCH:
        return _run_write(_WRITE_DISPATCH[verb], conn, args, verb)
    raise VerbError("not_found", f"unknown verb: {verb!r}")
