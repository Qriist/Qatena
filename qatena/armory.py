"""Armory registry + armory-level db helpers (no vambrace history writes).

The armory's registry is an SQLite database -- <armory>/armory.db -- the
record of every vambrace's location and lifecycle state: the routing key,
the saga, the waylay flag, the dismantle count, and the ABSOLUTE path of
the main db file. The registry (not a db meta scan) is the conflict ground
truth: it is the record of location. The registry db is created on first
write, never on a read; a MISSING or CORRUPT registry is fail-closed --
treated as empty + warning, with a best-effort rebuild that scans the
armory TOP LEVEL only for <uuidv7>.db files and re-reads each db's meta
saga. Rebuilt rows carry the default path (<armory>/<key>.db), waylaid
NULL, and dismantle_count 0; relocated vambraces are stranded by registry
loss (accepted exposure -- the registry is the record of location, and
losing it loses the relocation).

Transport-free like the rest of the package: helpers return plain data +
warning strings; registry-state problems never raise into callers.
"""

import os
import re
import sqlite3
import sys

from . import autoexport, db

# The UUIDv7 routing-key shape (SPEC 1.9) -- same pattern as the server's
# _VAMBRACE_KEY_RE (kept local so this module does not import the server).
KEY_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$")

SAGA_KEY = "saga"          # the meta row key holding the human-facing name
DISMANTLE_TOTAL = 3        # request 3 destroys the waylaid vambrace

REGISTRY_NAME = "armory.db"   # the registry file inside the armory dir

_REGISTRY_TABLE = (
    "CREATE TABLE IF NOT EXISTS vambraces ("
    "    vambrace_id     TEXT PRIMARY KEY,"
    "    saga            TEXT,"
    "    waylaid         TEXT,"
    "    dismantle_count INTEGER NOT NULL DEFAULT 0,"
    "    path            TEXT NOT NULL UNIQUE"
    ")"
)
# lower(saga) preserves the case-insensitive saga conflict semantics;
# multiple NULL sagas are legal in SQLite.
_REGISTRY_INDEX = (
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_vambraces_saga "
    "ON vambraces(lower(saga))"
)


def registry_path(armory_dir):
    """The registry file: <armory_dir>/armory.db."""
    return os.path.join(armory_dir, REGISTRY_NAME)


def _ensure_schema(conn):
    """Create the registry table + index if missing (idempotent)."""
    conn.execute(_REGISTRY_TABLE)
    conn.execute(_REGISTRY_INDEX)
    conn.commit()


def _connect_registry(armory_dir):
    """Open the registry at its path WITHOUT creating it. Raises on a
    missing / unreadable / wrong-shape registry (callers decide what a
    failure means); the probe query forces wrong-shape detection, which
    sqlite3.connect alone would defer."""
    path = registry_path(armory_dir)
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("SELECT vambrace_id FROM vambraces LIMIT 0").fetchone()
    except BaseException:
        conn.close()
        raise
    return conn


def _row_dict(row):
    return {
        "key": row["vambrace_id"],
        "saga": row["saga"],
        "waylaid": row["waylaid"],
        "dismantle_count": row["dismantle_count"],
        "path": row["path"],
    }


def _fetch_rows(conn):
    return [_row_dict(r) for r in conn.execute(
        "SELECT vambrace_id, saga, waylaid, dismantle_count, path "
        "FROM vambraces ORDER BY vambrace_id")]


def read_rows(armory_dir):
    """(rows, warning): every registry row as a dict, ordered by key.
    (None-shaped failure) -> ([], warning) when the registry is MISSING or
    CORRUPT (unreadable / wrong shape). Never raises."""
    try:
        conn = _connect_registry(armory_dir)
    except (sqlite3.Error, OSError):
        return [], (f"armory registry {REGISTRY_NAME} is missing or "
                    "unreadable")
    try:
        rows = _fetch_rows(conn)
    except sqlite3.Error as e:
        conn.close()
        return [], (f"armory registry {REGISTRY_NAME} is unreadable "
                    f"({type(e).__name__})")
    conn.close()
    return rows, None


def get_row(armory_dir, key):
    """(row_or_None, warning): one registry row by key. A MISSING or
    CORRUPT registry triggers the fail-closed rebuild first, then the
    lookup. Never raises."""
    rows, warnings, _rebuilt, _failed = _registry_with_rebuild(armory_dir)
    for row in rows:
        if row["key"] == key:
            return row, ("; ".join(warnings) if warnings else None)
    return None, ("; ".join(warnings) if warnings else None)


def _rebuild_registry(armory_dir):
    """Fail-closed rebuild after registry loss (MISSING or CORRUPT): scan
    the armory TOP LEVEL only for <uuidv7>.db files, read each db's meta
    saga (read_db_saga), and insert rows with the default path, waylaid
    NULL, and dismantle_count 0. Unreadable dbs are skipped with a
    warning; a saga collision inside the scan is skipped with a warning
    (best-effort). Writes only when there is something to record -- a
    fresh empty armory stays file-free; a pre-existing (corrupt) registry
    file is replaced even when the scan finds nothing. Returns
    (rows, warnings, rebuilt): ``rebuilt`` is True only when a registry
    file was actually written."""
    warnings = []
    found = {}
    try:
        entries = sorted(os.listdir(armory_dir))
    except OSError:
        entries = []
    for name in entries:
        if name.endswith(".db") and KEY_RE.match(name[:-3]) \
                and os.path.isfile(os.path.join(armory_dir, name)):
            key = name[:-3]
            saga, warn = read_db_saga(os.path.join(armory_dir, name))
            if warn:
                warnings.append(warn)
            found[key] = saga
    path = registry_path(armory_dir)
    pre_existing = os.path.isfile(path)
    if pre_existing:
        # the corrupt file is replaced outright (a torn database cannot be
        # repaired in place; the scan is the new truth)
        for victim in (path, path + "-wal", path + "-shm"):
            try:
                os.remove(victim)
            except OSError:
                pass
    if not found and not pre_existing:
        return [], warnings, False, None   # fresh empty armory: file-free
    try:
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        try:
            _ensure_schema(conn)
            for key in sorted(found):
                try:
                    conn.execute(
                        "INSERT INTO vambraces (vambrace_id, saga, waylaid, "
                        "dismantle_count, path) VALUES (?, ?, NULL, 0, ?)",
                        (key, found[key],
                         os.path.join(armory_dir, key + ".db")))
                except sqlite3.IntegrityError:
                    warnings.append(
                        f"rebuild: registry row for {key} rejected "
                        "(duplicate key or saga)")
            conn.commit()
            rows = _fetch_rows(conn)
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as e:
        failed = (f"registry rebuild failed to write {REGISTRY_NAME} "
                  f"({type(e).__name__})")
        warnings.append(failed)
        return [], warnings, False, failed
    return rows, warnings, True, None


def _registry_with_rebuild(armory_dir):
    """(rows, warnings, rebuilt, failed): the registry rows; on MISSING or
    CORRUPT, treat as empty + warning and attempt the fail-closed rebuild.
    ``rebuilt`` is True when the rebuild wrote a registry file; ``failed``
    is a message when the rebuild could not write it. Shared by every
    registry reader (conflict check, inventory, row helpers)."""
    rows, read_warn = read_rows(armory_dir)
    if read_warn is None:
        return rows, [], False, None
    rows, warnings, rebuilt, failed = _rebuild_registry(armory_dir)
    warnings.insert(0, read_warn)
    return rows, warnings, rebuilt, failed


# ------------------------------------------------------------- the sagas

def read_db_saga(path):
    """(saga, warning): the in-db saga -- meta WHERE k='saga' -- read-only.
    (None, None) when unset; (None, warning) when the file is unreadable,
    corrupt, or lacks the meta table (a hand-touched db): it is SKIPPED,
    never blocks the action."""
    try:
        conn = autoexport.open_readonly(path)
    except (sqlite3.Error, OSError) as e:
        return None, (f"cannot open {os.path.basename(path)} read-only "
                      f"({type(e).__name__})")
    try:
        row = conn.execute(
            "SELECT v FROM meta WHERE k = ?", (SAGA_KEY,)).fetchone()
    except sqlite3.Error as e:
        return None, (f"cannot read saga of {os.path.basename(path)} "
                      f"({type(e).__name__})")
    finally:
        conn.close()
    return (row["v"] if row is not None else None), None


def known_sagas(armory_dir, exclude=None):
    """The conflict-check ground truth: the REGISTRY -- the record of
    location. Every row's saga, live and waylaid alike, read case-
    insensitively by the caller; the db meta scan is no longer the ground
    truth (it survives only as the rebuild source). Returns
    ({key: saga}, [warnings]); a missing/corrupt registry triggers the
    fail-closed rebuild and its warnings ride along. ``exclude`` drops one
    key (self-exclusion)."""
    rows, warnings, _rebuilt, _failed = _registry_with_rebuild(armory_dir)
    sagas = {}
    for row in rows:
        if row["key"] != exclude and row["saga"] is not None:
            sagas[row["key"]] = row["saga"]
    return sagas, warnings


def _warn_stderr(warnings):
    """Non-fatal diagnostics go to stderr, the server's established channel
    for warnings that must not shape the response (the autoexport-check and
    deflection-cache pattern)."""
    for warn in warnings:
        print(f"qatena: saga scan: {warn}", file=sys.stderr)


def find_saga_conflict(armory_dir, saga, exclude=None):
    """The key of ANOTHER vambrace already carrying ``saga`` (case-
    insensitive across live + waylaid -- every registry row counts), or
    None. Warnings for registry problems go to stderr and never block the
    action."""
    sags, warnings = known_sagas(armory_dir, exclude=exclude)
    _warn_stderr(warnings)
    for key, s in sorted(sags.items()):
        if s.lower() == saga.lower():
            return key
    return None


def set_db_saga(conn, saga):
    """One small RW transaction on an OPEN connection: upsert the meta
    'saga' row, or delete it when ``saga`` is None (clear). NO log row is
    minted (armory-level actions leave no db trace; draft, ratified 10.8).
    Returns the effective saga read back from the db (None when cleared)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        if saga is None:
            conn.execute("DELETE FROM meta WHERE k = ?", (SAGA_KEY,))
        else:
            conn.execute(
                "INSERT INTO meta (k, v) VALUES (?, ?) "
                "ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                (SAGA_KEY, saga),
            )
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    row = conn.execute(
        "SELECT v FROM meta WHERE k = ?", (SAGA_KEY,)).fetchone()
    return row["v"] if row is not None else None


def mirror_saga(armory_dir, key, saga):
    """The registry mirror, AFTER the in-db write succeeded: upsert/clear
    the registry row's saga for that key (None clears). A MISSING or
    CORRUPT registry is rebuilt first (best-effort); a mirror that had to
    rebuild, found no row to mirror, or failed to write returns a warning
    string -- it never raises and never fails the action (the db is
    truth); None on a clean mirror."""
    rebuild_note = None
    try:
        conn = _connect_registry(armory_dir)
    except (sqlite3.Error, OSError):
        _rows, warnings, _rebuilt, _failed = _rebuild_registry(armory_dir)
        _warn_stderr(warnings)
        rebuild_note = (f"armory registry {REGISTRY_NAME} was missing or "
                        "corrupt and was rebuilt during the saga mirror")
        try:
            conn = _connect_registry(armory_dir)
        except (sqlite3.Error, OSError):
            return (f"armory registry {REGISTRY_NAME} mirror failed: the "
                    "registry could not be read or rebuilt; the in-db saga "
                    "is authoritative")
    try:
        cur = conn.execute(
            "UPDATE vambraces SET saga = ? WHERE vambrace_id = ?",
            (saga, key))
        conn.execute("COMMIT")
    except sqlite3.Error as e:
        conn.close()
        return (f"armory registry {REGISTRY_NAME} mirror failed "
                f"({type(e).__name__}); the in-db saga is authoritative")
    if cur.rowcount == 0:
        conn.close()
        missing = (f"armory registry has no row for vambrace {key}: the "
                   "saga mirror could not land; the in-db saga is "
                   "authoritative")
        return f"{rebuild_note}; {missing}" if rebuild_note else missing
    conn.close()
    return rebuild_note


# ------------------------------------------------------------- row writes

def _force_create_registry(armory_dir):
    """Create the registry file outright (the WRITE path: the registry db
    is created on first write, never on a read). A corrupt pre-existing
    file is replaced."""
    path = registry_path(armory_dir)
    for victim in (path, path + "-wal", path + "-shm"):
        try:
            os.remove(victim)
        except OSError:
            pass
    conn = sqlite3.connect(path)
    try:
        _ensure_schema(conn)
    finally:
        conn.close()


def insert_row(armory_dir, key, saga, path):
    """Insert a fresh registry row (equip/acquire): (key, saga or None,
    waylaid NULL, dismantle_count 0, path). Returns (code, message):
    (None, None) on success; ('duplicate_name', msg) when the saga unique
    index rejects (the caller maps it to duplicate_name); ('registry_error',
    msg) for any other failure (the caller treats it as db_error + no-litter
    cleanup). Never raises. A missing/corrupt registry is rebuilt first
    (the fresh db is then in the scan); a row the rebuild already minted
    for this key is refined in place rather than double-inserted."""
    try:
        conn = _connect_registry(armory_dir)
    except (sqlite3.Error, OSError):
        _rows, warnings, _rebuilt, _failed = _rebuild_registry(armory_dir)
        _warn_stderr(warnings)
        try:
            conn = _connect_registry(armory_dir)
        except (sqlite3.Error, OSError):
            # a WRITE path: the registry is created on the first write --
            # force-create it outright when the rebuild had nothing to
            # record (e.g. a relocated equip: the fresh db is NOT at the
            # armory top level, so the scan finds nothing)
            try:
                _force_create_registry(armory_dir)
                conn = _connect_registry(armory_dir)
            except (sqlite3.Error, OSError):
                return ("registry_error",
                        f"armory registry {REGISTRY_NAME} could not be read "
                        "or rebuilt; the vambrace files are litter unless "
                        "cleaned")
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                "INSERT INTO vambraces (vambrace_id, saga, waylaid, "
                "dismantle_count, path) VALUES (?, ?, NULL, 0, ?)",
                (key, saga, path))
            conn.execute("COMMIT")
        except sqlite3.IntegrityError as e:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            # discriminate by STATE + message: SQLite reports the saga
            # index even when the PK clashes too
            msg = str(e).lower()
            existing = conn.execute(
                "SELECT 1 FROM vambraces WHERE vambrace_id = ?",
                (key,)).fetchone()
            if existing is not None:
                # the rebuild already recorded this key (the fresh db was
                # in the scan): refine the row instead of failing
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute(
                        "UPDATE vambraces SET saga = ?, waylaid = NULL, "
                        "dismantle_count = 0, path = ? WHERE vambrace_id = ?",
                        (saga, path, key))
                    conn.execute("COMMIT")
                    conn.close()
                    return (None, None)
                except sqlite3.IntegrityError:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    conn.close()
                    return ("duplicate_name",
                            f"saga {saga!r} is already taken in the armory "
                            "registry")
                except sqlite3.Error as e2:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    conn.close()
                    return ("registry_error",
                            f"armory registry row refine failed "
                            f"({type(e2).__name__})")
            # no row for this key: a saga unique-index rejection is the
            # caller's duplicate_name (the pre-mint conflict check missed
            # it); anything else (e.g. the path UNIQUE) is a registry error
            conn.close()
            if "saga" in msg:
                return ("duplicate_name",
                        f"saga {saga!r} is already taken in the armory "
                        "registry")
            return ("registry_error",
                    f"armory registry insert failed ({type(e).__name__}: "
                    f"{e})")
    except sqlite3.Error as e:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        conn.close()
        return ("registry_error",
                f"armory registry insert failed ({type(e).__name__})")
    conn.close()
    return (None, None)


def set_waylaid(armory_dir, key, timestamp):
    """Flag the row waylaid (waylay): waylaid = ``timestamp``,
    dismantle_count = 0 (a fresh suspension). Returns a warning string on
    failure, never raises."""
    return _simple_update(
        armory_dir, key,
        "UPDATE vambraces SET waylaid = ?, dismantle_count = 0 "
        "WHERE vambrace_id = ?", (timestamp, key))


def clear_waylaid(armory_dir, key):
    """Clear the waylay flag (recover): waylaid = NULL, dismantle_count = 0
    (the intent chain broke). Returns a warning string on failure, never
    raises."""
    return _simple_update(
        armory_dir, key,
        "UPDATE vambraces SET waylaid = NULL, dismantle_count = 0 "
        "WHERE vambrace_id = ?", (key,))


def set_path(armory_dir, key, path):
    """Relocate the row (move): path = ``path`` (an absolute location).
    Returns a warning string on failure, never raises."""
    return _simple_update(
        armory_dir, key,
        "UPDATE vambraces SET path = ? WHERE vambrace_id = ?", (path, key))


def find_path_owner(armory_dir, path, exclude_key=None):
    """The key of ANOTHER registry row already carrying ``path`` (the move
    collision pre-check), or None. Read-only; a missing/corrupt registry
    returns None (the registry path UNIQUE constraint is the backstop at
    write time)."""
    try:
        conn = _connect_registry(armory_dir)
    except (sqlite3.Error, OSError):
        return None
    row = None
    try:
        row = conn.execute(
            "SELECT vambrace_id FROM vambraces WHERE path = ?",
            (path,)).fetchone()
    except sqlite3.Error:
        row = None
    finally:
        conn.close()
    if row is not None and row["vambrace_id"] != exclude_key:
        return row["vambrace_id"]
    return None


def bump_dismantle_count(armory_dir, key, anomalous=False):
    """(count, warning): dismantle_count += 1, returning the new count.
    ``anomalous`` zeroes fail-closed instead: the tampered count is
    replaced by 1 (the zeroed count + this request). (None, warning) on
    failure -- the caller keeps its guards."""
    sql = ("UPDATE vambraces SET dismantle_count = 1 "
           "WHERE vambrace_id = ?") if anomalous else (
        "UPDATE vambraces SET dismantle_count = dismantle_count + 1 "
        "WHERE vambrace_id = ?")
    try:
        conn = _connect_registry(armory_dir)
    except (sqlite3.Error, OSError):
        return None, (f"armory registry {REGISTRY_NAME} is missing or "
                      "unreadable")
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(sql, (key,))
        if cur.rowcount == 0:
            conn.execute("ROLLBACK")
            conn.close()
            return None, f"armory registry has no row for vambrace {key}"
        row = conn.execute(
            "SELECT dismantle_count FROM vambraces WHERE vambrace_id = ?",
            (key,)).fetchone()
        conn.execute("COMMIT")
    except sqlite3.Error as e:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        conn.close()
        return None, (f"armory registry dismantle count update failed "
                      f"({type(e).__name__})")
    conn.close()
    return row["dismantle_count"], None


def delete_row(armory_dir, key):
    """Delete the registry row (dismantle request 3 -- ALWAYS, wherever
    the files live). Returns a warning string on failure, never raises."""
    return _simple_update(
        armory_dir, key,
        "DELETE FROM vambraces WHERE vambrace_id = ?", (key,))


def _simple_update(armory_dir, key, sql, params):
    """One small RW transaction on the registry; a missing/corrupt
    registry or a failed write returns a warning string, never raises."""
    try:
        conn = _connect_registry(armory_dir)
    except (sqlite3.Error, OSError):
        return (f"armory registry {REGISTRY_NAME} is missing or unreadable; "
                "the update did not land")
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(sql, params)
            conn.execute("COMMIT")
        except sqlite3.Error:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
    except sqlite3.Error as e:
        return (f"armory registry update failed ({type(e).__name__}); the "
                "registry may be stale")
    finally:
        conn.close()
    return None


# ------------------------------------------------------------- inventory

def _file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _file_modified(path):
    """ISO-8601 UTC (the tool-surface form) of the file's mtime, or None."""
    try:
        return db.ns_to_iso(int(os.path.getmtime(path) * 1_000_000_000))
    except OSError:
        return None


def inventory(armory_dir):
    """The inventory (draft 5.2), registry-driven: live = rows with
    waylaid NULL, waylaid = rows with a waylaid timestamp. Entries:
    {key, saga, size_bytes, modified} plus, for waylaid, waylaid_at /
    dismantle_requests (= dismantle_count) / dismantles_until_destroy.
    size/modified read from the file at the row's path (0/None when
    unreadable). NO directory scan for stray reporting. A missing/corrupt
    registry triggers the fail-closed rebuild (best-effort; relocated
    vambraces are stranded by registry loss) and flags registry_rebuilt
    when a registry file was written; registry_warning rides a failed
    registry write."""
    rows, warnings, rebuilt, failed = _registry_with_rebuild(armory_dir)
    _warn_stderr(warnings)
    live_entries = []
    waylaid_entries = []
    for row in rows:
        path = row["path"]
        if row["waylaid"] is None:
            live_entries.append({
                "key": row["key"],
                "saga": row["saga"],
                "size_bytes": _file_size(path),
                "modified": _file_modified(path),
            })
        else:
            n = row["dismantle_count"]
            if not isinstance(n, int):
                n = 0   # tampered shape: fail-closed display (0 requests)
            waylaid_entries.append({
                "key": row["key"],
                "saga": row["saga"],
                "waylaid_at": (row["waylaid"]
                               if isinstance(row["waylaid"], str) else None),
                "size_bytes": _file_size(path),
                "modified": _file_modified(path),
                "dismantle_requests": n,
                "dismantles_until_destroy": max(DISMANTLE_TOTAL - n, 0),
            })
    payload = {"live": live_entries, "waylaid": waylaid_entries}
    if rebuilt:
        payload["registry_rebuilt"] = True
    if failed:
        payload["registry_warning"] = failed
    return payload