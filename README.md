# Qatena
SQLite-based note storage for local AI agents, tailored to the freeform needs of complex personal creative projects.

## What it is

Durable, itemizable, addressable, and malleable note storage for local AI agents.
Notes (**chains**) decompose into individually addressable units (**blades**).
Cross-references (**reblades**) are first-class and traversable.
Chains can be filed under any number of **intentions** (view-level categories,
overlapping by design). Structure can be split, merged, and refiled without breaking
references.

It is a set of SQLite databases (one **vambrace** per project) behind a stdio MCP server
that exposes a small, composite, batch-capable verb surface — one logical operation per
call — with every invariant enforced server-side. Every call is routed by a **vambrace**
key (a vambrace's UUIDv7 identity) to its project's vambrace.

The `vambrace` verb creates vambraces and runs their lifecycle: `inventory` (both
populations), `status` (the running server's version and armory dir), `saga` (the
human-facing name), `furnish` (one-shot export; the `mythos` root snapshots the whole
vambrace), `acquire` (import a snapshot as a new vambrace), `move` (relocate a vambrace's
files), and `waylay` / `recover` / `dismantle` (suspend / resume / a three-step destroy —
flag-only, recorded in the armory registry; nothing moves).

## One armory, many vambraces

- Every project is its own **vambrace** — a single self-contained database file in one shared
  **armory** dir, addressed by a minted UUIDv7 key; every call lands on exactly that file.
- The armory's bookkeeping is a small SQLite registry, `<armory>/armory.db`: identity, saga,
  lifecycle flags, and file path — the record of which vambraces exist and where their files live.
- Projects are born with `equip`, and a **saga** gives each one a human-facing name that
  travels with the file.
- A project's lifecycle is a flag in the registry, not a location: **live**, **waylaid**
  (suspended — not routable, exports inert), or gone after `dismantle`; `move` relocates a
  vambrace's files without disturbing its lifecycle.
- A whole project travels as one unit: `furnish` snapshots the entire vambrace (a **mythos**),
  and `acquire` imports that snapshot as a *new* vambrace — notes and links arrive intact.

## Malleable notes

- A note is a **chain** — the pin, expanded: a header over an ordered body of **blades**, the
  bullets themselves, now individually addressable, so any single one can be created, edited,
  moved, or deleted without touching the rest.
- Structure is data, not a fixed tree: split a set of blades out into a new chain, fold one
  chain into another, or move a blade across chains — restructure without migration, and every
  link travels with its note.
- **Intentions** are views, not folders: a chain can belong to any number of them at once
  (including zero), and an intention any number of chains — overlapping is the design.
- **Reblades** are typed cross-references between entities — the link graph, followable
  hop by hop; a new blade that names an existing entity links itself on arrival.

## Summoning

- The point of the system is in-scope context: an agent summons the slice it needs — one note or
  bullet by address, a filtered population, or every place a phrase appears — not the whole
  project.
- Retrieval runs three ways: **precise** (fetch any entity by its UUID with `get`), **browsed**
  (list a space, filtered by intention, name, or state), and **chased** (`search` unions
  probes across chains, blades, intentions, open items, rulings, and the write timeline in one call).
- Context can also be followed instead of found: `follow` walks the reblade graph hop by hop
  from any note, so related material arrives through the connections you actually made.
- Context can be protected at the edge of a summon: any read can be **counted** before
  it is fetched (a window-honest how many would come back) or **spilled** to a file
  (json/ndjson) — the result lands where it is needed, not in the agent's context.
- The one current gap: time-based queries — summoning a slice by *when* it happened, not just
  *what* it is — are a pending feature.

## Creative-project tracking

- The note space is joined by two tracking spaces.
- **Open items** — the project's running list of loose ends: each with a state, an optional
  body, and freeform fields like due and priority.
- **Rulings** — settled judgments under one or more parents: the `ruling` verb (put / move /
  detach / delete), with an orphan rescue and a `force1` sole death gate.
- Open items are human-driven by design: the agent is a caretaker, and it works one item per
  call, no batch — the surface that must not get mangled gets no mangle path.
- Agent notes ride the same rails as everything else: a decision or a journal entry is just
  another note under a designated intention — summonable, linkable, and malleable like any
  other content, not a sidechannel.

## Furnish and autoexport

- Any part of the project — an intention, a single note, or one bullet — renders to a file on
  demand with `furnish`: one call, one file, the vambrace untouched, and you choose which layer
  of the link graph travels with it. The whole vambrace renders as a **mythos** snapshot —
  the shape `acquire` imports.
- `register_autoexport` makes a render live: it re-lands exactly when the stack changes and
  stays quiet while it doesn't — core worldbuilding kept current by a register is available
  to an agent from the first turn, not after re-summoning.
- A failed first export is not a dead end: the register is kept and the next write to the
  project retries; deregistering stops the watch and leaves the last file on disk.

## Semantic protections

- Every write lands all-or-nothing: one call, one transaction, and a failed batch rolls back
  entirely — the system would rather refuse a write than leave it half-landed, because a
  half-landed batch is easy to fix before it happens and nearly impossible after.
- Refusals leave memory, not a queue: a failed content write is parked in the per-vambrace
  **deflected write** cache for the next session — never auto-replayed, because creative work
  is not a financial record to be reconciled.
- The surface a confused agent can touch is deliberately small and hard-guarded: the 22 verbs
  are the whole surface (raw SQL is never exposed), and the invariants — gapless ordering,
  links that must resolve — are enforced server-side.
- The human-driven open-items space is one item per call: a nameless write can never mint a
  new item, and a repeated name returns the existing one instead of duplicating it.
- Destructive paths carry escape hatches: a live vambrace cannot be dismantled directly — it
  must be waylaid first, and waylaying requires a complete **mythos** snapshot, emitted and
  verified before the flag is set; the dismantle itself runs three escalating steps, each
  naming `recover` as the way back; and uncertainty never destroys — a missing or unreadable
  registry defers the destroy, it doesn't take the chance.

## Repo layout

- `qatena/` — the package: `server.py` (stdio MCP loop + the 22 tool definitions),
  `verbs.py` (the 21 routed verbs), `schema.py` (DDL + seeded registers), `autolink.py`
  (auto-linking), `db.py` (connection + timestamp helpers), `armory.py` (the armory
  registry `<armory>/armory.db`: inventory, saga, lifecycle flags, and file paths),
  `snapshot.py` (the mythos whole-vambrace snapshot codec), `autoexport.py` (register
  rendering + the child process), `uuid7.py`, `__main__.py`.
- `pyproject.toml` — packaging: setuptools flat layout, the `qatena` console script,
  dynamic version from `qatena.__version__`.
- `tests/` — stdlib `unittest` suite (no third-party dependencies).
- `SPEC.md` — the contract: conventions, DDL, the 22 tool schemas, error codes.
  `DESIGN.md` — the settled design it implements. `AGENTS.md` — local agent orientation
  (gitignored).

## Installing

```
pip install git+https://github.com/Qriist/Qatena.git@master
```

(or `pip install .` from a checkout). The install puts the `qatena` console script on PATH.

## Running the server

```
qatena
```

(or `python -m qatena`). The armory dir defaults to `%LOCALAPPDATA%\Qatena` (falling back to
`./.qatena` when `LOCALAPPDATA` is unset) and `QATENA_ARMORY` overrides it; the directory is
auto-created at start, and each vambrace is a file `<key>.db` inside it (relocatable with the
`move` action), created by the `vambrace` verb. The server speaks newline-delimited JSON-RPC 2.0 (MCP) on stdin/stdout until
stdin closes; all diagnostics go to stderr, never stdout.

## Running the tests

From the repo root:

```
python -m unittest discover -s tests -v
```

Stdlib only — no pytest, no new dependencies.

## Using it in goose

Add to the goose config (`~/.config/goose/config.yaml`):

```yaml
extensions:
  qatena:
    name: Qatena
    cmd: qatena
    args: []
    enabled: true
    type: stdio
    timeout: 300
```

The console script carries the entry point; no environment variables are needed.
`QATENA_ARMORY` remains available as an optional override when the armory should live
somewhere other than the default.

## Write surface

The 22-tool surface is the only write surface; raw SQL is deliberately not exposed. The agent
gets named, shape-checked operations instead: every write runs in one all-or-nothing
transaction, the DB path is never advertised in any tool, and invariants (gapless blade
order, endpoint validation, system history) are enforced server-side — so a bypassed write
leaves detectable inconsistency rather than silent corruption.

A failed content write is not lost: it parks in the per-vambrace `deflected_writes` cache
(readable via `list`, erasable via `deflected_write`) — memory for the next session, never
auto-replayed.
