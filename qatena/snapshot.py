"""The mythos snapshot: the whole-vambrace codec (draft scratch/
vambrace_actions_draft.md, sections 5.5 + 6; ratified 10.12).

One codec, two directions: ``compute_mythos`` reads a live vambrace and
produces the section-6.2 payload; ``render_mythos`` / ``parse_mythos`` move
it to and from a file in the four formats (json / md / csv / ndjson);
``write_mythos`` is the exact function phase 3's waylay calls inline --
open read-only, compute, render, atomic temp + os.replace (the autoexport
pattern). The vambrace is never written.

The mythos carries all six entity spaces in the bare-record vocabulary
(NULLs omitted, the list rendering) plus the meta: ``key`` (the vambrace
key, passed in -- never read from the db), ``saga`` (meta table, omitted
when unset), ``exported_at`` (ISO-8601 UTC). Excluded by design:
``deflected_writes`` (declared memory, not truth) and
``autoexport_registers`` (machine-local config; an acquired vambrace starts
with none).

Mythos identification is uniform across formats: the presence of the meta
records. A stack-shaped payload (root/stack/counts/reblades, no meta) is
rejected -- never misread. Corrupt input is a clean ValueError, never a
crash.

Per-space record serializers share the list vocabulary: ``_bare`` (the
NULL-aware row rendering with ISO-8601 created/updated) and
``_intention_names`` come from qatena.verbs.
"""

import csv
import io
import json
import os
import re
import secrets
import sqlite3

from . import autoexport, db, schema, uuid7
from .verbs import (_bare, _epithet_ordinal, _history_uuid_ordinal,
                    _intention_names, _kind_ordinal,
                    _main_uuid_ordinal, _open_item_state_ordinal,
                    _op_id, _op_token, _register_write_id,
                    _ruling_state_ordinal, _vambrace_op_row,
                    next_history_id, seed_intentions)

ALLOWED_FORMATS = autoexport.ALLOWED_FORMATS

# The six entity spaces, canonical order (draft 6.2). The history layer
# (the sidecar file + the main history_refs mirror) is NOT a space: the
# mythos carries no timeline (SPEC 3.17 -- provenance of the source
# file, not imported).
SPACES = ("chains", "blades", "reblades", "intentions",
          "open_items", "rulings")

NOT_MYTHOS = (
    "not a whole-vambrace snapshot: missing meta key/exported_at -- "
    "a stack-shaped export has no meta; the mythos shape is required"
)

# The md field-comment shape: exactly one field per line, so values that
# contain colons or spaces (sagas, notes, bodies) stay machine-parseable.
_COMMENT_RE = re.compile(r"^<!-- (\w+): (.*?) -->$")
_INTENTIONS_RE = re.compile(r"^\*intentions: (.*)\*$")
_REBLADE_LINE_RE = re.compile(r"^(.+) \[(.+)\] -> (.+)$")


# ---------------------------------------------------------------- compute

def _rec(row):
    """A bare record in the list vocabulary (created/updated rendered
    ISO-8601) with NULLs omitted -- the mythos per-space record shape."""
    return {k: v for k, v in _bare(row).items() if v is not None}


def compute_mythos(conn, key):
    """The section-6.2 payload for a whole vambrace, from an OPEN
    connection (this function never writes).

    ``key`` is the vambrace key, passed in -- NOT read from anywhere in the
    db (the file name IS the key). ``saga`` comes from the meta table and
    is omitted when unset. ``deflected_writes`` and ``autoexport_registers``
    are never read (draft 6.1: excluded by design).
    """
    saga = None
    try:
        row = conn.execute("SELECT v FROM meta WHERE k = ?", ("saga",)).fetchone()
    except sqlite3.Error:
        row = None  # a hand-touched db without the meta table: no saga
    payload = {"exported_at": db.ns_to_iso(db.now_ns()), "key": key}
    if row is not None:
        payload["saga"] = row["v"]

    spaces = {}
    # chains: the composite as `list` renders it -- the bare header plus
    # the sorted intention names (blades ride their own space, with pos)
    spaces["chains"] = [
        {"id" if k == "chain_id" else k: v for k, v in
         dict(_rec(r), intentions=_intention_names(conn, r["chain_id"])).items()}
        for r in conn.execute(
            "SELECT u.uuid AS chain_id, c.chain_name AS name, "
            "c.created, c.updated FROM chains c "
            "JOIN uuids u ON u.uuid_ordinal = c.chain_uuid_ordinal "
            "ORDER BY c.created, c.chain_uuid_ordinal")
    ]
    blades = []
    for r in conn.execute(
        "SELECT g.uuid AS id, w.uuid AS chain_id, b.blade_body AS text, "
        "b.created AS created, b.updated AS updated, o.blade_pos AS pos, "
        "h.chain_name AS chain_name, e.epithet AS epithet "
        "FROM blades b "
        "JOIN blade_order o ON o.chain_uuid_ordinal = b.chain_uuid_ordinal AND o.blade_uuid_ordinal = b.blade_uuid_ordinal "
        "JOIN chains h ON h.chain_uuid_ordinal = b.chain_uuid_ordinal "
        "JOIN uuids w ON w.uuid_ordinal = b.chain_uuid_ordinal "
        "JOIN uuids g ON g.uuid_ordinal = b.blade_uuid_ordinal "
        "LEFT JOIN epithets e ON e.epithet_ordinal = b.blade_epithet_ordinal "
        "ORDER BY h.created, h.chain_uuid_ordinal, o.blade_pos"
    ):
        rec = _rec(r)
        rec["chain"] = rec.pop("chain_name")
        blades.append(rec)
    spaces["blades"] = blades
    spaces["reblades"] = [
        _rec(r) for r in conn.execute(
            "SELECT s.uuid AS src_uuid, d.uuid AS dst_uuid, "
            "k.reblade_kind AS kind, r.note, r.created "
            "FROM reblades r JOIN reblade_kinds k "
            "ON k.reblade_kind_ordinal = r.reblade_kind_ordinal "
            "JOIN uuids s ON s.uuid_ordinal = r.src_uuid_ordinal "
            "JOIN uuids d ON d.uuid_ordinal = r.dst_uuid_ordinal "
            "ORDER BY s.uuid, d.uuid, k.reblade_kind")
    ]
    spaces["intentions"] = [
        {"id" if k == "intention_id" else k: v for k, v in _rec(r).items()}
        for r in conn.execute(
            "SELECT w.uuid AS intention_id, i.intention_name AS name, "
            "i.no_autolink, i.created, i.updated FROM intentions i "
            "JOIN uuids w ON w.uuid_ordinal = i.intention_uuid_ordinal "
            "ORDER BY i.created, i.intention_uuid_ordinal")
    ]
    spaces["open_items"] = [
        {"id" if k == "open_item_id" else k: v for k, v in _rec(r).items()}
        for r in conn.execute(
            "SELECT u.uuid AS open_item_id, o.open_item_name AS name, "
            "k.open_item_state AS state, o.open_item_body AS text, o.created, o.updated, "
            "o.freeform_current, o.freeform_pending, "
            "o.freeform_total, o.freeform_next, o.freeform_last, o.freeform_due, "
            "o.freeform_priority FROM open_items o JOIN open_item_states k "
            "ON k.open_item_state_ordinal = o.open_item_state_ordinal "
            "JOIN uuids u ON u.uuid_ordinal = o.open_item_uuid_ordinal "
            "ORDER BY o.created, o.open_item_uuid_ordinal")
    ]
    spaces["rulings"] = [
        {"id" if k == "ruling_id" else k: v for k, v in _rec(r).items()}
        for r in conn.execute("SELECT g.uuid AS ruling_id, r.ruling_name AS name, "
                      "k.ruling_state AS state, r.ruling_body AS body, "
                      "r.created, r.updated FROM rulings r JOIN ruling_states k "
                      "ON k.ruling_state_ordinal = r.ruling_state_ordinal "
                      "JOIN uuids g ON g.uuid_ordinal = r.ruling_uuid_ordinal "
                      "ORDER BY r.created, ruling_id")
    ]

    payload["spaces"] = spaces
    return payload


# ----------------------------------------------------------------- render

def _meta_doc(payload, exported_at):
    """The meta records: key always, saga when set, exported_at always."""
    meta = {"key": payload["key"], "exported_at": exported_at}
    if "saga" in payload:
        meta["saga"] = payload["saga"]
    return meta


def _canon(rec):
    """Canonical JSON for one record (sort_keys, compact separators)."""
    return json.dumps(rec, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _render_json(payload):
    doc = {"exported_at": payload["exported_at"], "key": payload["key"]}
    if "saga" in payload:
        doc["saga"] = payload["saga"]
    doc["spaces"] = {s: payload["spaces"][s] for s in SPACES}
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def _field_lines(rec, fields):
    """One HTML comment per machine field (the mythos md convention)."""
    return [f"<!-- {k}: {rec[k]} -->" for k in fields if k in rec]


def _render_md(payload):
    out = [f"# {payload.get('saga') or payload['key']}", ""]
    out.append("## meta")
    out.append(f"<!-- key: {payload['key']} -->")
    if "saga" in payload:
        out.append(f"<!-- saga: {payload['saga']} -->")
    out.append(f"<!-- exported_at: {payload['exported_at']} -->")

    spaces = payload["spaces"]
    out += ["", "## chains"]
    for ch in spaces["chains"]:
        out.append(f"- {ch['name']} <!-- uuid: {ch['id']} -->")
        out.extend(_field_lines(ch, ("created", "updated")))
        if ch["intentions"]:
            out.append("*intentions: " + ", ".join(ch["intentions"]) + "*")
    out += ["", "## blades"]
    for b in spaces["blades"]:
        out.append(f"- {b['text']} <!-- uuid: {b['id']} pos: {b['pos']} -->")
        # the epithet rides as its own field comment when present (user
        # ruling 2026-12-28: exports render it alongside the body)
        out.extend(_field_lines(b, ("epithet", "chain_id", "chain",
                                    "created", "updated")))
    out += ["", "## reblades"]
    for r in spaces["reblades"]:
        out.append(f"- {r['src_uuid']} [{r['kind']}] -> {r['dst_uuid']}")
        out.extend(_field_lines(r, ("note", "created")))
    out += ["", "## intentions"]
    for s in spaces["intentions"]:
        out.append(f"- {s['name']} <!-- uuid: {s['id']} -->")
        out.extend(_field_lines(s, ("no_autolink", "created", "updated")))
    out += ["", "## open_items"]
    for o in spaces["open_items"]:
        out.append(f"- {o['name']} <!-- uuid: {o['id']} -->")
        out.extend(_field_lines(o, ("state", "text", "freeform_current",
                                    "freeform_pending", "freeform_total",
                                    "freeform_next", "freeform_last",
                                    "freeform_due", "freeform_priority",
                                    "created", "updated")))
    out += ["", "## rulings"]
    for r in spaces["rulings"]:
        out.append(f"- {r['name']} <!-- uuid: {r['id']} -->")
        out.extend(_field_lines(r, ("state", "body", "created", "updated")))
    return "\n".join(out) + "\n"


_CSV_COLUMNS = ["space", "uuid", "name", "src", "dst", "kind", "pos",
                "text", "epithet", "note", "extra"]


def _render_csv(payload):
    """Extends the stack-csv framing (space column) with the added spaces:
    the human-readable core columns stay as the stack csv writes them, and
    ``extra`` carries the full record as canonical JSON so the codec stays
    lossless (draft 6.4). Meta rows first. The ``epithet`` column rides the
    body (user ruling 2026-12-28); ``extra`` stays the lossless carrier."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(_CSV_COLUMNS)
    meta = _meta_doc(payload, payload["exported_at"])
    for k in ("key", "saga", "exported_at"):
        if k in meta:
            w.writerow(["meta", k, meta[k]] + [""] * 8)
    spaces = payload["spaces"]
    for ch in spaces["chains"]:
        w.writerow(["chain", ch["id"], ch["name"], "", "", "", "", "",
                    "", "", _canon(ch)])
    for b in spaces["blades"]:
        w.writerow(["blade", b["id"], b["chain"], "", "", "", str(b["pos"]),
                    b["text"], b.get("epithet", ""), "", _canon(b)])
    for r in spaces["reblades"]:
        w.writerow(["reblade", "", "", r["src_uuid"], r["dst_uuid"], r["kind"],
                    "", "", "", r.get("note", ""), _canon(r)])
    for s in spaces["intentions"]:
        w.writerow(["intention", s["id"], s["name"], "", "", "", "", "",
                    "", "", _canon(s)])
    for o in spaces["open_items"]:
        w.writerow(["open_item", o["id"], o["name"], "", "", "", "",
                    o.get("text", ""), "", "", _canon(o)])
    for r in spaces["rulings"]:
        w.writerow(["ruling", r["id"], r["name"], "", "", "", "",
                    r.get("body", ""), "", "", _canon(r)])
    return buf.getvalue()


def _render_ndjson(payload):
    """One record per line, {"space": ..., "record": ...}; meta lines first."""
    lines = []
    meta = _meta_doc(payload, payload["exported_at"])
    for k in ("key", "saga", "exported_at"):
        if k in meta:
            lines.append({"space": "meta", "record": {k: meta[k]}})
    for s in SPACES:
        for rec in payload["spaces"][s]:
            lines.append({"space": s, "record": rec})
    return "".join(
        json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n"
        for line in lines
    )


def render_mythos(payload, emit_format, exported_at=None):
    """Render a mythos payload in one of the four formats (draft 6.3).

    ``exported_at`` overrides the payload's when given (the write path
    stamps the current time there). Raises ValueError on an unknown format.
    """
    if emit_format not in ALLOWED_FORMATS:
        raise ValueError(
            f"unknown emit format {emit_format!r} (allowed: {list(ALLOWED_FORMATS)})")
    if exported_at is not None and exported_at != payload.get("exported_at"):
        payload = dict(payload)
        payload["exported_at"] = exported_at
    return {
        "json": _render_json,
        "md": _render_md,
        "csv": _render_csv,
        "ndjson": _render_ndjson,
    }[emit_format](payload)


# ------------------------------------------------------------------- parse

def _finish_parse(meta, sections):
    """The uniform mythos gate: the meta records (key + exported_at) must
    be present, else the payload is a stack-shaped export (draft 6.2)."""
    if "key" not in meta or "exported_at" not in meta:
        raise ValueError(NOT_MYTHOS)
    payload = {"exported_at": meta["exported_at"], "key": meta["key"]}
    if "saga" in meta:
        payload["saga"] = meta["saga"]
    payload["spaces"] = {s: sections[s] for s in SPACES}
    return payload


def _parse_json(text):
    try:
        doc = json.loads(text)
    except ValueError as e:
        raise ValueError(f"corrupt json snapshot: {e}") from None
    if (not isinstance(doc, dict) or "key" not in doc
            or "exported_at" not in doc
            or not isinstance(doc.get("spaces"), dict)):
        raise ValueError(NOT_MYTHOS)
    spaces = doc["spaces"]
    for s in SPACES:
        if not isinstance(spaces.get(s), list):
            raise ValueError(
                f"not a whole-vambrace snapshot: spaces.{s} missing or not a list")
    meta = {"key": doc["key"], "exported_at": doc["exported_at"]}
    if "saga" in doc:
        meta["saga"] = doc["saga"]
    return _finish_parse(meta, {s: spaces[s] for s in SPACES})


def _md_record(section, cur):
    """Rebuild one record from its md content line + field comments."""
    f = cur["fields"]
    if section == "chains":
        rec = {"id": f["uuid"], "name": cur["name"],
               "created": f["created"], "updated": f["updated"],
               "intentions": cur.get("intentions", [])}
        return rec
    if section == "blades":
        rec = {"id": f["uuid"], "chain_id": f["chain_id"],
               "chain": f["chain"], "text": cur["name"],
               "pos": int(f["pos"]), "created": f["created"],
               "updated": f["updated"]}
        # optional: a blade with no epithet carries no comment (the common
        # case renders exactly as it always did)
        if "epithet" in f:
            rec["epithet"] = f["epithet"]
        return rec
    if section == "reblades":
        m = _REBLADE_LINE_RE.match(cur["name"])
        if m is None:
            raise ValueError(f"corrupt md snapshot: bad reblade line {cur['name']!r}")
        rec = {"src_uuid": m.group(1), "dst_uuid": m.group(3), "kind": m.group(2)}
        if "note" in f:
            rec["note"] = f["note"]
        rec["created"] = f["created"]
        return rec
    if section == "intentions":
        rec = {"id": f["uuid"], "name": cur["name"],
               "created": f["created"], "updated": f["updated"]}
        # optional: pre-flag md files lack the comment
        if "no_autolink" in f:
            rec["no_autolink"] = int(f["no_autolink"])
        return rec
    if section == "open_items":
        rec = {"id": f["uuid"], "name": cur["name"], "state": f["state"],
               "created": f["created"], "updated": f["updated"]}
        for k in ("text", "freeform_next", "freeform_last", "freeform_due",
                  "freeform_priority"):
            if k in f:
                rec[k] = f[k]
        for k in ("freeform_current", "freeform_pending", "freeform_total"):
            if k in f:
                rec[k] = int(f[k])
        return rec
    if section == "rulings":
        rec = {"id": f["uuid"], "name": cur["name"],
               "state": f["state"], "created": f["created"],
               "updated": f["updated"]}
        if "body" in f:
            rec["body"] = f["body"]
        return rec
    raise ValueError(f"corrupt md snapshot: unknown section {section!r}")


def _parse_md(text):
    meta = {}
    sections = {s: [] for s in SPACES}
    section = None
    cur = None

    def flush():
        nonlocal cur
        if cur is not None and section in sections:
            sections[section].append(_md_record(section, cur))
        cur = None

    for raw in text.split("\n"):
        line = raw.rstrip("\r")
        if line.startswith("## "):
            flush()
            section = line[3:].strip()
            continue
        if line.startswith("# "):
            continue  # the title (saga or key): the meta block carries both
        if section == "meta":
            m = _COMMENT_RE.match(line)
            if m:
                meta[m.group(1)] = m.group(2)
            continue
        if section not in sections:
            continue  # an unknown section (a stack md has none of ours)
        m = _COMMENT_RE.match(line)
        if m:
            if cur is None:
                cur = {"name": "", "fields": {}}
            cur["fields"][m.group(1)] = m.group(2)
            continue
        m = _INTENTIONS_RE.match(line)
        if m:
            if cur is not None and m.group(1).strip():
                cur["intentions"] = [s.strip() for s in m.group(1).split(",")]
            continue
        if line.startswith("- "):
            flush()
            cur = {"name": "", "fields": {}}
            content = line[2:]
            cm = re.search(r"<!-- (.*) -->\s*$", content)
            if cm:
                content = content[:cm.start()].rstrip()
                for fm in re.finditer(r"(\w+): (\S+)", cm.group(1)):
                    cur["fields"][fm.group(1)] = fm.group(2)
            cur["name"] = content
            continue
        # blank lines: ignored
    flush()
    return _finish_parse(meta, sections)


# The csv space column carries the stack framing's SINGULAR values (the
# mythos csv extends the stack csv, draft 6.3); the payload's spaces use the
# canonical plural names, so the rows are mapped, not matched directly.
_CSV_SPACE = {
    "chain": "chains",
    "blade": "blades",
    "reblade": "reblades",
    "intention": "intentions",
    "open_item": "open_items",
    "ruling": "rulings",
}


def _parse_csv(text):
    meta = {}
    sections = {s: [] for s in SPACES}
    for row in csv.DictReader(io.StringIO(text)):
        space = (row.get("space") or "").strip()
        if space == "meta":
            k = (row.get("uuid") or "").strip()
            if k:
                meta[k] = (row.get("name") or "").strip()
            continue
        target = _CSV_SPACE.get(space)
        if target is None:
            continue
        extra = (row.get("extra") or "").strip()
        if extra:
            sections[target].append(json.loads(extra))
    return _finish_parse(meta, sections)


def _parse_ndjson(text):
    meta = {}
    sections = {s: [] for s in SPACES}
    for n, line in enumerate(text.split("\n"), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError as e:
            raise ValueError(
                f"corrupt ndjson snapshot: line {n}: {e}") from None
        space = obj.get("space") if isinstance(obj, dict) else None
        if space == "meta":
            rec = obj.get("record")
            if isinstance(rec, dict):
                meta.update(rec)
        elif space in sections:
            sections[space].append(obj.get("record"))
    return _finish_parse(meta, sections)


def parse_mythos(text, emit_format):
    """The inverse of render_mythos in all four formats.

    Raises ValueError (never crashes) on corrupt input or on a payload that
    is not the mythos shape: a stack-shaped export (no meta records) is
    rejected with the not-a-whole-vambrace-snapshot error (draft 6.2).
    """
    if emit_format not in ALLOWED_FORMATS:
        raise ValueError(
            f"unknown emit format {emit_format!r} (allowed: {list(ALLOWED_FORMATS)})")
    if not isinstance(text, str):
        raise ValueError(f"corrupt {emit_format} snapshot: not text")
    try:
        return {
            "json": _parse_json,
            "md": _parse_md,
            "csv": _parse_csv,
            "ndjson": _parse_ndjson,
        }[emit_format](text)
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(
            f"corrupt {emit_format} snapshot: {type(e).__name__}: {e}") from None


# -------------------------------------------------------------- write path

def _atomic_write(rendered, emit_path):
    """temp + os.replace (the autoexport pattern): a crash never leaves a
    torn file. Returns the bytes written."""
    tmp = f"{emit_path}.tmp-{secrets.token_hex(8)}"
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(rendered)
        os.replace(tmp, emit_path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return os.path.getsize(emit_path)


def write_mythos(vambrace_path, key, emit_path, emit_format):
    """The inline whole-vambrace furnish (draft 5.5): open the vambrace
    READ-ONLY, compute, render, atomic write. Zero mutation -- no register
    row, no timeline row, no stored signature: the file is opened read-only and
    never written. Returns the bytes written. This is the exact function
    phase 3's waylay calls (draft 5.6, step 1)."""
    if emit_format not in ALLOWED_FORMATS:
        raise ValueError(
            f"unknown emit format {emit_format!r} (allowed: {list(ALLOWED_FORMATS)})")
    conn = autoexport.open_readonly(vambrace_path)
    try:
        payload = compute_mythos(conn, key)
    finally:
        conn.close()
    return _atomic_write(render_mythos(payload, emit_format), emit_path)


# ------------------------------------------------------------ import path


def _need(rec, space, *keys):
    """Raise ValueError naming the first key a snapshot record must carry."""
    for k in keys:
        if k not in rec:
            raise ValueError(
                f"corrupt mythos snapshot: missing {k} in {space} record")


def import_mythos(vambrace_path, key, payload, source_path, saga=None):
    """The inverse of compute_mythos: load a parsed mythos payload (the
    section-6.2 shape) into a NEW vambrace file -- the acquire import core
    (draft 5.4). ``key`` is the NEW key the file is named after; the key
    carried by the payload is provenance, not identity.

    One transaction: every row lands or nothing does (on any failure
    ROLLBACK and re-raise; the caller removes the file). Entity UUIDs are
    preserved verbatim -- reblades and the graph land intact (reblade
    endpoints are NOT resolved: polymorphic by design). The source's
    timeline/refs are NOT imported: the mythos payload carries no history
    layer -- it is provenance of the source file. Value registers are
    EXTENDED from the imported rows (upserted: an unknown value is legal,
    never a failure). Timestamps (ISO-8601 UTC millis, the surface form)
    convert back with db.iso_to_ns. The birth frame (SPEC 3.17, three-id
    model) is minted at the end of the same tx: the sidecar is created
    eagerly at birth with the birth frame (the birth event under the NEW
    key + the genesis row, one write_id); it is not part of the import and
    is NOT counted in the returned counts.

    Returns {"imported": {space: count}, "write_id": the birth write
    id}."""
    if (not isinstance(payload, dict) or not isinstance(
            payload.get("spaces"), dict)
            or any(not isinstance(payload["spaces"].get(s), list)
                   for s in SPACES)):
        raise ValueError(
            "corrupt mythos snapshot: the payload must carry all six "
            f"spaces as lists: {list(SPACES)}")
    spaces = payload["spaces"]

    conn = db.connect(vambrace_path)
    try:
        schema.bootstrap(conn)
        # the sidecar is created eagerly at birth (SPEC 3.17): the birth
        # frame (birth event + genesis row) lands in the same tx below
        sidecar = db.sidecar_path(vambrace_path)
        if not os.path.exists(sidecar):
            sconn = db.connect(sidecar)
            try:
                schema.bootstrap_sidecar(sconn)
            finally:
                sconn.close()
        conn.execute("ATTACH DATABASE ? AS hist", (sidecar,))
        conn.execute("PRAGMA hist.journal_mode = WAL")
        conn.execute("PRAGMA hist.synchronous = NORMAL")
        # rename `created` -> `timestamp` if this sidecar predates the
        # 2026-12-06 rename (no-op on a fresh bootstrap); mirrors the
        # _attach_history wiring so every ATTACH path is consistent
        schema.migrate_history_timestamp(conn, "hist")
        conn.execute("BEGIN IMMEDIATE")
        try:
            # a. the value registers are extended from the imported rows
            # (upsert: the import extends a register, never fails on it)
            for rec in spaces["reblades"]:
                _need(rec, "reblades", "kind")
                conn.execute(
                    "INSERT OR IGNORE INTO reblade_kinds (reblade_kind) VALUES (?)",
                    (rec["kind"],))
            for rec in spaces["open_items"]:
                _need(rec, "open_items", "state")
                conn.execute(
                    "INSERT OR IGNORE INTO open_item_states (open_item_state) VALUES (?)",
                    (rec["state"],))
            for rec in spaces["rulings"]:
                _need(rec, "rulings", "state")
                conn.execute(
                    "INSERT OR IGNORE INTO ruling_states (ruling_state) VALUES (?)",
                    (rec["state"],))
            # b. intentions (the map below resolves names against this)
            for rec in spaces["intentions"]:
                _need(rec, "intentions", "id", "name", "created", "updated")
                # no_autolink is optional: pre-flag snapshots lack it and
                # import as 0 (registered); the flag must not be silently
                # dropped on a round trip
                no_autolink = rec.get("no_autolink", 0)
                if no_autolink not in (0, 1):
                    raise ValueError(
                        "corrupt mythos snapshot: no_autolink must be 0 or 1 "
                        f"in intentions record {rec.get('name')!r}")
                conn.execute(
                    "INSERT INTO intentions "
                    "(intention_uuid_ordinal, intention_name, no_autolink, created, updated) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (_main_uuid_ordinal(conn, rec["id"]), rec["name"], no_autolink,
                     db.iso_to_ns(rec["created"]), db.iso_to_ns(rec["updated"])))
            # c. chains
            for rec in spaces["chains"]:
                _need(rec, "chains", "id", "name", "created", "updated")
                conn.execute(
                    "INSERT INTO chains "
                    "(chain_uuid_ordinal, chain_name, created, updated) VALUES (?, ?, ?, ?)",
                    (_main_uuid_ordinal(conn, rec["id"]), rec["name"],
                     db.iso_to_ns(rec["created"]),
                     db.iso_to_ns(rec["updated"])))
            # d. the intention map: name -> id (COLLATE NOCASE); a missing
            # target is a corrupt snapshot
            for ch in spaces["chains"]:
                for iname in ch.get("intentions", []):
                    row = conn.execute(
                        "SELECT intention_uuid_ordinal FROM intentions WHERE intention_name = ? "
                        "COLLATE NOCASE", (iname,)).fetchone()
                    if row is None:
                        raise ValueError(
                            "corrupt mythos snapshot: chain "
                            f"{ch.get('name')!r} maps to unknown intention "
                            f"{iname!r}")
                    conn.execute(
                        "INSERT OR IGNORE INTO chain_intention_map "
                        "(chain_uuid_ordinal, intention_uuid_ordinal) VALUES (?, ?)",
                        (_main_uuid_ordinal(conn, ch["id"]), row["intention_uuid_ordinal"]))
            # e. blades + order (the display name rides the record, the
            # chain reference is truth and is what lands -- walk 2 pass C:
            # as a chain_uuid_ordinal; walk 2 pass D: the blade's own id
            # registers + lands as a blade_uuid_ordinal)
            for rec in spaces["blades"]:
                _need(rec, "blades", "id", "chain_id", "text", "pos",
                      "created", "updated")
                # epithet restoration (user ruling 2026-12-28): the export
                # renders the epithet; the import restores it -- resolved
                # through the verb-assigned register growth (register on
                # demand, live db only; acquire's timeline stays birth-only).
                # absent / empty == NULL (the standing epithet contract).
                epithet = rec.get("epithet")
                epithet_ord = _epithet_ordinal(conn, epithet) if epithet else None
                conn.execute(
                    "INSERT INTO blades "
                    "(blade_uuid_ordinal, chain_uuid_ordinal, blade_body, "
                    "blade_epithet_ordinal, created, updated) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (_main_uuid_ordinal(conn, rec["id"]),
                     _main_uuid_ordinal(conn, rec["chain_id"]), rec["text"],
                     epithet_ord,
                     db.iso_to_ns(rec["created"]),
                     db.iso_to_ns(rec["updated"])))
                conn.execute(
                    "INSERT INTO blade_order (chain_uuid_ordinal, blade_uuid_ordinal, blade_pos) "
                    "VALUES (?, ?, ?)",
                    (_main_uuid_ordinal(conn, rec["chain_id"]),
                     _main_uuid_ordinal(conn, rec["id"]), int(rec["pos"])))
            # f. reblades (polymorphic endpoints by design; walk 2 pass F:
            # both endpoints register + land as uuids-registry ordinals)
            for rec in spaces["reblades"]:
                _need(rec, "reblades", "src_uuid", "dst_uuid", "kind",
                      "created")
                conn.execute(
                    "INSERT INTO reblades (src_uuid_ordinal, dst_uuid_ordinal, "
                    "reblade_kind_ordinal, note, created) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (_main_uuid_ordinal(conn, rec["src_uuid"]),
                     _main_uuid_ordinal(conn, rec["dst_uuid"]),
                     _kind_ordinal(conn, rec["kind"]),
                     rec.get("note"), db.iso_to_ns(rec["created"])))
            # g. open items: all 13 columns, the optional ones NULL
            for rec in spaces["open_items"]:
                _need(rec, "open_items", "id", "name", "state", "created",
                      "updated")
                conn.execute(
                    "INSERT INTO open_items (open_item_uuid_ordinal, open_item_name, open_item_state_ordinal, open_item_body, created, "
                    "updated, freeform_current, freeform_pending, "
                    "freeform_total, freeform_next, freeform_last, "
                    "freeform_due, freeform_priority) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (_main_uuid_ordinal(conn, rec["id"]), rec["name"],
                     _open_item_state_ordinal(conn, rec["state"]), rec.get("text"),
                     db.iso_to_ns(rec["created"]),
                     db.iso_to_ns(rec["updated"]),
                     rec.get("freeform_current"),
                     rec.get("freeform_pending"),
                     rec.get("freeform_total"),
                     rec.get("freeform_next"),
                     rec.get("freeform_last"),
                     rec.get("freeform_due"),
                     rec.get("freeform_priority")))
            # h. rulings (body optional; walk 2 pass E: the ruling's own
            # id registers + lands as a ruling_uuid_ordinal)
            for rec in spaces["rulings"]:
                _need(rec, "rulings", "id", "name", "state",
                      "created", "updated")
                conn.execute(
                    "INSERT INTO rulings (ruling_uuid_ordinal, ruling_name, ruling_state_ordinal, ruling_body, "
                    "created, updated) VALUES (?, ?, ?, ?, ?, ?)",
                    (_main_uuid_ordinal(conn, rec["id"]), rec["name"],
                     _ruling_state_ordinal(conn, rec["state"]),
                     rec.get("body"), db.iso_to_ns(rec["created"]),
                     db.iso_to_ns(rec["updated"])))
            # (the source's timeline/refs are NOT imported: the mythos
            # payload carries no history layer -- provenance of the source
            # file, not truth; the new vambrace's timeline starts fresh at
            # the birth write below)
            # l. the saga: the same upsert as armory.set_db_saga
            if saga:
                conn.execute(
                    "INSERT INTO meta (k, v) VALUES ('saga', ?) "
                    "ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                    (saga,))
            # m. the birth frame (SPEC 3.17, three-id model): a fresh db
            # has no imported events, so the first history_ordinal mints at 1
            # (MAX+1 over the sidecar history, before the inserts). One
            # write_id for the request; the birth event under the NEW key
            # (the row is IDENTITY-ONLY -- Phase-3 condensation; the
            # genesis row points at its history_ordinal) + its 1:1 mirror
            # in the main history_refs + the genesis row (detail = the
            # mythos source path) + the historical_vambrace_ops family
            # row ride this same spanning tx -- sidecar and mirror land
            # together, so the two files never fall out of sync. No raw
            # body exists anywhere -- the write IS the why.
            write_id = uuid7.new_uuid7()
            # walk 2 op 2: lockstep birth registration (both registries;
            # the acquire birth rides the import's one spanning tx)
            main_ord, hist_ord = _register_write_id(conn, write_id)
            hid = next_history_id(conn)
            op = _op_token("acquire", None, "")
            # Phase-3 condensation: the row is IDENTITY-ONLY -- the
            # source key rides historical_vambrace_ops (source_uuid =
            # the SOURCE vambrace's uuid -- the mythos payload carries
            # the exported key). walk 2 pass G: the subject is the NEW
            # own key -- the resolvers register it on-demand, both
            # registries. (The source key stays TEXT in
            # historical_vambrace_ops.source_uuid -- the vambrace family
            # is the normalization exception.)
            conn.execute(
                "INSERT INTO hist.history (history_ordinal, write_uuid_ordinal, "
                "write_rank_ordinal, op_id, subject_uuid_ordinal, timestamp) "
                "VALUES (?, ?, 1, ?, ?, ?)",
                (hid, hist_ord, _op_id(conn, op), _history_uuid_ordinal(conn, key),
                 db.now_ns()))
            conn.execute(
                "INSERT INTO history_refs (history_ordinal, write_uuid_ordinal, "
                "write_rank_ordinal, subject_uuid_ordinal) VALUES (?, ?, 1, ?)",
                (hid, main_ord, _main_uuid_ordinal(conn, key)))
            conn.execute(
                "INSERT INTO hist.genesis (kind, detail, history_ordinal, created) "
                "VALUES ('acquire', ?, ?, ?)",
                (source_path, hid, db.now_ns()))
            # the family row: source_uuid = the SOURCE vambrace's uuid
            # (the mythos payload carries the exported key).
            _vambrace_op_row(conn, hid, op, source_uuid=payload["key"])
            # the seed-guarantee pass (user ruling 2026-12-24): the
            # registers first (INSERT OR IGNORE each seed value into the
            # live + twin tables -- idempotent; the op vocabulary is
            # excluded, history isn't transported), then the backbone
            # intentions via the normal put path (create / no-op /
            # flip), riding the birth write (the ranks continue from
            # the birth event)
            schema.guarantee_seeds(conn)
            seed_intentions(conn, write_id, db.now_ns(),
                            rank_offset=1)
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
    finally:
        conn.close()
    return {"imported": {s: len(spaces[s]) for s in SPACES},
            "write_id": write_id}
