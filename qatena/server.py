"""Qatena MCP stdio server (SPEC 1.9, 3).

Transport: newline-delimited JSON (one JSON-RPC 2.0 object per line, UTF-8).
Nothing but MCP messages goes to stdout; all diagnostics go to stderr.
Multi-vambrace: every non-vambrace call routes to a vambrace file via its
``vambrace`` key; the ``vambrace`` verb creates vambraces. Serial message loop
until stdin EOF; ``serve(armory_dir) -> 0``.
"""

import json
import os
import re
import shutil
import sqlite3
import sys

from . import __version__, armory, autoexport, db, schema, snapshot, uuid7
from .verbs import (
    VerbError,
    _WRITE_DISPATCH,
    _hist_attached,
    _history_uuid_ordinal,
    _main_uuid_ordinal,
    _op_id,
    _op_token,
    _register_write_id,
    _resolve_endpoint,
    _vambrace_op_row,
    canon_args,
    execute,
    next_history_id,
    seed_intentions,
)

# The 22 tools: 19 from SPEC.md 3.1-3.19 (same JSON, no rewording) + the
# deflected_write cache eraser (SPEC deflected_writes 6) + the intention
# write surface (SPEC 3.21) + the ruling write surface (ruled 2026-12-03).
TOOLS = [
    {
        "name": "chain_put",
        "description": "Create or update a chain (note). Address by chain_id or name; if neither matches, a fresh UUIDv7 is minted and the name is required. Presence-mask: only supplied fields change. Intentions, if present, merge membership add-only: each supplied entry is upserted by name (absent intentions are created - no_autolink defaults to 0, or the value given; an existing intention's no_autolink updates only if supplied); memberships not in the list are preserved. Omit to leave membership unchanged. Rulings, if present, ride the write: each entry is upserted by name and gains the chain as a live parent (a fresh ruling mints its `ruling / put` ride-along row). Returns the chain composite, the upserted rulings (when supplied), and the minted write id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "chain_id": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Chain uuid. Takes precedence over name."
                },
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Chain name (alias). Unique within the chain space, case-insensitive."
                },
                "intentions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {
                                "type": "string",
                                "minLength": 1
                            },
                            "no_autolink": {
                                "type": "integer",
                                "enum": [
                                    0,
                                    1
                                ],
                                "description": "Presence-masked; default 0 on mint. 1 = excluded from the autolink alias registry entirely."
                            }
                        },
                        "required": [
                            "name"
                        ]
                    },
                    "description": "If present, merges membership add-only: each supplied entry is upserted by name (absent intentions are created - no_autolink defaults to 0, or the value given; an existing intention's no_autolink updates only if supplied); memberships not in the list are preserved. Omit to leave membership unchanged."
                },
                "rulings": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {
                                "type": "string",
                                "minLength": 1,
                                "description": "Ruling name (creation key; upsert key for existing rulings)."
                            },
                            "state": {
                                "type": "string",
                                "enum": [
                                    "active",
                                    "corrected",
                                    "deferred",
                                    "final",
                                    "obsolete",
                                    "proposed",
                                    "rejected",
                                    "retracted",
                                    "superseded"
                                ],
                                "description": "Ruling state; default active on a fresh mint; validated against the ruling_states register."
                            },
                            "body": {
                                "type": "string",
                                "description": "Ruling body."
                            }
                        },
                        "required": [
                            "name"
                        ]
                    },
                    "description": "Rulings created/updated by NAME, riding this write: each named entry makes the host a live parent of that ruling (a disk-only `ruled-at` edge + ruling_order slot when absent); a fresh entry additionally mints one `ruling / put` ride-along row following the host's primary row (array order); an existing entry's state/body change -- or a FRESH host edge (a parent-gain; the uniform-shape fix, user ruling 2026-12-27) -- claims one history row; absent = no ruling change. The response carries the upserted rulings (uuid + name)."
                }
            },
            "minProperties": 1,
            "required": [
                "vambrace"
            ]
        }
    },
    {
        "name": "chain_delete",
        "description": "Delete a chain by chain_id or name. Blades and intention memberships are cascade-deleted; outgoing reblades are cascade-deleted and incoming reblades are preserved and reported in the response (they may still be meaningful). Returns the list of incoming reblades and the minted write id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "chain_id": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                },
                "name": {
                    "type": "string",
                    "minLength": 1
                }
            },
            "minProperties": 1,
            "required": [
                "vambrace"
            ]
        }
    },
    {
        "name": "chain_split",
        "description": "Carve a set of blades out of a source chain into a new chain. Blade UUIDs and their reblades travel intact. Blades are removed from the source and appended to the new chain in the order listed. The new chain starts tied to every intention the source chain is tied to, plus the optional intentions param's additions (entity upsert semantics, as in chain_put). Rulings carrying the source chain as a live parent are by default CLONED (the ruling keeps the source and gains the new chain; one row each); move_rulings transfers them (source -> new; one row each); stay_rulings leaves them under the source (zero rows); a split never cascade-kills a ruling. Returns both chain composites, the cloned/moved lists, and the minted write id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "source": {
                    "type": "string",
                    "description": "Source chain id or name."
                },
                "blades": {
                    "type": "array",
                    "items": {
                        "type": "string"
                    },
                    "minItems": 1,
                    "description": "Blade UUIDs to move, in the order they should appear in the new chain."
                },
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Name for the new chain."
                },
                "intentions": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {
                                "type": "string"
                            },
                            "no_autolink": {
                                "type": "integer",
                                "enum": [
                                    0,
                                    1
                                ],
                                "description": "Presence-masked; default 0 on mint. 1 = excluded from the autolink alias registry entirely."
                            }
                        },
                        "required": [
                            "name"
                        ]
                    },
                    "description": "Optional initial intention membership for the new chain."
                },
                "move_rulings": {
                    "type": "array",
                    "items": {
                        "type": "string"
                    },
                    "description": "Ruling UUIDs to transfer from the source to the new chain (one row each). Must be disjoint from stay_rulings; each must carry the source chain as a live parent."
                },
                "stay_rulings": {
                    "type": "array",
                    "items": {
                        "type": "string"
                    },
                    "description": "Ruling UUIDs that stay under the source chain only (zero rows). Must be disjoint from move_rulings; each must carry the source chain as a live parent."
                }
            },
            "required": [
                "vambrace",
                "source",
                "blades",
                "name"
            ]
        }
    },
    {
        "name": "chain_merge",
        "description": "Fold one chain into a survivor. The dissolved chain's blades are appended to the survivor in their order; intention memberships are unioned into the survivor; reblades aimed at the dissolved header are retargeted onto the survivor AND the dissolved chain's outgoing reblades are re-sourced onto the survivor (user ruling 2026-12-07); the dissolved header's UUID stops resolving (recoverable via history on that UUID). Blade UUIDs and their reblades are unchanged. Folded blades whose epithets collide in the survivor auto-dedupe to `epithet::blade_id`; the response then carries epithet_deduped (the mangled blade ids). Returns the survivor composite, the retargeted reblades, and the minted write id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "into": {
                    "type": "string",
                    "description": "Surviving chain id or name."
                },
                "fold": {
                    "type": "string",
                    "description": "Chain to dissolve (id or name)."
                }
            },
            "required": [
                "vambrace",
                "into",
                "fold"
            ]
        }
    },
    {
        "name": "blade_insert",
        "description": "Insert a blade into a chain at a 0-based index (default: end). Runs auto-linking: exact name matches mint name-ref reblades; near-matches are returned as candidates (never linked). Rulings, if present, ride the write: each entry is upserted by name and gains the new blade as a live parent (a fresh ruling mints its `ruling / put` ride-along row). Optional `epithet`: a key-like working-reference label, unique per chain (case-sensitive; empty/whitespace == absent); a per-chain collision auto-dedupes to `epithet::blade_id` and sets the response flag epithet_deduped. A blade with an epithet renders its text slot as {blade_epithet, blade_body}. Returns the new blade UUID, its index, minted reblades, candidates, the upserted rulings (when supplied), and the minted write id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "chain": {
                    "type": "string",
                    "description": "Target chain id or name."
                },
                "text": {
                    "type": "string",
                    "minLength": 1
                },
                "index": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "0-based position; omitted = append. Must be <= current blade count."
                },
                "epithet": {
                    "type": "string",
                    "description": "Optional working-reference label for the blade (NOT summonable content -- no alias entry, no name-ref target, no name-based resolution; addressing stays uuid + position). Unique per chain, CASE-SENSITIVE; empty/whitespace-only == absent. On a per-chain collision the stored epithet auto-dedupes to `epithet::blade_id` and the response carries the epithet_deduped flag. A blade WITH an epithet renders its text slot as {blade_epithet, blade_body}; without one, the body string."
                },
                "rulings": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {
                                "type": "string",
                                "minLength": 1,
                                "description": "Ruling name (creation key; upsert key for existing rulings)."
                            },
                            "state": {
                                "type": "string",
                                "enum": [
                                    "active",
                                    "corrected",
                                    "deferred",
                                    "final",
                                    "obsolete",
                                    "proposed",
                                    "rejected",
                                    "retracted",
                                    "superseded"
                                ],
                                "description": "Ruling state; default active on a fresh mint; validated against the ruling_states register."
                            },
                            "body": {
                                "type": "string",
                                "description": "Ruling body."
                            }
                        },
                        "required": [
                            "name"
                        ]
                    },
                    "description": "Rulings created/updated by NAME, riding this write: each named entry makes the host a live parent of that ruling (a disk-only `ruled-at` edge + ruling_order slot when absent); a fresh entry additionally mints one `ruling / put` ride-along row following the host's primary row (array order); an existing entry's state/body change -- or a FRESH host edge (a parent-gain; the uniform-shape fix, user ruling 2026-12-27) -- claims one history row; absent = no ruling change. The response carries the upserted rulings (uuid + name)."
                }
            },
            "required": [
                "vambrace",
                "chain",
                "text"
            ]
        }
    },
    {
        "name": "blade_edit",
        "description": "Replace a blade's text by UUID. Reconciles the blade's outgoing name-ref reblades: stale ones are deleted, new exact matches minted; near-matches returned as candidates. Optional `epithet`: renames the blade's working-reference label (a content change; empty/whitespace clears it); the same per-chain case-sensitive dedupe applies -- a collision retries as `epithet::blade_id` and sets the response flag epithet_deduped. Returns the updated blade, minted/deleted reblades, candidates, and the minted write id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "blade_id": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Blade UUID."
                },
                "text": {
                    "type": "string",
                    "minLength": 1
                },
                "epithet": {
                    "type": "string",
                    "description": "Optional working-reference label for the blade (NOT summonable content -- no alias entry, no name-ref target, no name-based resolution; addressing stays uuid + position). Unique per chain, CASE-SENSITIVE; empty/whitespace-only == absent. On a per-chain collision the stored epithet auto-dedupes to `epithet::blade_id` and the response carries the epithet_deduped flag. A blade WITH an epithet renders its text slot as {blade_epithet, blade_body}; without one, the body string."
                },
            },
            "required": [
                "vambrace",
                "blade_id",
                "text"
            ]
        }
    },
    {
        "name": "blade_move",
        "description": "Move a blade to a new position within its chain, or to another chain. blade_order is re-established gapless in the same transaction. The blade's UUID and reblades are unchanged. A cross-chain travel whose epithet collides in the destination auto-dedupes to `epithet::blade_id`; the response then carries the epithet_deduped flag. Returns the blade's new chain and index and the minted write id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "blade_id": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Blade UUID."
                },
                "to_chain": {
                    "type": "string",
                    "description": "Destination chain id or name; omitted = same chain."
                },
                "index": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "0-based destination position, measured after removal; omitted = end."
                }
            },
            "required": [
                "vambrace",
                "blade_id"
            ]
        }
    },
    {
        "name": "blade_delete",
        "description": "Delete a blade by UUID. Its outgoing reblades are cascade-deleted; incoming reblades are preserved and reported. blade_order is re-established gapless in the same transaction. Returns the incoming reblades and the minted write id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "blade_id": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Blade UUID."
                }
            },
            "required": [
                "vambrace",
                "blade_id"
            ]
        }
    },
    {
        "name": "batch",
        "description": "Execute a list of write ops (chain_put, chain_delete, chain_split, chain_merge, blade_insert, blade_edit, blade_move, blade_delete, reblade_put, reblade_delete) atomically: one transaction, all-or-nothing, applied in order. Later ops observe earlier ops' effects, including auto-linking. Returns per-op results (with minted/candidates where applicable) and the single minted write id. Any op failure rolls back the whole batch.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "ops": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "description": "PERMANENT (user ruling 2026-12-10): per-op args keys -- each op's arguments live under args_<verb> with that verb's fields explicitly declared, so the client always has an exact declaration to reconstruct from. The handler still accepts the nested `args` shape (wire callers / the battery).",
                        "properties": {
                            "op": {
                                "type": "string",
                                "enum": [
                                    "chain_put",
                                    "chain_delete",
                                    "chain_split",
                                    "chain_merge",
                                    "blade_insert",
                                    "blade_edit",
                                    "blade_move",
                                    "blade_delete",
                                    "reblade_put",
                                    "reblade_delete"
                                ]
                            },
                            "args_chain_put": {
                                "type": "object",
                                "properties": {
                                    "chain_id": {
                                        "type": "string",
                                        "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                                        "description": "Chain uuid. Takes precedence over name."
                                    },
                                    "name": {
                                        "type": "string",
                                        "minLength": 1,
                                        "description": "Chain name (alias). Unique within the chain space, case-insensitive."
                                    },
                                    "intentions": {
                                        "type": "array",
                                        "items": {
                                        "type": "object",
                                        "properties": {
                                            "name": {
                                                "type": "string",
                                                "minLength": 1
                                            },
                                            "no_autolink": {
                                                "type": "integer",
                                                "enum": [
                                                    0,
                                                    1
                                                ],
                                                "description": "Presence-masked; default 0 on mint. 1 = excluded from the autolink alias registry entirely."
                                            }
                                        },
                                        "required": [
                                            "name"
                                        ]
                                    },
                                        "description": "If present, merges membership add-only."
                                    },
                                    "rulings": {
                                        "type": "array",
                                        "items": {
                                        "type": "object",
                                        "properties": {
                                            "name": {
                                                "type": "string",
                                                "minLength": 1,
                                                "description": "Ruling name (creation key; upsert key for existing rulings)."
                                            },
                                            "state": {
                                                "type": "string",
                                                "enum": [
                                                    "active",
                                                    "corrected",
                                                    "deferred",
                                                    "final",
                                                    "obsolete",
                                                    "proposed",
                                                    "rejected",
                                                    "retracted",
                                                    "superseded"
                                                ],
                                                "description": "Ruling state; default active on a fresh mint; validated against the ruling_states register."
                                            },
                                            "body": {
                                                "type": "string",
                                                "description": "Ruling body."
                                            }
                                        },
                                        "required": [
                                            "name"
                                        ]
                                    },
                                        "description": "Rulings created/updated by NAME, riding this write."
                                    }
                                }
                            },
                            "args_chain_delete": {
                                "type": "object",
                                "properties": {
                                    "chain_id": {
                                        "type": "string",
                                        "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                                    },
                                    "name": {
                                        "type": "string",
                                        "minLength": 1
                                    }
                                }
                            },
                            "args_chain_split": {
                                "type": "object",
                                "properties": {
                                    "source": {
                                        "type": "string",
                                        "description": "Source chain id or name."
                                    },
                                    "blades": {
                                        "type": "array",
                                        "items": {
                                            "type": "string"
                                        },
                                        "minItems": 1,
                                        "description": "Blade UUIDs to move, in the order they should appear in the new chain."
                                    },
                                    "name": {
                                        "type": "string",
                                        "minLength": 1,
                                        "description": "Name for the new chain."
                                    },
                                    "intentions": {
                                        "type": "array",
                                        "items": {
                                        "type": "object",
                                        "properties": {
                                            "name": {
                                                "type": "string",
                                                "minLength": 1
                                            },
                                            "no_autolink": {
                                                "type": "integer",
                                                "enum": [
                                                    0,
                                                    1
                                                ],
                                                "description": "Presence-masked; default 0 on mint. 1 = excluded from the autolink alias registry entirely."
                                            }
                                        },
                                        "required": [
                                            "name"
                                        ]
                                    },
                                        "description": "Optional initial intention membership for the new chain."
                                    },
                                    "move_rulings": {
                                        "type": "array",
                                        "items": {
                                            "type": "string"
                                        },
                                        "description": "Ruling UUIDs to transfer from the source to the new chain."
                                    },
                                    "stay_rulings": {
                                        "type": "array",
                                        "items": {
                                            "type": "string"
                                        },
                                        "description": "Ruling UUIDs that stay under the source chain only."
                                    }
                                }
                            },
                            "args_chain_merge": {
                                "type": "object",
                                "properties": {
                                    "into": {
                                        "type": "string",
                                        "description": "Surviving chain id or name."
                                    },
                                    "fold": {
                                        "type": "string",
                                        "description": "Chain to dissolve (id or name)."
                                    }
                                }
                            },
                            "args_blade_insert": {
                                "type": "object",
                                "properties": {
                                    "chain": {
                                        "type": "string",
                                        "description": "Target chain id or name."
                                    },
                                    "text": {
                                        "type": "string",
                                        "minLength": 1
                                    },
                                    "index": {
                                        "type": "integer",
                                        "minimum": 0,
                                        "description": "0-based position; omitted = append."
                                    },
                                "epithet": {
                                    "type": "string",
                                    "description": "Optional working-reference label for the blade (NOT summonable content -- no alias entry, no name-ref target, no name-based resolution; addressing stays uuid + position). Unique per chain, CASE-SENSITIVE; empty/whitespace-only == absent. On a per-chain collision the stored epithet auto-dedupes to `epithet::blade_id` and the response carries the epithet_deduped flag. A blade WITH an epithet renders its text slot as {blade_epithet, blade_body}; without one, the body string."
                                },
                                    "rulings": {
                                        "type": "array",
                                        "items": {
                                        "type": "object",
                                        "properties": {
                                            "name": {
                                                "type": "string",
                                                "minLength": 1,
                                                "description": "Ruling name (creation key; upsert key for existing rulings)."
                                            },
                                            "state": {
                                                "type": "string",
                                                "enum": [
                                                    "active",
                                                    "corrected",
                                                    "deferred",
                                                    "final",
                                                    "obsolete",
                                                    "proposed",
                                                    "rejected",
                                                    "retracted",
                                                    "superseded"
                                                ],
                                                "description": "Ruling state; default active on a fresh mint; validated against the ruling_states register."
                                            },
                                            "body": {
                                                "type": "string",
                                                "description": "Ruling body."
                                            }
                                        },
                                        "required": [
                                            "name"
                                        ]
                                    },
                                        "description": "Rulings created/updated by NAME, riding this write."
                                    }
                                }
                            },
                            "args_blade_edit": {
                                "type": "object",
                                "properties": {
                                    "blade_id": {
                                        "type": "string",
                                        "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                                        "description": "Blade UUID."
                                    },
                                    "text": {
                                        "type": "string",
                                        "minLength": 1
                                    },
                                "epithet": {
                                    "type": "string",
                                    "description": "Optional working-reference label for the blade (NOT summonable content -- no alias entry, no name-ref target, no name-based resolution; addressing stays uuid + position). Unique per chain, CASE-SENSITIVE; empty/whitespace-only == absent. On a per-chain collision the stored epithet auto-dedupes to `epithet::blade_id` and the response carries the epithet_deduped flag. A blade WITH an epithet renders its text slot as {blade_epithet, blade_body}; without one, the body string."
                                },
                                }
                            },
                            "args_blade_move": {
                                "type": "object",
                                "properties": {
                                    "blade_id": {
                                        "type": "string",
                                        "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                                        "description": "Blade UUID."
                                    },
                                    "to_chain": {
                                        "type": "string",
                                        "description": "Destination chain id or name; omitted = same chain."
                                    },
                                    "index": {
                                        "type": "integer",
                                        "minimum": 0,
                                        "description": "0-based destination position, measured after removal; omitted = end."
                                    }
                                }
                            },
                            "args_blade_delete": {
                                "type": "object",
                                "properties": {
                                    "blade_id": {
                                        "type": "string",
                                        "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                                    }
                                }
                            },
                            "args_reblade_put": {
                                "type": "object",
                                "properties": {
                                    "src": {
                                        "type": "string",
                                        "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                                    },
                                    "dst": {
                                        "type": "string",
                                        "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                                    },
                                    "kind": {
                                        "type": "string",
                                        "enum": [
                                            "name-ref",
                                            "supersedes",
                                            "part-of",
                                            "source",
                                            "see",
                                            "conflict",
                                            "depends-on"
                                        ]
                                    },
                                    "note": {
                                        "type": [
                                            "string",
                                            "null"
                                        ],
                                        "description": "Link note. On a fresh add: recorded as given (omitted = NULL). On an existing (src, dst, kind): presence-masked -- omit to leave unchanged, explicit null clears, a string sets it."
                                    }
                                }
                            },
                            "args_reblade_delete": {
                                "type": "object",
                                "properties": {
                                    "src": {
                                        "type": "string",
                                        "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                                    },
                                    "dst": {
                                        "type": "string",
                                        "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                                    },
                                    "kind": {
                                        "type": "string",
                                        "enum": [
                                            "name-ref",
                                            "supersedes",
                                            "part-of",
                                            "source",
                                            "see",
                                            "conflict",
                                            "depends-on"
                                        ]
                                    }
                                }
                            }
                        },
                        "required": [
                            "op"
                        ]
                    }
                }
            },
            "required": [
                "vambrace",
                "ops"
            ]
        }
    },
    {
        "name": "reblade_put",
        "description": "Create-or-update an explicit typed link between two UUIDs. kind is the semantic relationship, never the endpoint type (that is implicit in the UUID). Endpoints must resolve in the tracked entity space (the timeline and registers are not endpoints). Create-or-update: on an existing (src, dst, kind) the note is presence-masked -- omit to leave it unchanged, explicit null clears, a string sets it (an identical re-add is a zero-row no-op); the endpoints and kind are never changed (remove the edge and re-add to change them). kind 'ruled-at' is PROTECTED: ruling parentage lives in the ruling verb family and the structural verbs, so reblade_put / reblade_delete with that kind are rejected (protected_kind) and deflected. Returns the reblade and the minted write id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "src": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                },
                "dst": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                },
                "kind": {
                    "type": "string",
                    "enum": [
                        "name-ref",
                        "supersedes",
                        "part-of",
                        "source",
                        "see",
                        "conflict",
                        "depends-on"
                    ]
                },
                "note": {
                    "type": [
                        "string",
                        "null"
                    ],
                    "description": "Link note. On a fresh add: recorded as given (omitted = NULL). On an existing (src, dst, kind): presence-masked -- omit to leave unchanged, explicit null clears, a string sets it; a changed note claims one history row + the family row's post-image (ruled 2026-12-09)."
                }
                # NOTE: 'ruled-at' is deliberately ABSENT from this enum (the
                # reblade closure, ruled 2026-12-03): the public reblade
                # surface never touches ruling parentage (protected_kind).
            },
            "required": [
                "vambrace",
                "src",
                "dst",
                "kind"
            ]
        }
    },
    {
        "name": "reblade_delete",
        "description": "Remove the reblade identified by (src, dst, kind). Errors with not_found if absent. Returns the removed reblade and the minted write id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "src": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                },
                "dst": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                },
                "kind": {
                    "type": "string",
                    "enum": [
                        "name-ref",
                        "supersedes",
                        "part-of",
                        "source",
                        "see",
                        "conflict",
                        "depends-on"
                    ]
                }
            },
            "required": [
                "vambrace",
                "src",
                "dst",
                "kind"
            ]
        }
    },
    {
        "name": "open_item",
        "description": "Open-item tracking row (the human-driven space; the agent is a caretaker). action=put: create-or-update, presence-masked (only supplied fields change; explicit null clears a stored field, absent leaves it unchanged). Address by open_item_id (takes precedence) or name; a name-addressed put whose name already resolves to an item is idempotent (no clobber, no error; supplied fields apply as an update) and the response always carries the created marker (true on a fresh mint, false on a found one) on that path only. Hard guard: a missing/empty name plus an open_item_id that does not resolve to an open item is rejected not_found - creation always goes through a non-empty name, a nameless put can never mint. The body and all seven freeform fields are optional - a pure tracking row has no body. action=delete: by open_item_id or name; the row is deleted and its incoming reblades are preserved and reported in the response. State is validated against the open_item_states register (default open on mint); state is not clearable. action=put: the `rulings` param rides rulings (upserted by name) onto the item as a live parent. Returns the item's non-null fields (plus the upserted rulings when supplied) with the minted write id (put) or the deleted item with its incoming reblades (delete).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "action": {
                    "type": "string",
                    "enum": [
                        "put",
                        "delete"
                    ],
                    "description": "put = create-or-update presence-masked with explicit-null-clears; idempotent name-addressed put (always-present created marker on that path only); hard guard: missing/empty name + unresolvable open_item_id -> not_found. delete = by open_item_id or name, incoming reblades preserved and reported."
                },
                "open_item_id": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Open item uuid. Takes precedence over name."
                },
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Open item name. Creation key on a mint; a rename when supplied on an id-addressed put."
                },
                "state": {
                    "type": "string",
                    "enum": [
                        "open",
                        "shelved",
                        "resolved"
                    ],
                    "description": "Item state (default open on mint; validated against the open_item_states register)."
                },
                "text": {
                    "type": [
                        "string",
                        "null"
                    ],
                    "description": "Item body. Optional - a pure tracking row has no body. Omit to leave unchanged; explicit null clears."
                },
                "current": {
                    "type": [
                        "integer",
                        "null"
                    ],
                    "description": "Quantity tracking: current. Omit to leave unchanged; explicit null clears."
                },
                "pending": {
                    "type": [
                        "integer",
                        "null"
                    ],
                    "description": "Quantity tracking: pending. Omit to leave unchanged; explicit null clears."
                },
                "total": {
                    "type": [
                        "integer",
                        "null"
                    ],
                    "description": "Quantity tracking: total. Omit to leave unchanged; explicit null clears."
                },
                "next": {
                    "type": [
                        "string",
                        "null"
                    ],
                    "description": "Key-position tracking: next. Omit to leave unchanged; explicit null clears."
                },
                "last": {
                    "type": [
                        "string",
                        "null"
                    ],
                    "description": "Key-position tracking: last. Omit to leave unchanged; explicit null clears."
                },
                "due": {
                    "type": [
                        "string",
                        "null"
                    ],
                    "description": "Due date label. Omit to leave unchanged; explicit null clears."
                },
                "priority": {
                    "type": [
                        "string",
                        "null"
                    ],
                    "description": "Priority label. Omit to leave unchanged; explicit null clears."
                },
                "rulings": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {
                                "type": "string",
                                "minLength": 1,
                                "description": "Ruling name (creation key; upsert key for existing rulings)."
                            },
                            "state": {
                                "type": "string",
                                "enum": [
                                    "active",
                                    "corrected",
                                    "deferred",
                                    "final",
                                    "obsolete",
                                    "proposed",
                                    "rejected",
                                    "retracted",
                                    "superseded"
                                ],
                                "description": "Ruling state; default active on a fresh mint; validated against the ruling_states register."
                            },
                            "body": {
                                "type": "string",
                                "description": "Ruling body."
                            }
                        },
                        "required": [
                            "name"
                        ]
                    },
                    "description": "Rulings created/updated by NAME, riding this write: each named entry makes the host a live parent of that ruling (a disk-only `ruled-at` edge + ruling_order slot when absent); a fresh entry additionally mints one `ruling / put` ride-along row following the host's primary row (array order); an existing entry's state/body change -- or a FRESH host edge (a parent-gain; the uniform-shape fix, user ruling 2026-12-27) -- claims one history row; absent = no ruling change. The response carries the upserted rulings (uuid + name)."
                }
            },
            "required": [
                "vambrace",
                "action"
            ]
        }
    },
    {
        "name": "intention",
        "description": "The write surface for the intention space. Actions: put (presence-masked upsert by name; intention_id takes precedence and must agree with a supplied name; a nameless put with an unresolvable intention_id is not_found and can never mint; the name-addressed response carries the created marker; no_autolink 0|1 default 0 on mint; put mints ONE history row on the intention's own uuid (a fresh mint always - a first appearance is a change; an existing entity whose refining variables change claims one history row), a no-op put mints nothing), rename (intention_id/name + required new_name; case-insensitive collision with another intention is duplicate_name, self excluded; mints its one history row; a rename onto the own name is a no-op write without a row; membership rows and the no_autolink flag travel), detach (required chain by id or name; deletes the membership row if present; idempotent - the response carries detached true|false and a no-op still occupies its write id; an actual removal moves the owning chain's updated and mints the membership-event row UNDER THE INTENTION - the subject, ruling 2026-12-06 - op `intention / detach`, the moved chain riding the family table; the intention's entity row is untouched; unknown intention or unresolvable chain is not_found), attach (required chain by id or name; adds the membership row if absent; idempotent - the response carries attached true|false and a no-op still occupies its write id; an actual addition moves the owning chain's updated and mints the membership-event row UNDER THE INTENTION - the subject, ruling 2026-12-06, symmetric with detach - op `intention / attach`, the added chain riding the family table; the intention's entity row is untouched; unknown intention or unresolvable chain is not_found), move (REQUIRED chain by id or name, or an ARRAY of them for a batch move; the SOURCE intention is addressed by intention_id/name -- the membership being popped; to_intention is the destination by id or name; relocates chain membership(s) from the source to the destination - the membership-side mirror of blade_move; ONE row mints per moved chain, subject = the source intention, the two non-subject endpoints (the chain + the destination) ride historical_intention_moves; a to_intention NAME that does not resolve is MINTED (an intention / put ride-along, emitted BEFORE the move rows), an unresolvable ID is not_found; to == from is a true no-op (moved: 0, nothing bumped); a chain NOT under the source deflects not_found (ATOMIC - one bad chain fails the whole batched call, no partial success); a chain ALREADY under the destination is a non-blocking dedupe (the detach leg runs, the attach leg no-ops, the row still mints); the response carries moved), delete (rejects not_empty while member chains OR ruling parents exist; nothing is deleted -- intentions are valid ruling carriers, user ruling 2026-12-18). Only put mints the entity row (move's fresh-destination mint is a put ride-along). Returns the intention record and the minted write id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "action": {
                    "type": "string",
                    "enum": [
                        "put",
                        "rename",
                        "detach",
                        "attach",
                        "move",
                        "delete"
                    ],
                },
                "intention_id": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Intention uuid. Takes precedence over name."
                },
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Intention name (creation key on a put mint; addresses the intention otherwise).",
                },
                "new_name": {
                    "type": "string",
                    "minLength": 1,
                    "description": "rename only: the new name."
                },
                "chain": {
                    "anyOf": [
                        {
                            "type": "string",
                            "minLength": 1
                        },
                        {
                            "type": "array",
                            "items": {
                                "type": "string",
                                "minLength": 1
                            },
                            "minItems": 1
                        }
                    ],
                    "description": "detach/attach: a single member chain, by id or name. move: a single chain OR an array of them (batch move), each by id or name."
                },
                "to_intention": {
                    "type": "string",
                    "minLength": 1,
                    "description": "move only: the destination intention, by id or name; a NAME that does not resolve is minted (an intention / put ride-along), an unresolvable id is not_found."
                },
                "no_autolink": {
                    "type": "integer",
                    "enum": [
                        0,
                        1
                    ],
                    "description": "put only: presence-masked; default 0 on mint. 1 = excluded from the autolink alias registry entirely."
                }
            },
            "required": [
                "vambrace",
                "action"
            ]
        }
    },
    {
        "name": "ruling",
        "description": "The write surface for the ruling space. A ruling sits under one or more parents (chains / blades / open items / intentions) via `ruled-at` edges, ordered per parent (the fourth ordering axis). Actions: put (upsert by name; parents = UUID array -- REQUIRED on a fresh mint, optional on an update (a found ruling already has a parent), deduped, each a chain / blade / open item / intention; fresh = one primary row, a row-changing update (a content column OR a gained parent) = one row, a no-op = zero rows; parent edges are disk-only and mint nothing), move (the 1:1 parentage transfer: requires EXACTLY one live parent, one history row + one admin row recording the transfer (moved-from -> moved-to); a move onto the current parent is a true no-op; the batch remove-then-add footgun is gone with the reblade closure), detach (pops the listed parents WITHOUT destroying the ruling; one history row per call + one admin row per detached parent, param order; a detach that would leave ZERO live parents is ORPHAN-RESCUED in the same transaction into the server-constant intention 'Orphaned Rulings' (the pen is born only on the first-ever orphanage; the response carries the orphaned marker); popping the pen as the SOLE live parent is REFUSED not_empty - with exactly one parent, ruling delete force1 is the verb that finishes the job), delete (default REJECTS not_empty returning ALL live parent UUIDs; force1 succeeds iff EXACTLY one live parent, minting exactly one forensic row - the sole death gate). Rulings are never autolink targets, and kind 'ruled-at' is protected on the public reblade surface (reblade_put / reblade_delete with it are rejected protected_kind and deflected). A parent that ends a verb empty contributes no ordering rows. Returns the ruling record, its post-verb live parents, and the minted write id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "action": {
                    "type": "string",
                    "enum": [
                        "put",
                        "move",
                        "detach",
                        "delete"
                    ]
                },
                "ruling_id": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Ruling uuid. Takes precedence over name."
                },
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Ruling name (the creation key on a put; addresses the ruling otherwise)."
                },
                "state": {
                    "type": "string",
                    "enum": [
                        "active",
                        "corrected",
                        "deferred",
                        "final",
                        "obsolete",
                        "proposed",
                        "rejected",
                        "retracted",
                        "superseded"
                    ],
                    "description": "put only: presence-masked; default active on mint; validated against the ruling_states register (a plain value - no transition logic)."
                },
                "body": {
                    "type": "string",
                    "description": "put only: the ruling's body."
                },
                "parents": {
                    "type": "array",
                    "items": {
                        "type": "string"
                    },
                    "minItems": 1,
                    "description": "put: the ruling's parents (chain / blade / open-item / intention UUIDs, deduped; REQUIRED on a fresh mint, optional on an update). detach: the parents to pop (rows mint in param order)."
                },
                "to_parent": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "move only: the target parent uuid (a chain / blade / open item / intention). A 1:1 transfer - the ruling must carry exactly one live parent."
                },
                "force1": {
                    "type": "boolean",
                    "description": "delete only: permit the death iff the ruling carries EXACTLY one live parent; the default refusal returns the live parent list."
                }
            },
            "required": [
                "vambrace",
                "action"
            ]
        }
    },
    {
        "name": "get",
        "description": "Fetch any tracked entity by UUID. get is the investigatory probe across the uuid space: the record keeps the bare id key and ALWAYS carries a top-level space naming the resolved entity space. Chains return the composite: header, ordered blades (blade_id, pos, text), and intention names. Blades return the blade plus its chain's name. Intentions, open items, and rulings return their bare records. A dissolved (merged) UUID returns not_found; the dissolving merge is recoverable via history on that UUID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "id": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                },
                "count": {
                    "type": "boolean",
                    "description": "Optional. When present, the response is {count, total} instead of the record: count = the response's size (a chain composite → its blade count, a bare record → 1, an unresolved UUID → 0; for get, total = count). Read-surface keys — the section after this one."
                },
                "emit_path": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Optional. Emit the result set to this file instead of returning it (parent directory must exist; atomic temp + os.replace); read-only against the armory — no timeline row, no signature, no register, no vambrace mutation. Not with count. Read-surface keys — the section after this one."
                },
                "emit_format": {
                    "type": "string",
                    "enum": ["json", "ndjson"],
                    "description": "With emit_path: json | ndjson only (md/csv stay with furnish stack renders); the emitted file is the bare payload — no envelope, no exported_at. Read-surface keys — the section after this one."
                }
            },
            "required": [
                "vambrace",
                "id"
            ]
        }
    },
    {
        "name": "search",
        "description": "Multi-probe union search across entity spaces: chain names, blade text, intention names, open item names/text, ruling names/bodies, the write timeline (op token only — the value slots dropped in the Phase-3 condensation). Probes are OR'd (substring, case-insensitive). Results are unioned, each with its entity space, UUID, name, and a context window around the match. Returns up to limit hits.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "probes": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "minLength": 1
                    },
                    "minItems": 1,
                    "description": "Search terms; unioned across spaces."
                },
                "spaces": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": [
                            "chain",
                            "blade",
                            "intention",
                            "open_item",
                            "ruling",
                            "log"
                        ]
                    },
                    "description": "Restrict to these entity spaces; omitted = all."
                },
                "context": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Characters of context on each side of a match. Default 120."
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Maximum hits. Default 50."
                },
                "count": {
                    "type": "boolean",
                    "description": "Optional. When present, the response is {count, total} instead of the hits: count = hits in the window (after limit), total = all hits. Read-surface keys — the section after this one."
                },
                "emit_path": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Optional. Emit the result set to this file instead of returning it (parent directory must exist; atomic temp + os.replace); read-only against the armory — no timeline row, no signature, no register, no vambrace mutation. Not with count. Read-surface keys — the section after this one."
                },
                "emit_format": {
                    "type": "string",
                    "enum": ["json", "ndjson"],
                    "description": "With emit_path: json | ndjson only (md/csv stay with furnish stack renders); the emitted file is the bare payload — no envelope, no exported_at. Read-surface keys — the section after this one."
                }
            },
            "required": [
                "vambrace",
                "probes"
            ]
        }
    },
    {
        "name": "list",
        "description": "List an entity space with filters. Returns bare records (chains as headers plus intention names; blade bodies only if include_blades). Filters are space-specific keys, ignored (with a warning in the response) where inapplicable: chains: intention (name), name_prefix; open items / rulings: state; the write timeline (`log`): one entry per request, keyed by the request's write_id (UUIDv7; entries carry write_id, ops, created, events); filters uuid (the request touched that entity), since, until (iso); deflected writes: state, since, until (iso); any space: name_prefix where the space has a name/alias field.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "space": {
                    "type": "string",
                    "enum": [
                        "chain",
                        "intention",
                        "open_item",
                        "ruling",
                        "log",
                        "deflected_write"
                    ]
                },
                "filter": {
                    "type": "object",
                    "properties": {
                        "intention": {
                            "type": "string"
                        },
                        "state": {
                            "type": "string"
                        },
                        "uuid": {
                            "type": "string",
                            "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                        },
                        "since": {
                            "type": "string",
                            "description": "iso, inclusive"
                        },
                        "until": {
                            "type": "string",
                            "description": "iso, inclusive"
                        },
                        "name_prefix": {
                            "type": "string"
                        }
                    }
                },
                "include_blades": {
                    "type": "boolean",
                    "description": "For space=chain: include ordered blades in each record. Default false."
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Default 50."
                },
                "offset": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Default 0."
                },
                "count": {
                    "type": "boolean",
                    "description": "Optional. When present, the response is {count, total} instead of the items: count = rows in the window (after limit / offset), total = all rows matching the filters. Read-surface keys — the section after this one."
                },
                "emit_path": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Optional. Emit the result set to this file instead of returning it (parent directory must exist; atomic temp + os.replace); read-only against the armory — no timeline row, no signature, no register, no vambrace mutation. Not with count. Read-surface keys — the section after this one."
                },
                "emit_format": {
                    "type": "string",
                    "enum": ["json", "ndjson"],
                    "description": "With emit_path: json | ndjson only (md/csv stay with furnish stack renders); the emitted file is the bare payload — no envelope, no exported_at. Read-surface keys — the section after this one."
                }
            },
            "required": [
                "vambrace",
                "space"
            ]
        }
    },
    {
        "name": "reblades_of",
        "description": "Incoming and/or outgoing reblades for a UUID, filterable by kind. Each edge is returned as {src, dst, kind, note, created} with both endpoints resolved: their entity space and name.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "id": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                },
                "direction": {
                    "type": "string",
                    "enum": [
                        "in",
                        "out",
                        "both"
                    ],
                    "description": "Default both."
                },
                "kind": {
                    "type": "string",
                    "enum": [
                        "name-ref",
                        "supersedes",
                        "part-of",
                        "source",
                        "see",
                        "conflict",
                        "depends-on",
                        "ruled-at"
                    ]
                },
                "count": {
                    "type": "boolean",
                    "description": "Optional. When present, the response is {count, total} instead of the edges: count = edges (no limit today, so count = total). Read-surface keys — the section after this one."
                },
                "emit_path": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Optional. Emit the result set to this file instead of returning it (parent directory must exist; atomic temp + os.replace); read-only against the armory — no timeline row, no signature, no register, no vambrace mutation. Not with count. Read-surface keys — the section after this one."
                },
                "emit_format": {
                    "type": "string",
                    "enum": ["json", "ndjson"],
                    "description": "With emit_path: json | ndjson only (md/csv stay with furnish stack renders); the emitted file is the bare payload — no envelope, no exported_at. Read-surface keys — the section after this one."
                }
            },
            "required": [
                "vambrace",
                "id"
            ]
        }
    },
    {
        "name": "follow",
        "description": "Multi-hop traversal from a UUID through the reblade graph. Returns visited nodes {uuid, name, space} with the edge kinds traversed, up to max_hops. Cycles are detected and pruned. Chain nodes include blades only if expand_chains.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "from": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                },
                "direction": {
                    "type": "string",
                    "enum": [
                        "out",
                        "in",
                        "both"
                    ],
                    "description": "Default out."
                },
                "kinds": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": [
                            "name-ref",
                            "supersedes",
                            "part-of",
                            "source",
                            "see",
                            "conflict",
                            "depends-on",
                            "ruled-at"
                        ]
                    },
                    "description": "Restrict traversal to these kinds; omitted = any kind."
                },
                "max_hops": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Default 2, maximum 5."
                },
                "expand_chains": {
                    "type": "boolean",
                    "description": "Include blades for chain nodes. Default false."
                },
                "count": {
                    "type": "boolean",
                    "description": "Optional. When present, the response is {count, total} instead of the nodes: count = visited nodes (no window today, so count = total). Read-surface keys — the section after this one."
                },
                "emit_path": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Optional. Emit the result set to this file instead of returning it (parent directory must exist; atomic temp + os.replace); read-only against the armory — no timeline row, no signature, no register, no vambrace mutation. Not with count. Read-surface keys — the section after this one."
                },
                "emit_format": {
                    "type": "string",
                    "enum": ["json", "ndjson"],
                    "description": "With emit_path: json | ndjson only (md/csv stay with furnish stack renders); the emitted file is the bare payload — no envelope, no exported_at. Read-surface keys — the section after this one."
                }
            },
            "required": [
                "vambrace",
                "from"
            ]
        }
    },
    {
        "name": "history",
        "description": "Event history for a UUID — the identity rows of the write timeline: which op touched which subject, in which request, when. Returns {genesis, history, trace}: genesis = the vambrace's sidecar birth-frame index as an ordered array (empty when no birth frame), each entry carrying kind, detail, history_id, created; history = limit-governed event rows (default 20), each self-describing (op, write_id, write_index, history_id, created) — identity-only since the Phase-3 condensation dropped the value slots — no join, no body; trace = every request touching the UUID via history_refs, each deepened with that request's event rows (the identity rows across every uuid the request touched) — the write is the why, one truth, same time window as the history page when it exists, else default 20. Carries no live state (current state is get's job); no include_live. The read-surface keys (count / emit_path / emit_format) apply — the section after this one.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "id": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$"
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Default 20."
                },
                "count": {
                    "type": "boolean",
                    "description": "Optional. When present, the response is {count, total} instead of {genesis, history, trace}: count = history rows in the window (the genesis frames are never counted), total = unwindowed. Read-surface keys — the section after this one."
                },
                "emit_path": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Optional. Emit the result set to this file instead of returning it (parent directory must exist; atomic temp + os.replace); read-only against the armory — no timeline row, no signature, no register, no vambrace mutation. Not with count. Read-surface keys — the section after this one."
                },
                "emit_format": {
                    "type": "string",
                    "enum": ["json", "ndjson"],
                    "description": "With emit_path: json | ndjson only (md/csv stay with furnish stack renders); the emitted file is the bare payload — no envelope, no exported_at. Read-surface keys — the section after this one."
                }
            },
            "required": [
                "vambrace",
                "id"
            ]
        }
    },
    {
        "name": "vambrace",
        "description": "Armory control. action=equip mints a UUIDv7, instantiates an empty Qatena database file named <UUIDv7>.db in the armory dir (or at an optional absolute 'path' — the user's VCS location; default <armory>/<key>.db; the path is NOT recorded in the vambrace's history), bootstraps its schema, and returns exactly {\"vambrace\": \"<UUIDv7>\"} — the vambrace's key, required on every other verb's call; it takes an optional 'saga' (the human-facing name), conflict-checked case-insensitively against the known sags before anything is minted. inventory is key-less with no parameters: both populations (live and waylaid) with saga, size, mtime, and the waylay dismantle counts. status is key-less with no parameters: returns {version, armory_dir} — the running server's version and the resolved armory dir, a window into server status; read-only, mints nothing. saga is key-bearing (live or waylaid keys; an unknown key is not_found): 'label' is presence-masked — omitted = no-change, a non-empty name = set/change; null or \"\" is rejected (validation_failed) - a saga can never be cleared. A supplied label that changes the stored saga mints one field-`saga` event under the vambrace's own key (NULL->name on first set, name->name' on change), carrying the write id in the response; a label equal to the current value is a zero-event write (the id is minted but unrecorded); an omitted label is not a write. acquire is key-less: REQUIRED 'path' (an existing readable file) + 'format' (md|csv|json|ndjson) import a whole-vambrace snapshot as a NEW vambrace - the mythos shape is required (stack-shaped files are rejected), entity UUIDs are preserved verbatim (reblades and the graph land intact; the source's timeline is NOT imported — the mythos carries no history layer), value registers are upserted from the imported rows, the birth frame is minted (the birth event under the new key + the genesis row, one write_id, riding the import's one spanning tx), and the effective saga (supplied > file-carried > none) conflict-checks before the mint. register_autoexport, deregister_autoexport, and furnish are key-bearing vambrace actions: alongside 'action' they take the vambrace's key as the 'vambrace' argument (validated fail-closed exactly like every routed verb — missing_vambrace / malformed_vambrace / unknown_vambrace), plus 'root' and 'emit_path', and 'emit_format' for register and furnish. register and deregister mint NO timeline event (ruled 2026-12-04: out of history tracking — not relevant to rebuilding a vambrace, and a replay would harm the user-facing tracking of desired exports; the autoexport_registers row is the record); a same-path format/fidelity replace, a sig-gated re-export, and furnish likewise mint no event. furnish is one-shot: root = a live intention/chain/blade uuid exports that stack to emit_path immediately; root = the literal 'mythos' snapshots the whole vambrace (all six spaces + meta). Both are read-only against the vambrace (no register row, no timeline row, no stored signature). The lifecycle actions are flag-only in the armory registry (NO file movement): waylay is key-bearing, live keys only, with REQUIRED emit_path + emit_format — an inline whole-vambrace snapshot (root = 'mythos') to emit_path, verified non-empty, before the registry row is flagged waylaid; recover is key-bearing, waylaid keys only — clears the waylay flag and resets the dismantle count; dismantle is key-bearing, waylaid keys only — requests 1-2 warn (dismantled: false) and request 3 destroys: the registry row is always deleted, and the vambrace files are deleted only when the row's path is inside the armory folder (a relocated vambrace keeps its files as intentional orphans); a live key is rejected with 'waylay first'. move is key-bearing, live AND waylaid keys — the relocation action (the lifecycle trio above are flag-only; move DOES move files): relocates the vambrace's files (main db + history sidecar) to a new location and updates the registry row; 'path' is the sentinel 'armory' (move back to the default <armory>/<key>.db) or an absolute destination (parent must exist, destination must be free); the db is closed first (SQLite drops the WAL of its own accord) and the move is REJECTED if -wal/-shm survive the close (the db is open elsewhere); only main.db + sidecar.db are moved (WAL files are never hand-moved); no history row; moving to the current path is a no-op. equip and acquire each mint the birth frame (the birth event + the genesis row, one write_id, one spanning tx). The saga set/change joins the timeline (SPEC 3.17); the other armory actions (incl. register/deregister) mint nothing. See SPEC 3.18.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "equip",
                        "inventory",
                        "status",
                        "saga",
                        "acquire",
                        "register_autoexport",
                        "deregister_autoexport",
                        "furnish",
                        "waylay",
                        "recover",
                        "dismantle",
                        "move"
                    ],
                    "description": "equip: key-less — mints a new vambrace (optional 'saga'; optional 'path' (absolute) places the vambrace files elsewhere (user VCS); default <armory>/<key>.db; not recorded in vambrace history). inventory: key-less, no other parameters — lists both populations (live and waylaid). status: key-less, no other parameters — returns {version, armory_dir}, a window into server status. saga: key-bearing (live or waylaid key; unknown key -> not_found) — 'label' presence-masked: omitted = no-change, a name = set/change; null or \"\" is rejected (a saga can never be cleared). acquire: key-less - REQUIRED 'path' + 'format', imports a whole-vambrace snapshot (the mythos shape; stack-shaped rejected) as a new vambrace with the birth frame (the birth event under the new key + the genesis row, one write_id; the source's timeline is not imported); the effective saga (supplied > file-carried > none) conflict-checks pre-mint. register_autoexport / deregister_autoexport / furnish: key-bearing — also pass 'vambrace' (the vambrace's key), 'root', and 'emit_path'; register_autoexport and furnish additionally require 'emit_format'. furnish is one-shot: root = a live intention/chain/blade uuid exports that stack to emit_path immediately, read-only against the vambrace (no register row, no log, no signature; reblade_fidelity selects the reblade layer for this render, default out); root = the literal 'mythos' snapshots the whole vambrace (reblade_fidelity is rejected if supplied). waylay: key-bearing, live keys only, REQUIRED 'emit_path' + 'emit_format' — the inline whole-vambrace snapshot (root = 'mythos') to emit_path, verified non-empty, before the registry row is flagged waylaid (flag-only: NO file movement; the suspended autoexport register count is info, not rejection). recover: key-bearing, waylaid keys only — flag-only: clears the waylay flag and resets the dismantle count (the intent chain broke; NO file movement). dismantle: key-bearing, waylaid keys only — requests 1-2 succeed with escalating warnings (dismantled: false) naming recover as the escape hatch; request 3 destroys: the registry row is always deleted, and the vambrace files are deleted only when the row's path is inside the armory folder (a live key is rejected with 'waylay first'). move: key-bearing, live AND waylaid keys — relocates the vambrace's files (main db + history sidecar) to a new location and updates the registry row; 'path' is the sentinel 'armory' (move back to the default <armory>/<key>.db) or an absolute destination (parent must exist, destination must be free); the db is closed first (SQLite drops the WAL of its own accord) and the move is REJECTED if -wal/-shm survive the close (the db is open elsewhere); only main.db + sidecar.db are moved (WAL files are never hand-moved); no history row; moving to the current path is a no-op. equip and acquire each mint the birth frame (the birth event + the genesis row, one write_id, one spanning tx)."
                },
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "For the key-bearing actions (register_autoexport / deregister_autoexport / furnish / saga / waylay / recover / dismantle / move): the vambrace's key (returned by action=equip; saga and move accept live or waylaid keys; waylay takes live keys only; recover and dismantle take waylaid keys only). Not used by equip, inventory, or status."
                },
                "root": {
                    "type": "string",
                    "description": "The stack root. furnish: the UUID of a live intention/chain/blade, or the literal 'mythos' (the whole-vambrace snapshot). register_autoexport: a LIVE intention, chain, or blade (the literal 'mythos' is rejected). deregister_autoexport: the registered root. Not used by equip, inventory, or saga."
                },
                "emit_path": {
                    "type": "string",
                    "minLength": 1,
                    "description": "For register_autoexport / deregister_autoexport / furnish / waylay: destination file path, used exactly as given; the parent directory must exist. Not used by equip, inventory, saga, recover, or dismantle."
                },
                "emit_format": {
                    "type": "string",
                    "enum": [
                        "md",
                        "csv",
                        "json",
                        "ndjson"
                    ],
                    "description": "For register_autoexport, furnish, and waylay: export format. register: re-registering the same root+path with a different format replaces it. Not used by equip or deregister."
                },
                "reblade_fidelity": {
                    "type": "string",
                    "enum": [
                        "none",
                        "in",
                        "out",
                        "both"
                    ],
                    "description": "For register_autoexport and furnish only: reblade layer (none|in|out|both). register: 'out' at creation, presence-masked on re-register, signed into the stack signature. furnish: the mode for this one-off stack render; omitted = 'out'; rejected if supplied with the mythos root. Not used by equip or deregister."
                },
                "label": {
                    "type": "string",
                    "description": "For action=saga only: the saga (the human-facing name of the vambrace), presence-masked — omitted = no-change, a non-empty name = set/change; null or \"\" is rejected (validation_failed) - a saga can never be cleared. A set runs a case-insensitive conflict check against the OTHER known sags (self excluded, live + waylaid). Not used by any other action."
                },
                "saga": {
                    "type": "string",
                    "description": "For action=equip or acquire: the human-facing name of the vambrace - stored in the database itself (meta 'saga'; it travels with the file) and mirrored in the armory registry. equip: omitted = no saga. acquire: omitted = the file-carried saga (or none); '' = deliberate none (beats file-carried); a conflicting name (case-insensitive, across live and waylaid) rejects before anything is minted. Not used by any other action."
                },
                "path": {
                    "type": "string",
                    "minLength": 1,
                    "description": "For action=acquire: the SOURCE file path of the whole-vambrace (mythos) snapshot to import, used exactly as given; the file must exist and be readable (acquire mints a NEW vambrace key - the key carried by the file is provenance, not identity; acquire's registry row always uses the default <armory>/<key>.db destination). For action=equip: an OPTIONAL ABSOLUTE destination path placing the new vambrace's files elsewhere (the user's VCS); the parent directory must exist and the path must not already exist; default <armory>/<key>.db; never recorded in the vambrace's history. For action=move: the DESTINATION - either the sentinel 'armory' (move back to the default <armory>/<key>.db) or an ABSOLUTE path (parent must exist, destination must be free); relocates an existing vambrace's files and updates the registry row. Not used by any other action."
                },
                "format": {
                    "type": "string",
                    "enum": [
                        "md",
                        "csv",
                        "json",
                        "ndjson"
                    ],
                    "description": "For action=acquire only: the snapshot format (the same codec as furnish: md|csv|json|ndjson). Not used by any other action."
                }
            },
            "required": [
                "action"
            ]
        }
    },
    {
        "name": "deflected_write",
        "description": "Manage the deflected-writes cache: failed content writes parked for post-compaction recovery. action=clear erases a row (by id) or a whole deflected batch (by group_id) from the backlog - for abandoned intents or intents satisfied by a variant call. Exactly one of id/group_id is required (both/neither -> validation_failed); idempotent on already-cleared rows; not_found if no row matches. Reads go through the generic list verb (space deflected_write). The cache is MEMORY, not an execution queue - re-issue deflected writes deliberately, against the current state.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vambrace": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Routing key: the UUIDv7 returned by vambrace (action=equip). Required — calls without a known key fail closed; there is no default vambrace."
                },
                "action": {
                    "type": "string",
                    "enum": [
                        "clear"
                    ]
                },
                "id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Row id of a single deflected write."
                },
                "group_id": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$",
                    "description": "Group a whole deflected batch."
                }
            },
            "required": [
                "vambrace",
                "action"
            ]
        }
    }
]

_DEFAULT_PROTOCOL_VERSION = "2025-06-18"

# Routing key format (SPEC 1.9): UUIDv7 — 36-char lowercase hyphenated, version nibble 7.
_VAMBRACE_KEY_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$")

# UUIDv7-strict (conform ruling 2026-12-28): the furnish root gate -- a
# root is a tracked entity's uuid, and every tracked uuid is a minted
# UUIDv7; core key identity validates version, not just shape.
_ANY_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _send(payload):
    """One MCP message per line on stdout, flushed immediately."""
    sys.stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _send_result(msg_id, result):
    _send({"jsonrpc": "2.0", "id": msg_id, "result": result})


def _send_error(msg_id, code, message):
    _send({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}})


def _tool_error(code, message):
    return {"error": {"code": code, "message": message}}


def _call_vambrace(armory_dir, arguments):
    """The vambrace verb itself: armory control (SPEC 1.9, 3.18).

    Key-less: ``equip`` (mint a vambrace; optional ``saga``),
    ``acquire`` (import a whole-vambrace snapshot file as a NEW vambrace
    -- the birth write rides the import tx), and
    ``inventory`` (list both populations). KEY-BEARING, validated fail-closed
    exactly like a routed verb: ``saga`` (works on live AND waylaid keys; an
    unknown key is not_found), ``register_autoexport``,
    ``deregister_autoexport``, and ``furnish`` (the renamed one-shot export:
    root = a live uuid renders that stack, root = 'mythos' snapshots the
    whole vambrace; read-only against the vambrace -- no register row, no
    timeline row, no stored signature), and the lifecycle actions -- ``waylay`` (live
    keys only: snapshot, verify, then flag the registry row waylaid -- no
    file movement), ``recover`` (waylaid keys only: clear the flag; the
    dismantle count resets), ``dismantle`` (waylaid keys only: requests
    1-2 warn, request 3 destroys). equip and acquire each mint the birth frame (the birth event
    + the genesis row, one write_id, one spanning tx); for the other armory
    actions the registry and the responses are the record (draft, ratified
    10.8); the sole timeline exception is the saga set/change (one
    field-`saga` event under the vambrace's own key when the value
    changes); register / deregister mint NO timeline event (ruled
    2026-12-04; the `autoexport_registers` row is the record).
    """
    action = arguments.get("action")
    if action == "equip":
        return _call_equip(armory_dir, arguments)
    if action == "inventory":
        return _call_inventory(armory_dir, arguments)
    if action == "status":
        return _call_status(armory_dir, arguments)
    if action == "saga":
        return _call_saga(armory_dir, arguments)
    if action == "acquire":
        return _call_acquire(armory_dir, arguments)
    if action == "register_autoexport":
        return _call_register_autoexport(armory_dir, arguments)
    if action == "deregister_autoexport":
        return _call_deregister_autoexport(armory_dir, arguments)
    if action == "furnish":
        return _call_furnish(armory_dir, arguments)
    if action == "waylay":
        return _call_waylay(armory_dir, arguments)
    if action == "recover":
        return _call_recover(armory_dir, arguments)
    if action == "dismantle":
        return _call_dismantle(armory_dir, arguments)
    if action == "move":
        return _call_move(armory_dir, arguments)
    return _tool_error(
        "unsupported_action",
        f"unsupported vambrace action {action!r} — v1 supports: equip, "
        "inventory, status, saga, acquire, register_autoexport, "
        "deregister_autoexport, furnish, waylay, recover, dismantle, move"), True


def _call_equip(armory_dir, arguments):
    """equip (SPEC 1.9, draft 5.1): key-less. The optional ``saga`` (the
    human-facing name) conflict-checks case-insensitively against the
    registry's known sags -- the registry IS the conflict ground truth --
    BEFORE minting, so a conflict rejects with no file litter and no
    registry entry. The optional ``path`` (absolute) places the vambrace
    files elsewhere (the user's VCS); the default is
    <armory>/<key>.db; the path NEVER mints into the vambrace's history
    (the registry lives outside the history layer).
    Success: mint, bootstrap, the history sidecar with the birth frame (the
    first request: the birth event + the saga event when supplied + the
    genesis row, one write_id, one spanning tx), then the registry row
    insert AFTER the birth tx commits -- a failed registry insert deletes
    the freshly minted files (equip's no-file-litter pattern) and returns
    db_error; a failed saga MIRROR never fails the action (the db is
    truth) -- the response carries registry_warning instead."""
    saga = arguments.get("saga")
    if saga is not None:
        if not isinstance(saga, str):
            return _tool_error("validation_failed",
                               "saga must be a string: omitted = no saga"), True
        saga = saga or None  # "" on a fresh db clears nothing: no saga
    dest = arguments.get("path")
    if dest is not None:
        if not isinstance(dest, str):
            return _tool_error("validation_failed",
                               "path must be a string: omitted = the default "
                               "<armory>/<key>.db"), True
        if not os.path.isabs(dest):
            return _tool_error("validation_failed",
                               f"equip path must be absolute: {dest!r}"), True
        parent = os.path.dirname(dest)
        if not os.path.isdir(parent):
            return _tool_error("validation_failed",
                               f"equip path parent directory does not exist: "
                               f"{parent!r}"), True
        if os.path.exists(dest):
            return _tool_error("validation_failed",
                               f"equip path already exists: {dest!r} (no "
                               "litter: refusing to overwrite)"), True
    if saga:
        offender = armory.find_saga_conflict(armory_dir, saga)
        if offender is not None:
            return _tool_error("duplicate_name",
                               f"saga {saga!r} already belongs to vambrace "
                               f"{offender}"), True
    key = uuid7.new_uuid7()
    path = dest if dest is not None else os.path.abspath(
        os.path.join(armory_dir, key + ".db"))
    conn = db.connect(path)
    try:
        schema.bootstrap(conn)
        _attach_history(conn, path)  # the sidecar: created eagerly at birth (SPEC 3.17)
        if saga:
            armory.set_db_saga(conn, saga)
        # the birth frame (SPEC 3.17, three-id model): the first request
        # of a fresh lineage. One write_id (UUIDv7) for the whole request;
        # per event, a dense global history_ordinal (minted in-tx via
        # next_history_id, then +1 per event), the event's 1-based
        # write_rank_ordinal, and the row's 1:1 twin in the main history_refs --
        # sidecar and mirror land in one spanning tx over both files, so
        # the two never fall out of sync. Order: event 1 = the birth
        # event under the vambrace's own key, event 2 = the supplied
        # saga (each op's own history row); the rows are IDENTITY-ONLY
        # (Phase-3 condensation) and the payload rides 1:1 in
        # hist.historical_vambrace_ops (the genesis row points at the
        # birth event's history_ordinal).
        # No raw body exists anywhere -- the write IS the why.
        now = db.now_ns()
        write_id = uuid7.new_uuid7()
        conn.execute("BEGIN IMMEDIATE")
        try:
            # walk 2 op 2: lockstep birth registration (both registries)
            main_ord, hist_ord = _register_write_id(conn, write_id)
            first = next_history_id(conn)
            events = [_op_token("equip", None, "")]
            if saga:
                events.append(_op_token("saga", None, ""))
            for i, op in enumerate(events, 1):
                hid = first + i - 1
                # (walk 2 pass G: the subject is the vambrace's own key --
                # the resolvers register it on-demand, both registries.
                # Phase-3 condensation: the row is IDENTITY-ONLY -- the
                # value slots are gone; the payload rides the family row.)
                conn.execute(
                    "INSERT INTO hist.history (history_ordinal, write_uuid_ordinal, "
                    "write_rank_ordinal, op_id, subject_uuid_ordinal, "
                    "timestamp) VALUES (?, ?, ?, ?, ?, ?)",
                    (hid, hist_ord, i, _op_id(conn, op), _history_uuid_ordinal(conn, key),
                     now))
                conn.execute(
                    "INSERT INTO history_refs (history_ordinal, write_uuid_ordinal, "
                    "write_rank_ordinal, subject_uuid_ordinal) VALUES (?, ?, ?, ?)",
                    (hid, main_ord, i, _main_uuid_ordinal(conn, key)))
                # the family row (1:1 with the claiming history row):
                # the equip birth is self-identifying (source_uuid =
                # self); the saga ride-along carries the value only.
                if op == _op_token("equip", None, ""):
                    _vambrace_op_row(conn, hid, op, source_uuid=key)
                elif op == _op_token("saga", None, ""):
                    _vambrace_op_row(conn, hid, op, saga=saga)
            conn.execute(
                "INSERT INTO hist.genesis (kind, detail, history_ordinal, "
                "created) VALUES ('equip', NULL, ?, ?)", (first, now))
            # the backbone seed (user ruling 2026-12-24; the pen is NOT
            # a seed, user ruling 2026-12-25): each term via the normal
            # put path (all absent on a fresh vambrace: all create),
            # riding this write -- the ranks continue from the birth
            # frame
            seed_intentions(conn, write_id, now,
                            rank_offset=len(events))
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
    except sqlite3.Error as e:
        # no file litter: a failed equip leaves no partial vambrace behind
        for name in _vambrace_files(path):
            try:
                os.remove(name)
            except OSError:
                pass
        return _tool_error("db_error", str(e)), True
    finally:
        conn.close()
    # the registry row lands AFTER the birth tx commits; the path is the
    # record of location and NEVER mints into the vambrace's history
    code, msg = armory.insert_row(armory_dir, key, saga or None, path)
    if code is not None:
        # no file litter: a failed registry insert leaves no orphan db
        for name in _vambrace_files(path):
            try:
                os.remove(name)
            except OSError:
                pass
        if code == "duplicate_name":
            return _tool_error("duplicate_name", msg), True
        return _tool_error("db_error", msg), True
    payload = {"vambrace": key}
    if saga:
        payload["saga"] = saga
        warning = armory.mirror_saga(armory_dir, key, saga)
        if warning:
            payload["registry_warning"] = warning
    payload["path"] = path
    return payload, False


def _call_acquire(armory_dir, arguments):
    """acquire (draft 5.4): key-less. Import a whole-vambrace (mythos)
    snapshot file as a NEW vambrace. Every step before the mint is a pure
    read/validate: the path is an existing readable file, the format is an
    allowed codec, the file parses as the mythos shape (a stack-shaped
    export is rejected verbatim), and the effective saga (supplied >
    file-carried > none) conflict-checks case-insensitively across live +
    waylaid. Only then is the key minted and the snapshot imported in one
    transaction (entity UUIDs verbatim; value registers upserted; the
    source's timeline is NOT imported -- the mythos carries no history
    layer; the history sidecar is created eagerly in the same tx, with
    the birth frame (the birth event under the new key + the genesis row,
    one write_id) riding the same commit; the registry and the response
    carry the rest). The registry row uses the DEFAULT path
    (<armory>/<key>.db) -- acquire's 'path' argument is the SOURCE file
    and is never repurposed as a destination. A rejected or
    failed acquire leaves nothing behind (equip's no-file-litter pattern,
    extended to a failed registry insert)."""
    path = arguments.get("path")
    if not isinstance(path, str) or not path:
        return _tool_error(
            "validation_failed",
            "path is required for acquire: a non-empty source file path "
            "for the mythos snapshot"), True
    if not os.path.isfile(path):
        return _tool_error("not_found",
                           f"acquire source not found: no file at {path!r}"), True
    fmt = arguments.get("format")
    if fmt not in autoexport.ALLOWED_FORMATS:
        return _tool_error(
            "validation_failed",
            f"format for acquire must be one of "
            f"{list(autoexport.ALLOWED_FORMATS)}: got {fmt!r}"), True
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        return _tool_error("not_found",
                           f"acquire source unreadable at {path!r}: "
                           f"{type(e).__name__}"), True
    try:
        payload = snapshot.parse_mythos(text, fmt)
    except ValueError as e:
        return _tool_error("validation_failed", str(e)), True
    saga = arguments.get("saga")
    if saga is None:
        saga = payload.get("saga") or None
    elif not isinstance(saga, str):
        return _tool_error(
            "validation_failed",
            "saga must be a string: omitted = the file-carried saga (or none)"), True
    else:
        saga = saga or None  # "" = deliberate none (beats the file-carried)
    if saga is not None and not isinstance(saga, str):
        return _tool_error(
            "validation_failed",
            f"file-carried saga is not a string: {saga!r}"), True
    if saga:
        offender = armory.find_saga_conflict(armory_dir, saga)
        if offender is not None:
            return _tool_error(
                "duplicate_name",
                f"saga {saga!r} already belongs to vambrace {offender}"), True
    key = uuid7.new_uuid7()
    db_path = os.path.abspath(os.path.join(armory_dir, key + ".db"))
    try:
        result = snapshot.import_mythos(db_path, key, payload, path, saga)
    except ValueError as e:
        # no file litter: a rejected acquire leaves no partial vambrace behind
        for name in _vambrace_files(db_path):
            try:
                os.remove(name)
            except OSError:
                pass
        return _tool_error("validation_failed", str(e)), True
    except sqlite3.Error as e:
        for name in _vambrace_files(db_path):
            try:
                os.remove(name)
            except OSError:
                pass
        return _tool_error("db_error", str(e)), True
    # the registry row lands AFTER the import tx commits (default path --
    # acquire takes no destination argument)
    code, msg = armory.insert_row(armory_dir, key, saga or None, db_path)
    if code is not None:
        for name in _vambrace_files(db_path):
            try:
                os.remove(name)
            except OSError:
                pass
        if code == "duplicate_name":
            return _tool_error("duplicate_name", msg), True
        return _tool_error("db_error", msg), True
    response = {"key": key}
    if saga:
        response["saga"] = saga
    response["imported"] = result["imported"]
    response["write_id"] = result["write_id"]
    if saga:
        warning = armory.mirror_saga(armory_dir, key, saga)
        if warning:
            response["registry_warning"] = warning
    return response, False


def _call_inventory(armory_dir, arguments):
    """inventory (draft 5.2): key-less, no parameters. Registry-driven:
    both populations -- live (waylaid NULL) and waylaid -- with saga/
    size/mtime and the dismantle counts; size/modified read from the
    file at each row's path. NO directory scan for stray reporting. A
    missing/corrupt registry triggers the fail-closed rebuild (best-
    effort) and flags registry_rebuilt."""
    return armory.inventory(armory_dir), False


def _call_status(armory_dir, arguments):
    """status: key-less, no parameters. A window into server status -- the
    running server's version (__version__) and the armory dir this server
    instance resolved. Read-only; mints nothing."""
    return {"version": __version__, "armory_dir": armory_dir}, False


def _resolve_saga_target(armory_dir, key):
    """Key check for the saga action: the same fail-closed missing/malformed
    codes as the routed verbs, but an unknown key (no registry row) is
    not_found -- an armory-level action, not a routed verb. The REGISTRY is
    the record of location: the row's path resolves the db file (live and
    waylaid alike). Returns (path, None) or (None, (payload, True))."""
    if not isinstance(key, str) or not key:
        return None, (_tool_error("missing_vambrace",
                                  "vambrace routing key is required — create a vambrace with the "
                                  "vambrace verb (action=equip) first"), True)
    if not _VAMBRACE_KEY_RE.match(key):
        return None, (_tool_error("malformed_vambrace",
                                  f"vambrace key must be a UUIDv7 (36-char lowercase, version 7): got {key!r}"), True)
    row, _warn = armory.get_row(armory_dir, key)
    if row is not None:
        return row["path"], None
    return None, (_tool_error("not_found",
                              f"unknown vambrace '{key}': no live or waylaid "
                              "database in the armory"), True)


def _saga_tx(conn, key, saga):
    """One spanning tx (SPEC 3.17/3.18) for the saga action: the meta
    'saga' row upsert (``saga`` is always a non-empty string: null/"" is
    rejected by the caller -- a saga can never be cleared) + the timeline.
    One write_id (UUIDv7) per call. When the label CHANGES the stored
    saga, one event is minted under the VAMBRACE'S OWN KEY (op `vambrace / saga`;
    the history row is IDENTITY-ONLY -- Phase-3 condensation -- and the saga
    value rides 1:1 in hist.historical_vambrace_ops -- new-value-only, so
    the old value is derivable under function replay) -- the sidecar history
    row + its 1:1 history_refs mirror (dense history_ordinal via next_history_id,
    write_rank_ordinal 1). A label equal to the current
    value is a zero-event write: the write_id is minted but unrecorded,
    never clawed back (a change is not an event). Returns
    (saga, write_id)."""
    write_id = uuid7.new_uuid7()
    conn.execute("BEGIN IMMEDIATE")
    try:
        # walk 2 op 2: lockstep birth registration (both registries)
        main_ord, hist_ord = _register_write_id(conn, write_id)
        row = conn.execute(
            "SELECT v FROM meta WHERE k = ?", (armory.SAGA_KEY,)).fetchone()
        current = row["v"] if row is not None else None
        conn.execute(
            "INSERT INTO meta (k, v) VALUES (?, ?) "
            "ON CONFLICT(k) DO UPDATE SET v = excluded.v",
            (armory.SAGA_KEY, saga))
        if current != saga:
            op = _op_token("saga", None, "")
            hid = next_history_id(conn)
            # Phase-3 condensation: the row is IDENTITY-ONLY -- the
            # saga value rides historical_vambrace_ops (the family row).
            # walk 2 pass G: the subject is the vambrace's own key --
            # the resolvers register it on-demand, both registries.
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
            _vambrace_op_row(conn, hid, op, saga=saga)
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    return saga, write_id


def _call_saga(armory_dir, arguments):
    """saga (draft 5.3): key-bearing; works on live AND waylaid keys.
    Presence-masked ``label``: omitted = no-change (NOT a write -- no write
    id), a non-empty name = set/change -- the set path runs a case-
    insensitive conflict check against the OTHER known sags (self
    excluded). null or "" is rejected (validation_failed): a saga can
    never be cleared to null or an empty string (it is the human-facing
    name; a set name can only be changed). Write order: one small spanning
    RW tx on the db (meta row +, when the label changes the stored saga,
    the field-`saga` event under the vambrace's own key + its 1:1
    history_refs mirror + the write id; a label equal to the current
    value is a zero-event write -- the id is minted but unrecorded) ->
    registry mirror; a failed mirror does not fail the action (the db is the
    source of truth) -- the response carries registry_warning instead. The
    response carries the write id whenever a label was supplied (SPEC
    3.18)."""
    key = arguments.get("vambrace")
    path, err = _resolve_saga_target(armory_dir, key)
    if err is not None:
        return err
    _ABSENT = object()
    label = arguments.get("label", _ABSENT)
    if label is _ABSENT:
        label = None  # omitted: the read path (no write)
    elif label is None or label == "" or not isinstance(label, str):
        return _tool_error(
            "validation_failed",
            "saga label must be a non-empty string: a saga can never be "
            'cleared to null or ""'), True
    conn = db.connect(path)
    write_id = None
    try:
        schema.bootstrap(conn)  # idempotent self-heal, as on every routed open
        _attach_history(conn, path)  # the sidecar travels with the db (SPEC 3.17)
        if label is None:
            row = conn.execute(
                "SELECT v FROM meta WHERE k = ?", (armory.SAGA_KEY,)).fetchone()
            saga = row["v"] if row is not None else None
        else:
            offender = armory.find_saga_conflict(armory_dir, label, exclude=key)
            if offender is not None:
                return _tool_error("duplicate_name",
                                   f"saga {label!r} already belongs to vambrace "
                                   f"{offender}"), True
            saga, write_id = _saga_tx(conn, key, label)
    except sqlite3.Error as e:
        return _tool_error("db_error", str(e)), True
    finally:
        conn.close()
    payload = {"key": key, "saga": saga}
    if label is not None:
        payload["write_id"] = write_id
        warning = armory.mirror_saga(armory_dir, key, saga)
        if warning:
            payload["registry_warning"] = warning
    return payload, False


def _validate_routing_key(key, armory_dir):
    """Shared fail-closed key check: routed verbs and key-bearing vambrace
    actions (SPEC 1.9). The REGISTRY is the ground truth: the row must
    exist (an unregistered stray file is not a vambrace), a waylaid key is
    not routable, and the row's path column resolves the db file -- a
    relocated vambrace routes to its actual location. Returns (path, None)
    or (None, (payload, True))."""
    if not isinstance(key, str) or not key:
        return None, (_tool_error("missing_vambrace",
                                  "vambrace routing key is required — create a vambrace with the "
                                  "vambrace verb (action=equip) first"), True)
    if not _VAMBRACE_KEY_RE.match(key):
        return None, (_tool_error("malformed_vambrace",
                                  f"vambrace key must be a UUIDv7 (36-char lowercase, version 7): got {key!r}"), True)
    row, _warn = armory.get_row(armory_dir, key)
    if row is None:
        return None, (_tool_error("unknown_vambrace",
                                  f"unknown vambrace '{key}': no such vambrace (create one with the vambrace verb)"), True)
    if row["waylaid"] is not None:
        return None, (_tool_error("unknown_vambrace",
                                  f"unknown vambrace '{key}': the vambrace is waylaid "
                                  f"(suspended, not routable) -- recover it first "
                                  f"(vambrace action=recover)"), True)
    path = row["path"]
    if not os.path.isfile(path):
        return None, (_tool_error("unknown_vambrace",
                                  f"unknown vambrace '{key}': the registry row points "
                                  f"at {path!r}, but the file is gone"), True)
    return path, None


def _sidecar_path(main_path):
    """The history sidecar beside a main db (db.sidecar_path; kept as the
    module-local name the server's file helpers use)."""
    return db.sidecar_path(main_path)


def _sidecar_files(main_path):
    """The history sidecar of a main db path, with its WAL side
    files."""
    sidecar = _sidecar_path(main_path)
    return [sidecar, sidecar + "-wal", sidecar + "-shm"]


def _vambrace_files(main_path):
    """The files of a vambrace as a unit (state IS file location):
    the main db with its WAL side files, then the history sidecar with
    its WAL side files -- the sidecar travels with the main db."""
    return [main_path, main_path + "-wal", main_path + "-shm"] + \
        _sidecar_files(main_path)


def _attach_history(conn, main_path):
    """The open-path history sidecar (SPEC 3.17), at every routed open:
    when <key>.history.db is missing (a pre-build vambrace) it is created
    and bootstrapped here with NO genesis row -- no false birth claim --
    then it is ATTACHed as 'hist' on this connection, BEFORE any
    transaction begins, so the spanning BEGIN IMMEDIATE..COMMIT covers
    both files: one COMMIT writes both, any failure rolls both back (plain
    SQLite multi-database transaction semantics; no recovery machinery).
    The sidecar gets the same pragmas as a direct open: WAL (persistent,
    a no-op once set) and synchronous NORMAL (per-connection)."""
    sidecar = _sidecar_path(main_path)
    if not os.path.exists(sidecar):
        sconn = db.connect(sidecar)
        try:
            schema.bootstrap_sidecar(sconn)
        finally:
            sconn.close()
    conn.execute("ATTACH DATABASE ? AS hist", (sidecar,))
    conn.execute("PRAGMA hist.journal_mode = WAL")
    conn.execute("PRAGMA hist.synchronous = NORMAL")
    # rename `created` -> `timestamp` on pre-existing sidecars at every
    # open (bootstrap_sidecar only fires on a MISSING sidecar, so a legacy
    # one would never see it otherwise); no-op on fresh sidecars
    schema.migrate_history_timestamp(conn, "hist")


# A stack is defined over intention -> chain -> blade only (SPEC 3.18).
_STACKABLE_ROOTS = ("intention", "chain", "blade")


def _register_tx(conn, now, root, space, emit_path, emit_format, reblade_fidelity=None):
    """Upsert the register row -- a MAIN-DB write only: the
    `autoexport_registers` row (identity (root_uuid, emit_path)); the
    write is EMPTY on the timeline -- the write_id is minted but
    unrecorded: no sidecar `history` row, no `history_refs` row, no
    timeline entry (ruled 2026-12-04: out of history tracking -- not
    relevant to rebuilding a vambrace, and a replay would harm the
    user-facing tracking of desired exports; the `autoexport_registers`
    row is the record). A same-path format/fidelity replace, a sig-gated
    re-export, and `furnish` likewise mint no timeline event.
    Re-registering with a different format OR reblade_fidelity replaces
    the row. reblade_fidelity is presence-masked: None = keep the stored
    value ('out' on creation). One write_id (UUIDv7) per call, minted but
    unrecorded. Returns (replaced, write_id, effective_fidelity)."""
    write_id = uuid7.new_uuid7()
    conn.execute("BEGIN IMMEDIATE")
    try:
        existing = conn.execute(
            "SELECT emit_format, reblade_fidelity FROM autoexport_registers "
            "WHERE root_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND emit_path = ?",
            (root, emit_path),
        ).fetchone()
        if existing is None:
            replaced = False
            fidelity = reblade_fidelity if reblade_fidelity is not None else "out"
            # walk 2 root_uuid normalization: the lockstep registration
            # seats the root's uuid before the row references it
            conn.execute(
                "INSERT INTO autoexport_registers "
                "(root_uuid_ordinal, emit_path, emit_format, reblade_fidelity, created) "
                "VALUES (?, ?, ?, ?, ?)",
                (_main_uuid_ordinal(conn, root), emit_path, emit_format,
                 fidelity, now),
            )
        else:
            fidelity = (reblade_fidelity if reblade_fidelity is not None
                        else existing["reblade_fidelity"])
            fid_changed = (reblade_fidelity is not None
                           and reblade_fidelity != existing["reblade_fidelity"])
            replaced = existing["emit_format"] != emit_format or fid_changed
            if replaced:
                conn.execute(
                    "UPDATE autoexport_registers SET emit_format = ?, reblade_fidelity = ? "
                    "WHERE root_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND emit_path = ?",
                    (emit_format, fidelity, root, emit_path),
                )
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    return replaced, write_id, fidelity


def _deregister_tx(conn, root, emit_path):
    """Delete the register row -- a MAIN-DB write only: the
    `autoexport_registers` row; the write is EMPTY on the timeline -- the
    write_id is minted but unrecorded: no sidecar `history` row, no
    `history_refs` row, no timeline entry (ruled 2026-12-04: out of
    history tracking -- not relevant to rebuilding a vambrace, and a
    replay would harm the user-facing tracking of desired exports; the
    `autoexport_registers` row was the record; the mirror of
    _register_tx). One write_id (UUIDv7) per call, minted but
    unrecorded. Returns the write_id."""
    write_id = uuid7.new_uuid7()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "DELETE FROM autoexport_registers WHERE root_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND emit_path = ?",
            (root, emit_path),
        )
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    return write_id


def _call_register_autoexport(armory_dir, arguments):
    """register_autoexport (SPEC 3.18): key-bearing; synchronous first export."""
    path, err = _validate_routing_key(arguments.get("vambrace"), armory_dir)
    if err is not None:
        return err
    root = arguments.get("root")
    if not isinstance(root, str) or not root:
        return _tool_error("validation_failed",
                           "root is required for register_autoexport: the uuid of a live "
                           "intention, chain, or blade"), True
    if root == "mythos":
        return _tool_error("validation_failed",
                           "register_autoexport root 'mythos' is not supported: register "
                           "roots must resolve to a live intention/chain/blade "
                           "(whole-vambrace autoexport is a future extension)"), True
    emit_path = arguments.get("emit_path")
    if not isinstance(emit_path, str) or not emit_path:
        return _tool_error("validation_failed",
                           "emit_path is required for register_autoexport: a non-empty "
                           "destination file path"), True
    parent = os.path.dirname(emit_path)
    if parent and not os.path.isdir(parent):
        return _tool_error("validation_failed",
                           f"emit_path parent directory does not exist: {parent!r}"), True
    emit_format = arguments.get("emit_format")
    if emit_format not in autoexport.ALLOWED_FORMATS:
        return _tool_error("validation_failed",
                           f"emit_format must be one of {list(autoexport.ALLOWED_FORMATS)}: "
                           f"got {emit_format!r}"), True
    reblade_fidelity = arguments.get("reblade_fidelity")
    if reblade_fidelity is not None and reblade_fidelity not in autoexport.REBLADE_FIDELITIES:
        return _tool_error("validation_failed",
                           "reblade_fidelity must be one of none, in, out, both"), True

    conn = db.connect(path)
    try:
        schema.bootstrap(conn)
        res = _resolve_endpoint(conn, root)
        if res is None:
            return _tool_error("not_found",
                               f"root {root} does not resolve to a live tracked entity"), True
        if res["space"] not in _STACKABLE_ROOTS:
            return _tool_error("validation_failed",
                               f"root space {res['space']!r} is not stackable (must be "
                               "intention, chain, or blade)"), True
        space = res["space"]
        now = db.now_ns()
        replaced, write_id, fidelity = _register_tx(
            conn, now, root, space, emit_path, emit_format, reblade_fidelity)
        payload = autoexport.compute_stack(conn, root, fidelity)
        # Synchronous first export (SPEC 3.18): registration is a setup call,
        # not a hot path — the response reports the initial write's outcome.
        exported, exported_at, export_error = True, None, None
        try:
            info = autoexport.export(path, root, emit_path, emit_format)
            exported_at = info["exported_at"]
        except Exception as e:  # self-healing: stale sig re-exports on next change
            exported, export_error = False, f"{type(e).__name__}: {e}"
        result = {
            "root": root,
            "root_space": space,
            "emit_path": emit_path,
            "emit_format": emit_format,
            "reblade_fidelity": fidelity,
            "stack": {"chains": payload["counts"]["chains"],
                      "blades": payload["counts"]["blades"]},
            "exported": exported,
            "exported_at": exported_at,
            "replaced": replaced,
            "write_id": write_id,
        }
        if export_error is not None:
            result["export_error"] = export_error
        return result, False
    except sqlite3.Error as e:
        return _tool_error("db_error", str(e)), True
    finally:
        conn.close()


def _call_deregister_autoexport(armory_dir, arguments):
    """deregister_autoexport (SPEC 3.18): key-bearing; the file stays on disk."""
    path, err = _validate_routing_key(arguments.get("vambrace"), armory_dir)
    if err is not None:
        return err
    root = arguments.get("root")
    if not isinstance(root, str) or not root:
        return _tool_error("validation_failed",
                           "root is required for deregister_autoexport: the registered "
                           "root uuid"), True
    emit_path = arguments.get("emit_path")
    if not isinstance(emit_path, str) or not emit_path:
        return _tool_error("validation_failed",
                           "emit_path is required for deregister_autoexport: the path "
                           "given at registration"), True

    conn = db.connect(path)
    try:
        schema.bootstrap(conn)
        row = conn.execute(
            "SELECT 1 FROM autoexport_registers WHERE root_uuid_ordinal = (SELECT uuid_ordinal FROM uuids WHERE uuid = ?) AND emit_path = ?",
            (root, emit_path),
        ).fetchone()
        if row is None:
            return _tool_error("not_found",
                               f"no autoexport register for root {root} at {emit_path!r}"), True
        write_id = _deregister_tx(conn, root, emit_path)
        return {"root": root, "emit_path": emit_path, "removed": True, "write_id": write_id}, False
    except sqlite3.Error as e:
        return _tool_error("db_error", str(e)), True
    finally:
        conn.close()


def _furnish_mythos(path, arguments):
    """furnish root='mythos' (draft 5.5/6): the whole-vambrace snapshot.

    Zero mutation: snapshot.write_mythos opens the vambrace READ-ONLY and
    never writes it -- no register row, no timeline row, no stored signature.
    reblade_fidelity is inapplicable (the whole db is the scope; no reblade
    layers) and is rejected if supplied. emit_path/emit_format are
    pre-validated by _call_furnish before the root dispatch."""
    if arguments.get("reblade_fidelity") is not None:
        return _tool_error("validation_failed",
                           "reblade_fidelity is inapplicable to a mythos furnish: "
                           "the whole vambrace is the scope (no reblade layers)"), True
    emit_path = arguments.get("emit_path")
    emit_format = arguments.get("emit_format")
    key = os.path.basename(path)[: -len(".db")]
    try:
        bytes_written = snapshot.write_mythos(path, key, emit_path, emit_format)
    except sqlite3.Error as e:
        return _tool_error("db_error", str(e)), True
    except Exception as e:
        return _tool_error("export_failed",
                           f"furnish write failed: {type(e).__name__}: {e}"), True
    return {
        "root": "mythos",
        "emit_path": emit_path,
        "emit_format": emit_format,
        "bytes": bytes_written,
        "exported": True,
    }, False


def _call_furnish(armory_dir, arguments):
    """furnish (SPEC 3.18): key-bearing ONE-SHOT (the renamed ``export``).

    ``root`` selects the scope:
      * a live entity uuid -- the stack export, byte-identical to the old
        one-shot export (mirrors the register_autoexport validation chain,
        then renders and writes the stack file immediately);
      * the literal "mythos" -- the whole-vambrace snapshot
        (qatena.snapshot.write_mythos: all six spaces + the meta);
      * anything else -- malformed, rejected immediately (a malformed root
        must never silently degrade into a wider scope).

    Deliberately read-only against the vambrace in both modes: no register
    row, no timeline row, no stored signature -- and so no
    schema.bootstrap on this path (the key check above already guarantees
    the vambrace file exists).
    """
    path, err = _validate_routing_key(arguments.get("vambrace"), armory_dir)
    if err is not None:
        return err
    emit_path = arguments.get("emit_path")
    if not isinstance(emit_path, str) or not emit_path:
        return _tool_error("validation_failed",
                           "emit_path is required for furnish: a non-empty "
                           "destination file path"), True
    parent = os.path.dirname(emit_path)
    if parent and not os.path.isdir(parent):
        return _tool_error("validation_failed",
                           f"emit_path parent directory does not exist: {parent!r}"), True
    emit_format = arguments.get("emit_format")
    if emit_format not in autoexport.ALLOWED_FORMATS:
        return _tool_error("validation_failed",
                           f"emit_format must be one of {list(autoexport.ALLOWED_FORMATS)}: "
                           f"got {emit_format!r}"), True
    root = arguments.get("root")
    if not isinstance(root, str) or not root:
        return _tool_error("validation_failed",
                           "root is required for furnish: the uuid of a live "
                           "intention, chain, or blade, or the literal 'mythos'"), True
    if root == "mythos":
        return _furnish_mythos(path, arguments)
    if not _ANY_UUID_RE.match(root):
        return _tool_error("malformed",
                           f"root {root!r} is malformed: furnish takes the uuid of a "
                           "live intention/chain/blade or the literal 'mythos'"), True
    reblade_fidelity = arguments.get("reblade_fidelity")
    if reblade_fidelity is not None and reblade_fidelity not in autoexport.REBLADE_FIDELITIES:
        return _tool_error("validation_failed",
                           "reblade_fidelity must be one of none, in, out, both"), True
    fidelity = reblade_fidelity if reblade_fidelity is not None else "out"

    conn = autoexport.open_readonly(path)
    try:
        res = _resolve_endpoint(conn, root)
        if res is None:
            return _tool_error("not_found",
                               f"root {root} does not resolve to a live tracked entity"), True
        if res["space"] not in _STACKABLE_ROOTS:
            return _tool_error("validation_failed",
                               f"root space {res['space']!r} is not stackable (must be "
                               "intention, chain, or blade)"), True
        space = res["space"]
        try:
            written = autoexport.write_export(
                conn, root, emit_path, emit_format, fidelity)
        except sqlite3.Error as e:
            return _tool_error("db_error", str(e)), True
        except Exception as e:
            return _tool_error("export_failed",
                               f"export write failed: {type(e).__name__}: {e}"), True
        if written is None:
            return _tool_error("not_found",
                               f"root {root} does not resolve to a live tracked entity"), True
        exported_at, counts = written
    except sqlite3.Error as e:
        return _tool_error("db_error", str(e)), True
    finally:
        conn.close()
    return {
        "root": root,
        "root_space": space,
        "emit_path": emit_path,
        "emit_format": emit_format,
        "reblade_fidelity": fidelity,
        "stack": {"chains": counts["chains"], "blades": counts["blades"]},
        "exported": True,
        "exported_at": exported_at,
    }, False


def _lifecycle_key_check(key):
    """The fail-closed missing/malformed key check for the lifecycle
    actions (waylay/recover/dismantle): the exact messages of
    _resolve_saga_target. Returns an error tuple, or None when the key is
    well-formed (the file-location check differs per action)."""
    if not isinstance(key, str) or not key:
        return _tool_error("missing_vambrace",
                           "vambrace routing key is required — create a vambrace with the "
                           "vambrace verb (action=equip) first"), True
    if not _VAMBRACE_KEY_RE.match(key):
        return _tool_error("malformed_vambrace",
                           f"vambrace key must be a UUIDv7 (36-char lowercase, version 7): got {key!r}"), True
    return None


def _register_count(path):
    """The autoexport register count of a vambrace file, READ-ONLY (the
    waylay/recover responses surface it as info: the registers ride with
    the file). Returns (count, None) or (None, error-string)."""
    conn = None
    try:
        conn = autoexport.open_readonly(path)
        return conn.execute(
            "SELECT COUNT(*) c FROM autoexport_registers").fetchone()["c"], None
    except sqlite3.Error as e:
        return None, str(e)
    finally:
        if conn is not None:
            conn.close()


def _call_waylay(armory_dir, arguments):
    """waylay (draft 5.6): key-bearing, LIVE keys only. FLAG-ONLY in the
    registry: an inline whole-vambrace snapshot (root='mythos') lands at
    emit_path and is verified non-empty, and only then does the registry
    row get flagged waylaid -- NO file movement (the registry row is the
    record; the db never moves). All-or-nothing against the armory: any
    rejection before the flag leaves the row untouched (a successful
    snapshot may remain on disk — a valid snapshot, kept; the server
    never deletes user files). No db timeline row (the db is never
    written). The suspended autoexport register count is info, not
    rejection: the registers ride with the vambrace, inert while waylaid,
    resuming on the next relevant write after recover (deregistering
    requires recover first — it is a routed action).
    """
    key = arguments.get("vambrace")
    err = _lifecycle_key_check(key)
    if err is not None:
        return err
    row, _warn = armory.get_row(armory_dir, key)
    if row is None:
        return _tool_error("not_found",
                           f"unknown vambrace '{key}': no live or waylaid "
                           "database in the armory"), True
    if row["waylaid"] is not None:
        return _tool_error("validation_failed",
                           f"vambrace '{key}' is already waylaid: recover it "
                           "(action=recover) or continue dismantling "
                           "(action=dismantle)"), True
    emit_path = arguments.get("emit_path")
    if not isinstance(emit_path, str) or not emit_path:
        return _tool_error("validation_failed",
                           "emit_path is required for waylay: a non-empty "
                           "destination file path for the pre-suspension "
                           "snapshot"), True
    parent = os.path.dirname(emit_path)
    if parent and not os.path.isdir(parent):
        return _tool_error("validation_failed",
                           f"emit_path parent directory does not exist: {parent!r}"), True
    emit_format = arguments.get("emit_format")
    if emit_format not in autoexport.ALLOWED_FORMATS:
        return _tool_error("validation_failed",
                           f"emit_format for waylay must be one of "
                           f"{list(autoexport.ALLOWED_FORMATS)}: got {emit_format!r}"), True
    try:
        written = snapshot.write_mythos(row["path"], key, emit_path, emit_format)
    except sqlite3.Error as e:
        return _tool_error("db_error", str(e)), True
    except Exception as e:
        return _tool_error("export_failed",
                           f"waylay snapshot failed: {type(e).__name__}: {e}"), True
    try:
        verified = os.path.isfile(emit_path) and os.path.getsize(emit_path) > 0
    except OSError:
        verified = False
    if not verified:
        return _tool_error("export_failed",
                           f"waylay verification failed: the snapshot did not land "
                           f"non-empty at {emit_path!r}; the vambrace stays live"), True
    registers, err_msg = _register_count(row["path"])
    if err_msg is not None:
        return _tool_error("db_error", err_msg), True
    now = db.ns_to_iso(db.now_ns())
    warning = armory.set_waylaid(armory_dir, key, now)
    payload = {
        "key": key,
        "waylaid": True,
        "export": {"path": emit_path, "bytes": written},
        "suspended_autoexport_registers": registers,
    }
    if registers:
        payload["note"] = (
            f"{registers} autoexport register(s) ride with the vambrace: "
            "they will not update while waylaid and resume on the next "
            "relevant write after recover. Nothing was deleted.")
    if warning:
        payload["registry_warning"] = warning
    return payload, False


def _call_recover(armory_dir, arguments):
    """recover (draft 5.7): key-bearing, WAYLAID keys only. FLAG-ONLY: the
    registry row's waylay flag clears and the dismantle count RESETS (the
    intent chain broke; a later re-waylay starts fresh at 0) -- NO file
    movement. No db timeline row. The autoexport register count is info:
    the registers ride with the vambrace, exports resume on the next
    relevant write."""
    key = arguments.get("vambrace")
    err = _lifecycle_key_check(key)
    if err is not None:
        return err
    row, _warn = armory.get_row(armory_dir, key)
    if row is None or row["waylaid"] is None:
        return _tool_error("not_found",
                           f"unknown waylaid vambrace '{key}': no waylaid "
                           "database for this key (waylay a live key first)"), True
    registers, err_msg = _register_count(row["path"])
    if err_msg is not None:
        return _tool_error("db_error", err_msg), True
    count_reset = row["dismantle_count"] > 0
    warning = armory.clear_waylaid(armory_dir, key)
    payload = {
        "key": key,
        "recovered": True,
        "count_reset": count_reset,
    }
    if registers:
        payload["note"] = (
            f"{registers} autoexport register(s) ride with the vambrace: "
            "exports resume on the next relevant write.")
    if warning:
        payload["registry_warning"] = warning
    return payload, False


def _call_dismantle(armory_dir, arguments):
    """dismantle (draft 5.8): key-bearing, WAYLAID keys only (a live key
    is rejected with 'waylay first' — the multi-step enforcement lives
    here). Requests 1-2 SUCCEED (not errors) with escalating warnings
    naming the saga, what the next request does, and recover <key> as the
    escape hatch; nothing is destroyed (dismantle_count increments).
    Request 3 destroys: the registry row is deleted ALWAYS; the vambrace
    FILES are deleted only when the row's path is inside the armory
    folder -- a relocated vambrace (path outside the armory) keeps its
    files as intentional orphans (ruled). Registered emit files on disk
    are orphaned — the server never deletes them. The count reads the
    row's dismantle_count STRICTLY; an anomalous count (not an int in
    0..DISMANTLE_TOTAL-1) zeroes fail-closed — uncertainty never
    destroys, it only delays. No db timeline row."""
    key = arguments.get("vambrace")
    err = _lifecycle_key_check(key)
    if err is not None:
        return err
    row, _warn = armory.get_row(armory_dir, key)
    if row is None:
        return _tool_error("not_found",
                           f"unknown waylaid vambrace '{key}': no database "
                           "for this key in the armory"), True
    if row["waylaid"] is None:
        return _tool_error("validation_failed",
                           f"vambrace '{key}' is LIVE: waylay it first "
                           "(action=waylay) — dismantle only acts on "
                           "waylaid vambraces"), True
    n = row["dismantle_count"]
    anomalous = not isinstance(n, int) or not (0 <= n < armory.DISMANTLE_TOTAL)
    if anomalous:
        n = 0
    if n == armory.DISMANTLE_TOTAL - 1:
        # the third request: the only destructive path
        path = row["path"]
        inside = (os.path.normcase(os.path.normpath(os.path.dirname(path)))
                  == os.path.normcase(
                      os.path.normpath(os.path.abspath(armory_dir))))
        if inside:
            try:
                os.remove(path)
            except OSError as e:
                return _tool_error("db_error",
                                   f"dismantle failed: {type(e).__name__}: {e}"), True
            # the sidecar + the main db's WAL side files travel with the db:
            # gone with it (absent is fine) -- _vambrace_files is the unit
            for name in _vambrace_files(path)[1:]:
                try:
                    os.remove(name)
                except OSError:
                    pass
        # relocated vambraces (path outside the armory): the row dies, the
        # files remain -- intentional orphans (ruled)
        warning = armory.delete_row(armory_dir, key)
        payload = {"key": key, "dismantled": True}
        if warning:
            payload["registry_warning"] = warning
        return payload, False
    now = db.ns_to_iso(db.now_ns())
    saga = row["saga"]
    subject = f"'{saga}'" if saga else f"key {key}"
    count, warn = armory.bump_dismantle_count(armory_dir, key,
                                              anomalous=anomalous)
    if count is None:
        return _tool_error("db_error", warn), True
    if anomalous:
        note = ("the recorded dismantle request count was anomalous; it was "
                "zeroed fail-closed")
        warn = f"{warn}; {note}" if warn else note
    if n == 0:
        msg = (f"request 1 of 3 for {subject}: nothing destroyed. The next "
               "request will still only warn; the THIRD request destroys the "
               "waylaid database permanently. To stop, recover this "
               f"vambrace (action=recover, vambrace={key}).")
    else:
        msg = (f"request 2 of 3 for {subject}: nothing destroyed yet. The "
               f"NEXT request will destroy the waylaid database PERMANENTLY. "
               f"To stop, recover this vambrace (action=recover, "
               f"vambrace={key}).")
    payload = {"key": key, "dismantled": False, "request": n + 1,
               "of": armory.DISMANTLE_TOTAL, "warning": msg}
    if warn:
        payload["registry_warning"] = warn
    return payload, False


def _call_move(armory_dir, arguments):
    """move: key-bearing, acts on BOTH populations (live and waylaid -- the
    lifecycle is flag-only, so relocating disturbs no state). Relocates the
    vambrace's files (the main db + its history sidecar) to a new absolute
    location and updates the registry row's path. The ``path`` argument is
    either the literal sentinel 'armory' (move back to the default
    <armory>/<key>.db) or an absolute destination path.

    Sequence (ruled 2026-12-23): validate -> open-and-close the db to force
    the WAL checkpoint -> REJECT the move if any -wal/-shm survive the close
    (the db is still open elsewhere) -> move ONLY main.db + sidecar.db (the
    WAL files are SQLite's to drop, never hand-moved) -> update the registry
    row. If the row update fails after the files moved, best-effort move the
    files back; a failed move-back surfaces as a registry_warning naming the
    stranded state -- never a silent split-brain. NEVER mints a history row
    (registry + file location are armory-level state, outside the history
    layer). Moving to the current path is a true no-op success."""
    key = arguments.get("vambrace")
    err = _lifecycle_key_check(key)
    if err is not None:
        return err
    row, _warn = armory.get_row(armory_dir, key)
    if row is None:
        return _tool_error("not_found",
                           f"unknown vambrace '{key}': no database for this "
                           "key in the armory"), True
    current = row["path"]
    # -- resolve the destination: the 'armory' sentinel or an absolute path
    path_arg = arguments.get("path")
    if path_arg == "armory":
        dest = os.path.abspath(os.path.join(armory_dir, key + ".db"))
    elif isinstance(path_arg, str) and path_arg:
        if not os.path.isabs(path_arg):
            return _tool_error("validation_failed",
                               "move path must be the sentinel 'armory' or an "
                               f"absolute path: got {path_arg!r}"), True
        dest = os.path.normpath(os.path.abspath(path_arg))
    else:
        return _tool_error("validation_failed",
                           "move requires 'path': the sentinel 'armory' "
                           "(move back to the default) or an absolute "
                           "destination path"), True
    # -- no-op: already at the destination (compare normalized, so a raw
    #    stored path and an equivalent normalized dest still match)
    if os.path.normcase(os.path.normpath(dest)) == \
            os.path.normcase(os.path.normpath(current)):
        return {"key": key, "path": current}, False
    # -- the destination must be free: parent dir exists, no file there, no
    #    other registry row there
    parent = os.path.dirname(dest)
    if not os.path.isdir(parent):
        return _tool_error("validation_failed",
                           f"move destination directory does not exist: "
                           f"{parent!r}"), True
    if os.path.exists(dest):
        return _tool_error("validation_failed",
                           f"move destination already exists: {dest!r}"), True
    owner = armory.find_path_owner(armory_dir, dest, exclude_key=key)
    if owner is not None:
        return _tool_error("validation_failed",
                           f"move destination {dest!r} already belongs to "
                           f"vambrace {owner}"), True
    # -- the source main db must exist (registry/disk agreement)
    if not os.path.isfile(current):
        return _tool_error("db_error",
                           f"move failed: the vambrace db is missing at "
                           f"{current!r} (registry and disk disagree)"), True
    sidecar = _sidecar_path(current)
    sidecar_exists = os.path.isfile(sidecar)
    targets = [current] + ([sidecar] if sidecar_exists else [])
    # -- close the db first: open-and-close forces the WAL checkpoint, so
    #    SQLite drops the -wal/-shm of its own accord (never hand-moved)
    for f in targets:
        try:
            conn = db.connect(f)
            conn.close()
        except sqlite3.Error:
            pass  # cannot force a checkpoint; the WAL check below is the gate
    # -- REJECT if any WAL side file survived the close (db open elsewhere)
    survivors = [f + suffix for f in targets
                 for suffix in ("-wal", "-shm") if os.path.exists(f + suffix)]
    if survivors:
        return _tool_error("db_error",
                           "move rejected: WAL side files still present after "
                           "closing the db -- the database may be open in "
                           "another process; close it and retry: "
                           + ", ".join(os.path.basename(s) for s in survivors)), True
    # -- move the file unit (main + sidecar); the WAL files stay behind for
    #    SQLite to drop, never hand-moved
    sidecar_dest = _sidecar_path(dest)
    moved = []
    try:
        if sidecar_exists:
            shutil.move(sidecar, sidecar_dest)
            moved.append((sidecar, sidecar_dest))
        shutil.move(current, dest)
        moved.append((current, dest))
    except OSError as e:
        for src, dst in reversed(moved):
            try:
                shutil.move(dst, src)
            except OSError:
                pass
        return _tool_error("db_error",
                           f"move failed: {type(e).__name__}: {e}; any moved "
                           "files were moved back"), True
    # -- update the registry row; on failure, move the files back
    warn = armory.set_path(armory_dir, key, dest)
    if warn is not None:
        stranded = False
        for src, dst in reversed(moved):
            try:
                shutil.move(dst, src)
            except OSError:
                stranded = True
        if stranded:
            return {"key": key,
                    "registry_warning": (
                        f"move failed to update the registry row ({warn}); "
                        "moving the files back also failed -- the vambrace "
                        f"is STRANDED: files at {dest!r}, registry row still "
                        f"points at {current!r}")}, True
        return _tool_error("db_error",
                           f"move failed: registry row update failed ({warn}); "
                           f"the files were moved back to {current!r} -- no "
                           "change"), True
    return {"key": key, "path": dest}, False


def _cache_deflection(path, name, verb_args, code, message, op_index=None):
    """Park a failed content write in the deflected_writes cache.

    The failed write tx has already rolled back, so the row cannot live inside
    a dying tx: this is one small separate RW tx on the same file, writing the
    deflected_writes row(s) only. The deflection cache mints no timeline row
    and occupies no write id (SPEC 3.17 "Nothing mints"): memory, not truth --
    the cache's own space is the record. Observational only — the failed
    call's response is unchanged. NEVER raises into the caller: a cache
    failure prints a stderr warning and returns (exact _autoexport_check
    precedent). Single verb -> one row (group_id NULL); failed batch -> one
    row per op under one minted UUIDv7 group_id, the error on the failing op's
    row (op_index) or on EVERY row when op_index is None (tx-level failure).
    """
    conn = db.connect(path)
    try:
        now = db.now_ns()
        err = f"{code}: {message}"
        if name == "batch":
            ops = verb_args.get("ops")
            if not isinstance(ops, list) or not ops:
                ops = []
            group_id = uuid7.new_uuid7()
            rows = []
            for i, op in enumerate(ops):
                oname = op.get("op") if isinstance(op, dict) else None
                oargs = op.get("args") if isinstance(op, dict) else None
                if oargs is None:
                    oargs = {}
                row_err = err if (op_index is None or i == op_index) else None
                rows.append((group_id, oname, canon_args(oargs), row_err))
        else:
            rows = [(None, name, canon_args(verb_args), err)]
        conn.execute("BEGIN IMMEDIATE")
        try:
            for gid, op, args_json, row_err in rows:
                conn.execute(
                    "INSERT INTO deflected_writes (created, group_id, op, args, error, state) "
                    "VALUES (?, ?, ?, ?, ?, 'pending')",
                    (now, gid, op, args_json, row_err),
                )
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
    except Exception as e:
        print(f"qatena: deflection cache failed: {e!r}", file=sys.stderr)
    finally:
        conn.close()


def _call_routed(armory_dir, name, arguments):
    """Route a non-vambrace call to its vambrace; fail closed, no default (SPEC 1.9)."""
    path, err = _validate_routing_key(arguments.get("vambrace"), armory_dir)
    if err is not None:
        return err
    conn = db.connect(path)
    try:
        schema.bootstrap(conn)  # idempotent: keeps a hand-touched vambrace file self-healing
        _attach_history(conn, path)  # the history sidecar: create-if-missing + ATTACH (SPEC 3.17)
        try:
            # the verb layer never sees the routing key
            args = {k: v for k, v in arguments.items() if k != "vambrace"}
            result = execute(conn, name, args)
        except VerbError as e:
            if name in _WRITE_DISPATCH and name != "deflected_write":
                _cache_deflection(path, name, args, e.code, e.message, getattr(e, "op_index", None))
            return _tool_error(e.code, e.message), True
        except Exception as e:  # unexpected: fail closed, never leak internals
            if name in _WRITE_DISPATCH and name != "deflected_write":
                _cache_deflection(path, name, args, "db_error",
                                  f"internal error: {type(e).__name__}", None)
            return _tool_error("db_error", f"internal error: {type(e).__name__}"), True
        if name in _WRITE_DISPATCH:  # writes only; batch = one check for the whole tx
            _autoexport_check(conn, path)
        return result, False
    finally:
        conn.close()


# Per-register in-flight debounce: at most one exporter child in flight per
# register. Keys are reaped lazily (poll) so a finished child unblocks the
# register's next export.
_EXPORT_INFLIGHT = {}


def _autoexport_check(conn, vault_path):
    """Post-commit hook (SPEC 3.18).

    After a write verb's transaction commits: for each active register,
    compare the current stack signature against the stored last_sig; on
    change, export. QATENA_EXPORT_SYNC=1 (test seam) runs the exporter
    inline — same code path, no spawn. Never raises into the caller: a
    failure leaves the sig stale and the next changed write re-triggers.
    """
    try:
        regs = conn.execute(
            "SELECT u.uuid AS root_uuid, r.emit_path, r.emit_format, r.last_sig, r.reblade_fidelity "
            "FROM autoexport_registers r "
            "JOIN uuids u ON u.uuid_ordinal = r.root_uuid_ordinal"
        ).fetchall()
    except sqlite3.Error as e:
        print(f"qatena: autoexport check failed to list registers: {e!r}", file=sys.stderr)
        return
    for key in [k for k, p in _EXPORT_INFLIGHT.items() if p.poll() is not None]:
        del _EXPORT_INFLIGHT[key]
    for reg in regs:
        key = (reg["root_uuid"], reg["emit_path"])
        try:
            payload = autoexport.compute_stack(
                conn, reg["root_uuid"], reg["reblade_fidelity"])
            if payload is None:
                continue  # root died; its register row was cascade-deleted with it
            sig = autoexport.stack_signature(payload)
            if sig == reg["last_sig"]:
                continue
            if os.environ.get("QATENA_EXPORT_SYNC") == "1":
                autoexport.export(vault_path, key[0], key[1], reg["emit_format"])
            elif key not in _EXPORT_INFLIGHT:
                _EXPORT_INFLIGHT[key] = autoexport.spawn_exporter(
                    vault_path, key[0], key[1], reg["emit_format"])
        except Exception as e:  # self-healing on the next changed write
            print(f"qatena: autoexport failed for register {key}: {e!r}", file=sys.stderr)


def _handle(armory_dir, msg):
    method = msg.get("method")
    has_id = "id" in msg
    msg_id = msg.get("id") if has_id else None
    params = msg.get("params")
    if not isinstance(params, dict):
        params = {}

    if method is None:
        if has_id:
            _send_error(msg_id, -32600, "invalid request")
        return

    if method == "initialize":
        pv = params.get("protocolVersion")
        _send_result(msg_id, {
            "protocolVersion": pv if isinstance(pv, str) and pv else _DEFAULT_PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "qatena", "version": __version__},
        })
        return

    if not has_id:
        return  # notification (notifications/* or any id-less request)

    if method == "ping":
        _send_result(msg_id, {})
        return

    if method == "tools/list":
        _send_result(msg_id, {"tools": TOOLS})
        return

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments")
        if not isinstance(arguments, dict):
            arguments = {}
        if name == "vambrace":
            payload, is_error = _call_vambrace(armory_dir, arguments)
        else:
            payload, is_error = _call_routed(armory_dir, name, arguments)
        _send_result(msg_id, {
            "content": [{"type": "text", "text": json.dumps(payload, separators=(",", ":"), ensure_ascii=False)}],
            "isError": is_error,
        })
        return

    _send_error(msg_id, -32601, "method not found")


def serve(armory_dir: str) -> int:
    """Serial MCP stdio loop until stdin EOF. Returns 0.

    armory_dir: directory holding the vambrace files (<key>.db) and the armory
    registry (armory.db). The server keeps no routing state beyond the registry and the files themselves, so it survives restart.
    """
    for stream in (sys.stdin, sys.stdout):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError, OSError):
            pass
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            print(f"qatena: ignoring malformed json line", file=sys.stderr)
            _send_error(None, -32700, "parse error")
            continue
        if not isinstance(msg, dict):
            print("qatena: ignoring non-object json line", file=sys.stderr)
            _send_error(None, -32700, "parse error")
            continue
        try:
            _handle(armory_dir, msg)
        except Exception as e:
            print(f"qatena: handler error for {msg.get('method')!r}: {e!r}", file=sys.stderr)
            if "id" in msg:
                _send_error(msg.get("id"), -32603, f"internal error: {type(e).__name__}")
    return 0
