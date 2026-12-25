"""Auto-linking engine (SPEC 1.6).

Loaded alias registry (name column of every entity space):
  chains.chain_name -> space "chain"
  intentions.intention_name -> space "intention"  (no_autolink = 1 rows excluded
  entirely - a flagged intention silences BOTH the exact-mint and the
  candidate suggestion, not merely minting)
  open_items.open_item_name -> space "open_item"

Rulings are NOT autolink targets (ruled 2026-12-03): ruling parentage is the
explicit `ruled-at` edge family (the ruling verb), never word-boundary
matching.

Exact match: the alias (casefolded) appears in the casefolded text at word
boundaries — works for multi-word aliases like "The Forge".
Candidates: aliases that do not exact-match but where some text token of
>= 4 chars is a prefix of the alias, or Levenshtein distance <= 2. Aliases
shorter than 3 chars are skipped for candidacy. Max 5 candidates, each with
its triggering token. Candidates are never linked.
"""

import re
import sqlite3

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


def load_aliases(conn) -> list:
    """Return the alias registry as dicts: {"alias", "id", "space"}."""
    rows = conn.execute(
        """
        SELECT c.chain_name AS alias, w.uuid AS id, 'chain' AS space
        FROM chains c JOIN uuids w ON w.uuid_ordinal = c.chain_uuid_ordinal
        UNION ALL SELECT i.intention_name, w.uuid AS id, 'intention' FROM intentions i
        JOIN uuids w ON w.uuid_ordinal = i.intention_uuid_ordinal
        WHERE i.no_autolink = 0
        UNION ALL SELECT o.open_item_name, u.uuid AS id, 'open_item' FROM open_items o JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal
        """
    ).fetchall()
    return [{"alias": r["alias"], "id": r["id"], "space": r["space"]} for r in rows]


def levenshtein(a: str, b: str, limit: int = 2) -> int:
    """Plain two-row DP Levenshtein distance; capped early by length delta."""
    la, lb = len(a), len(b)
    if abs(la - lb) > limit:
        return limit + 1
    if a == b:
        return 0
    if la == 0:
        return lb
    if lb == 0:
        return la
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        ca = a[i - 1]
        cur = [i] + [0] * lb
        for j in range(1, lb + 1):
            cost = 0 if ca == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
        prev = cur
    return prev[lb]


def _tokens(text: str) -> list:
    """Distinct word tokens of the casefolded text, first-appearance order."""
    seen = set()
    out = []
    for t in _TOKEN_RE.findall(text.casefold()):
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def analyze(text: str, aliases: list):
    """Run the SPEC 1.6 analysis over written blade text.

    Returns (exact, candidates):
      exact      — alias entries whose alias appears in the text at word
                   boundaries (deduped by entity id);
      candidates — near-matches, each {"name", "space", "token"}, max 5.
    """
    tcf = text.casefold()
    exact = []
    exact_ids = set()
    for a in aliases:
        alias_cf = a["alias"].casefold()
        if not alias_cf or len(alias_cf) > len(tcf):
            continue
        if re.search(rf"(?<!\w){re.escape(alias_cf)}(?!\w)", tcf):
            if a["id"] not in exact_ids:
                exact_ids.add(a["id"])
                exact.append(a)

    tokens = _tokens(text)
    candidates = []
    for a in aliases:
        if a["id"] in exact_ids:
            continue
        alias_cf = a["alias"].casefold()
        if len(alias_cf) < 3:
            continue
        trigger = None
        for t in tokens:
            if (len(t) >= 4 and alias_cf.startswith(t)) or levenshtein(t, alias_cf) <= 2:
                trigger = t
                break
        if trigger is not None:
            candidates.append({"name": a["alias"], "space": a["space"], "token": trigger})
            if len(candidates) >= 5:
                break
    return exact, candidates


def mint_name_refs(conn, src_uuid, exact_hits, now, kind_ordinal,
                   uuid_ord) -> list:
    """Insert name-ref reblades from src to every exact-matched entity.

    INSERT OR IGNORE makes this idempotent on (src, dst, kind). Returns only
    the reblades actually created now, as {"src", "dst", "kind"} dicts.

    The caller passes the resolved kind ordinal (normalization step 2,
    user ruling 2026-12-18: reblades carries the register's ORDINAL; the
    caller resolves it through the per-vambrace cache -- autolink cannot
    import verbs' helper (circular)) AND the uuid resolver
    (walk 2 pass F: both endpoints land as uuids-registry ordinals; same
    circular-import discipline -- the caller passes verbs'
    _main_uuid_ordinal). The returned dicts keep the VALUE strings
    ("name-ref" + the uuids) -- the response vocabulary is unchanged.
    """
    minted = []
    seen = set()
    for hit in exact_hits:
        if hit["id"] in seen:
            continue
        seen.add(hit["id"])
        cur = conn.execute(
            "INSERT OR IGNORE INTO reblades (src_uuid_ordinal, dst_uuid_ordinal, "
            "reblade_kind_ordinal, created) VALUES (?, ?, ?, ?)",
            (uuid_ord(conn, src_uuid), uuid_ord(conn, hit["id"]),
             kind_ordinal, now),
        )
        if cur.rowcount:
            minted.append({"src": src_uuid, "dst": hit["id"], "kind": "name-ref"})
    return minted


def sync_name_refs(conn, entity_id, name, now, kind_ordinal, uuid_ord):
    """The retroactive leg of SPEC 1.6 (name-ref sync, user ruling
    2026-12-25): every entity minted in a name-ref space syncs DIRECTLY
    after its core mint operation and before the write moves to the next
    history-ID-generating operation. The sync scans the EXISTING blade
    text for exact word-boundary matches of the entity's name and mints
    name-ref reblades (blade -> entity) for each hit -- the reverse
    direction of the autolink leg (entity -> blades instead of
    blades -> registry).

    Disk-only (the autolink-consequence category, ruled 2026-12-02: NO
    history rows -- replay re-fires the mint verb and the sync re-derives
    from the blade state at that point in write order). INSERT OR IGNORE
    via mint_name_refs keeps it idempotent. Flagged mints are not in the
    name-ref space at all (load_aliases excludes no_autolink=1) -- the
    caller skips them. The caller passes the resolved kind ordinal AND
    the uuid resolver (the circular-import discipline -- autolink cannot
    import verbs' helpers).
    """
    alias = [{"alias": name, "id": entity_id, "space": None}]
    minted = []
    rows = conn.execute(
        "SELECT u.uuid AS blade_id, b.blade_body FROM blades b "
        "JOIN uuids u ON u.uuid_ordinal = b.blade_uuid_ordinal"
    ).fetchall()
    for r in rows:
        exact, _ = analyze(r["blade_body"], alias)
        if exact:
            minted.extend(mint_name_refs(conn, r["blade_id"], exact, now,
                                         kind_ordinal, uuid_ord))
    return minted
