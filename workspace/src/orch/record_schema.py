"""contracts/activity.schema.json as orch ships it: installed packages do not have the repository's contracts
folder (tests/test_record_io.py keeps both the same). Used by record.py only."""

SCHEMA = {
    "$schema": ("https://json-schema.org/draft/2020-12/schema"),
    "$id": ("https://orch.severin.io/contracts/activity.schema.json"),
    "title": ("orch activity event v1 (orch.activity/1, one line of .orch/record/runs/<run>.jsonl)"),
    "description": (
        "One thing an agent run did, the same "
        "for every agent tool. See activity.md. "
        "Written only by the core record writer, "
        "which hides exact key values first "
        "(fail closed). Readers skip unknown "
        "kinds and keep unknown fields. text and "
        "every string are plain text (shown with "
        "textContent)."
    ),
    "$ref": "#/$defs/event",
    "$defs": {
        "event": {
            "type": "object",
            "required": [
                "v",
                "id",
                "seq",
                "run",
                "session",
                "agent",
                "parent",
                "at",
                "ticket",
                "harness",
                "via",
                "kind",
                "text",
                "used",
                "outcome",
                "detail",
                "coverage",
            ],
            "properties": {
                "v": {"const": 1},
                "id": {
                    "$ref": "#/$defs/event_id",
                    "description": (
                        "The agent tool's own tool-call id when "
                        "the source has one, else '<run>:<seq>' "
                        "(activity.md, Ids)."
                    ),
                },
                "seq": {
                    "type": "integer",
                    "minimum": 1,
                    "description": (
                        "Position in this run file, +1 per written line, set by the single writer."
                    ),
                },
                "run": {"$ref": "#/$defs/run"},
                "session": {
                    "oneOf": [
                        {"type": "null"},
                        {"type": "string", "minLength": 1, "maxLength": 128, "pattern": "^[A-Za-z0-9_.:-]+$"},
                    ],
                    "description": "The agent tool's session id, or null.",
                },
                "agent": {"$ref": "#/$defs/agent"},
                "parent": {
                    "oneOf": [{"type": "null"}, {"$ref": "#/$defs/agent"}],
                    "description": ("Who started this agent: null for main, else main or another helper."),
                },
                "at": {"$ref": "#/$defs/time"},
                "ticket": {"type": "string", "pattern": "^t_[a-z0-9]{6,16}$"},
                "harness": {
                    "type": "string",
                    "pattern": "^[a-z][a-z0-9-]{0,31}$",
                    "description": (
                        "Adapter name of the run "
                        "(agent-adapter.schema.json key or "
                        "[agents.<name>] entry); 'generic' for a "
                        "user entry; 'none' for a job run "
                        "without an agent."
                    ),
                },
                "via": {
                    "enum": ["hook", "log", "broker", "job", "core"],
                    "description": (
                        "Who wrote it: hook = the tool's own "
                        "hook (instant), log = a collector "
                        "reading the tool's log or stream, "
                        "broker = orch secret, job = orch job / "
                        "$ORCH_EVENTS, core = orch itself "
                        "(ticket changes, run state, take-over)."
                    ),
                },
                "kind": {"$ref": "#/$defs/kind"},
                "text": {
                    "type": "string",
                    "maxLength": 500,
                    "pattern": "^[^\\u0000-\\u001f\\u007f]*$",
                    "description": ("Short display line, one line, key values hidden."),
                },
                "used": {
                    "oneOf": [
                        {"type": "null"},
                        {
                            "type": "object",
                            "required": ["kind", "name", "action", "source", "version"],
                            "additionalProperties": False,
                            "properties": {
                                "kind": {
                                    "enum": ["skill", "tool", "mcp", "key", "helper"],
                                    "description": (
                                        "Shown as Skill, Tool, Connection, Key, "
                                        "Helper (wording: 'MCP' only under "
                                        "Details)."
                                    ),
                                },
                                "name": {"$ref": "#/$defs/name"},
                                "action": {
                                    "oneOf": [{"type": "null"}, {"$ref": "#/$defs/name"}],
                                    "description": (
                                        "Tool of a connection (read_file), key "
                                        "delivery (env, file, exec, get), or "
                                        "null."
                                    ),
                                },
                                "source": {
                                    "enum": ["harness", "admin", "workspace", "builtin", "marketplace"],
                                    "description": (
                                        "harness = the agent tool's own "
                                        "settings, admin = shared by the admin, "
                                        "workspace = this workspace, builtin = "
                                        "part of orch or of the agent tool, "
                                        "marketplace = an installed add-on."
                                    ),
                                },
                                "version": {
                                    "oneOf": [{"type": "null"}, {"$ref": "#/$defs/version"}],
                                    "description": (
                                        "Content hash of the skill or connection "
                                        "config at the time of use "
                                        "(inventory.md)."
                                    ),
                                },
                            },
                        },
                    ]
                },
                "outcome": {
                    "oneOf": [
                        {"type": "null"},
                        {
                            "type": "object",
                            "required": ["ok", "error", "ms"],
                            "additionalProperties": False,
                            "properties": {
                                "ok": {
                                    "type": ["boolean", "null"],
                                    "description": ("null = finished, result unknown to the source."),
                                },
                                "error": {
                                    "oneOf": [
                                        {"type": "null"},
                                        {
                                            "type": "string",
                                            "minLength": 1,
                                            "maxLength": 300,
                                            "pattern": "^[^\\u0000-\\u001f\\u007f]*$",
                                        },
                                    ]
                                },
                                "ms": {"oneOf": [{"type": "null"}, {"type": "integer", "minimum": 0}]},
                            },
                        },
                    ],
                    "description": (
                        "null = started, not finished yet. A "
                        "later line with the same id and kind "
                        "carries the outcome (activity.md, "
                        "Dedupe)."
                    ),
                },
                "detail": {
                    "oneOf": [
                        {"type": "null"},
                        {"type": "string", "pattern": ("^detail/r_[a-z0-9_]{6,32}/[0-9a-f]{32}\\.json$")},
                    ],
                    "description": (
                        "Full payload file, relative to .orch/record/; null = details not available."
                    ),
                },
                "coverage": {
                    "enum": ["full", "partial"],
                    "description": (
                        "full = the source saw everything of "
                        "this step; partial = something is "
                        "missing (no chat text, cut output, no "
                        "helper)."
                    ),
                },
                "data": {
                    "type": "object",
                    "description": ("Per-kind fields (activity.md, Kinds). Unknown fields are kept."),
                },
                "conflict": {
                    "type": "boolean",
                    "description": (
                        "The hook and log lines of one call "
                        "disagree; both are kept, this (log) "
                        "line is the one to believe."
                    ),
                },
                "detail_lost": {
                    "type": "boolean",
                    "description": (
                        "true = a full payload existed but could "
                        "not be stored (name collision with "
                        "another event's file, write problem, "
                        "too large); the line is kept with "
                        "detail null (activity.md, Detail files)."
                    ),
                },
                "files": {"$ref": "#/$defs/files"},
                "detail_hash": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{32}$",
                    "description": (
                        "First 16 bytes of sha256 of the detail "
                        "file's exact bytes, lowercase hex; "
                        "present iff detail is non-null "
                        "(activity.md, Authenticated record). "
                        "Inside the MAC."
                    ),
                },
                "auth": {
                    "$ref": "#/$defs/auth",
                    "description": (
                        "The record MAC suffix of a sealed line "
                        "(activity.md, Authenticated record). "
                        "The event body that is MACed never "
                        "contains it; use $defs/sealed_event to "
                        "require it."
                    ),
                },
            },
            "allOf": [
                {
                    "if": {"properties": {"detail": {"type": "null"}}, "required": ["detail"]},
                    "then": {"not": {"required": ["detail_hash"]}},
                },
                {
                    "if": {"properties": {"agent": {"const": "main"}}},
                    "then": {"properties": {"parent": {"type": "null"}}},
                    "else": {"properties": {"parent": {"$ref": "#/$defs/agent"}}},
                },
                {
                    "if": {"properties": {"kind": {"const": "step"}}},
                    "then": {
                        "properties": {
                            "via": {"enum": ["hook", "log"]},
                            "used": {
                                "type": "object",
                                "properties": {"kind": {"enum": ["skill", "tool", "mcp"]}},
                            },
                        }
                    },
                    "else": {"not": {"required": ["files"]}},
                },
                {
                    "if": {"properties": {"kind": {"enum": ["task.start", "task.done"]}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "via": {"const": "core"},
                            "data": {
                                "anyOf": [
                                    {
                                        "required": ["check"],
                                        "properties": {
                                            "check": {"type": "string", "pattern": "^c[0-9]{1,4}$"}
                                        },
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            },
                        },
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "ask"}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "via": {"const": "core"},
                            "data": {
                                "anyOf": [
                                    {
                                        "required": ["q"],
                                        "properties": {"q": {"type": "string", "pattern": "^q[0-9]{1,4}$"}},
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            },
                        },
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "denial"}}},
                    "then": {
                        "properties": {"outcome": {"type": "object", "properties": {"ok": {"const": False}}}}
                    },
                },
                {
                    "if": {"properties": {"kind": {"enum": ["helper.start", "helper.end"]}}},
                    "then": {
                        "properties": {
                            "agent": {"pattern": "^h_[0-9]{1,4}$"},
                            "used": {"type": "object", "properties": {"kind": {"const": "helper"}}},
                        }
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "run.state"}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "data": {
                                "anyOf": [
                                    {
                                        "required": ["state"],
                                        "properties": {
                                            "state": {
                                                "enum": [
                                                    "starting",
                                                    "working",
                                                    "waiting_you",
                                                    "idle",
                                                    "done",
                                                    "failed",
                                                    "stopped",
                                                ]
                                            }
                                        },
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            }
                        },
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "usage"}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "data": {
                                "anyOf": [
                                    {
                                        "anyOf": [{"required": ["used"]}, {"required": ["tokens_in"]}],
                                        "properties": {
                                            "used": {"type": "number", "minimum": 0, "maximum": 1},
                                            "window": {"type": "string", "maxLength": 32},
                                            "status": {"enum": ["ok", "warning", "limited"]},
                                            "tokens_in": {"type": "integer", "minimum": 0},
                                            "tokens_out": {"type": "integer", "minimum": 0},
                                        },
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            }
                        },
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "key.use"}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "via": {"const": "broker"},
                            "detail": {"type": "null"},
                            "used": {
                                "type": "object",
                                "required": ["kind"],
                                "properties": {
                                    "kind": {"const": "key"},
                                    "action": {"enum": ["env", "file", "exec", "get"]},
                                    "source": {"enum": ["workspace", "admin"]},
                                },
                            },
                            "outcome": {"type": "object"},
                            "data": {
                                "anyOf": [
                                    {
                                        "required": ["profile", "command"],
                                        "additionalProperties": False,
                                        "properties": {
                                            "profile": {"$ref": "#/$defs/name"},
                                            "command": {
                                                "oneOf": [
                                                    {"type": "null"},
                                                    {"type": "string", "pattern": "^[A-Za-z0-9_.+-]{1,64}$"},
                                                ],
                                                "description": (
                                                    "Base name of the program the key was "
                                                    "handed to; never its arguments."
                                                ),
                                            },
                                            "skill": {"oneOf": [{"type": "null"}, {"$ref": "#/$defs/name"}]},
                                            "refused": {
                                                "enum": [
                                                    "not_in_profile",
                                                    "get_off",
                                                    "get_to_terminal",
                                                    "missing",
                                                    "too_short",
                                                    "switched_off",
                                                    "agent_command",
                                                    "other_ticket",
                                                    "get_agent",
                                                ]
                                            },
                                        },
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            },
                        },
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "secret.change"}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "via": {"const": "broker"},
                            "detail": {"type": "null"},
                            "used": {"type": "null"},
                            "data": {
                                "anyOf": [
                                    {
                                        "required": ["action", "profile", "by"],
                                        "additionalProperties": False,
                                        "properties": {
                                            "action": {
                                                "enum": [
                                                    "profile.set",
                                                    "profile.remove",
                                                    "profile.get_enable",
                                                    "profile.get_disable",
                                                    "profile.agents_enable",
                                                    "profile.agents_disable",
                                                    "profile.ticket_add",
                                                    "profile.ticket_remove",
                                                ]
                                            },
                                            "profile": {"$ref": "#/$defs/name"},
                                            "by": {
                                                "type": "string",
                                                "pattern": "^(human:.+|reset)$",
                                                "maxLength": 64,
                                                "description": (
                                                    "human:<name> from the proof, or reset (no proof)."
                                                ),
                                            },
                                        },
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            },
                        },
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "job"}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "via": {"const": "job"},
                            "data": {
                                "anyOf": [
                                    {
                                        "required": ["job", "type", "state"],
                                        "properties": {
                                            "job": {"type": "string", "pattern": "^j_[a-z0-9]{6,32}$"},
                                            "type": {
                                                "enum": [
                                                    "start",
                                                    "step",
                                                    "progress",
                                                    "artifact",
                                                    "metric",
                                                    "table",
                                                    "link",
                                                    "log",
                                                    "end",
                                                    "lost",
                                                ]
                                            },
                                            "state": {
                                                "enum": ["running", "ok", "failed", "cancelled", "lost"]
                                            },
                                        },
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            },
                        },
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "session.input"}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "via": {"const": "core"},
                            "used": {"type": "null"},
                            "detail": {"type": "null"},
                            "data": {
                                "anyOf": [
                                    {
                                        "required": ["by", "from", "since", "ended", "reason", "keys"],
                                        "additionalProperties": False,
                                        "properties": {
                                            "by": {
                                                "type": "string",
                                                "pattern": "^human:[^\\u0000-\\u001f]{1,58}$",
                                                "description": "Only a person can take over.",
                                            },
                                            "from": {"const": "local-page"},
                                            "since": {"$ref": "#/$defs/time"},
                                            "ended": {"$ref": "#/$defs/time"},
                                            "reason": {
                                                "enum": [
                                                    "released",
                                                    "idle",
                                                    "run-ended",
                                                    "switched-off",
                                                    "locked-by-admin",
                                                ]
                                            },
                                            "keys": {
                                                "type": "integer",
                                                "minimum": 0,
                                                "description": (
                                                    "How many key presses were sent. The "
                                                    "typed text is never stored."
                                                ),
                                            },
                                        },
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            },
                        },
                    },
                },
            ],
        },
        "auth": {
            "type": "object",
            "additionalProperties": False,
            "required": ["k", "p", "m"],
            "properties": {
                "k": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}$",
                    "description": "Key id of the record subkey.",
                },
                "p": {
                    "type": "string",
                    "pattern": "^[A-Za-z0-9_-]{43}$",
                    "description": ("MAC of the previous line of the chain (the genesis MAC for the first)."),
                },
                "m": {
                    "type": "string",
                    "pattern": "^[A-Za-z0-9_-]{43}$",
                    "description": ("HMAC-SHA256 over the line's exact body bytes, run, seq and p."),
                },
            },
        },
        "event_body": {
            "allOf": [
                {"$ref": "#/$defs/event"},
                {"not": {"required": ["auth"]}},
                {
                    "if": {"properties": {"detail": {"type": "string"}}, "required": ["detail"]},
                    "then": {"required": ["detail_hash"]},
                },
            ],
            "description": (
                "What the writer validates and MACs: the "
                "event as it is written, without auth. "
                "detail_hash is required iff detail is "
                "non-null."
            ),
        },
        "sealed_event": {
            "allOf": [
                {"$ref": "#/$defs/event"},
                {"required": ["auth"]},
                {
                    "if": {"properties": {"detail": {"type": "string"}}, "required": ["detail"]},
                    "then": {"required": ["detail_hash"]},
                },
            ],
            "description": (
                "One line of runs/<run>.jsonl as stored "
                "once sealed. A reader checks the MAC "
                "before it trusts any field."
            ),
        },
        "time": {"type": "string", "format": "date-time", "pattern": "Z$"},
        "kind": {
            "enum": [
                "step",
                "task.start",
                "task.done",
                "ask",
                "denial",
                "helper.start",
                "helper.end",
                "run.state",
                "usage",
                "key.use",
                "secret.change",
                "job",
                "session.input",
            ]
        },
        "run": {"type": "string", "pattern": "^r_[a-z0-9_]{6,32}$"},
        "agent": {"type": "string", "pattern": "^(main|h_[0-9]{1,4})$"},
        "event_id": {"type": "string", "minLength": 1, "maxLength": 160, "pattern": "^[A-Za-z0-9_.:-]+$"},
        "name": {
            "type": "string",
            "minLength": 1,
            "maxLength": 128,
            "pattern": "^[^\\u0000-\\u001f\\u007f<>]+$",
        },
        "version": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
        "files": {
            "type": "array",
            "maxItems": 8,
            "items": {"$ref": "#/$defs/file_path"},
            "description": (
                "Only on kind step: the workspace files "
                "or folders the step named, display "
                "only, never used for access decisions "
                "(activity.md, Files)."
            ),
        },
        "file_path": {
            "type": "string",
            "minLength": 1,
            "maxLength": 260,
            "pattern": (
                "^(?![A-Za-z]:)(?![A-Za-z][A-Za-z0-9+.-]*"
                ":)(?![~$])(?!/)(?!(?:.*/)?\\.\\.(?:/|$))[^"
                "\\u0000-\\u001f\\u007f-\\u009f\\u00ad\\u0600-\\"
                "u0605\\u061c\\u06dd\\u070f\\u0890-\\u0891\\u08"
                "e2\\u180e\\u200b-\\u200f\\u2028-\\u202e\\u2060"
                "-\\u2064\\u2066-\\u206f\\ufeff\\ufff9-\\ufffb\\"
                "\\]+$"
            ),
            "description": (
                "Workspace-relative POSIX path: no "
                "leading /, no .. segment, no backslash, "
                "no start with ~ $ or a scheme or drive "
                "letter (file: C:), no Unicode control "
                "or format character (Cc Cf Zl Zp: bidi "
                "overrides, zero-width), NFC. The writer "
                "enforces the full rule "
                "(record_files.file_ok); this pattern "
                "lists the BMP characters."
            ),
        },
        "detail_file": {
            "type": "object",
            "required": ["v", "id", "run", "kind", "ticket", "input", "output", "truncated", "hidden"],
            "additionalProperties": False,
            "description": (
                "One file "
                ".orch/record/detail/<run>/<file "
                "name>.json: the full payload of one "
                "event, key values hidden. The file name "
                "is lowercase hex only (activity.md, "
                "Detail files); id, kind and ticket are "
                "stored here so a reader can verify the "
                "file belongs to the event."
            ),
            "properties": {
                "v": {"const": 1},
                "id": {"$ref": "#/$defs/event_id"},
                "run": {"$ref": "#/$defs/run"},
                "kind": {"$ref": "#/$defs/kind"},
                "ticket": {
                    "type": "string",
                    "pattern": "^t_[a-z0-9]{6,16}$",
                    "description": ("The ticket of the event; part of the file name (activity.md, I4)."),
                },
                "input": {"description": ("What went in (tool input, prompt, command), any JSON.")},
                "output": {"description": ("What came out (tool result, chat text), any JSON.")},
                "truncated": {"type": "boolean", "description": "true = cut at the 1 MB per-file cap."},
                "hidden": {
                    "type": "integer",
                    "minimum": 0,
                    "description": ("How many key values were hidden in this file."),
                },
                "checked": {
                    "type": "boolean",
                    "description": (
                        "Computed by the reader, never stored: false when the detail was made before orch "
                        "checked it (not checked, before protection)."
                    ),
                },
            },
        },
        "record_alert": {
            "type": "object",
            "additionalProperties": False,
            "required": ["v", "schema", "at", "target", "run", "reason", "seen_by", "message"],
            "properties": {
                "v": {"const": 1},
                "schema": {"const": "orch.record-alert/1"},
                "at": {"$ref": "#/$defs/time"},
                "target": {"enum": ["run", "detail", "meta", "lock", "folder", "alerts"]},
                "run": {"oneOf": [{"type": "null"}, {"$ref": "#/$defs/run"}]},
                "reason": {
                    "enum": [
                        "link",
                        "reparse",
                        "hardlink",
                        "foreign_owner",
                        "not_regular",
                        "not_dir",
                        "swapped",
                        "content",
                        "removed",
                        "unverified",
                        "old_key",
                    ]
                },
                "seen_by": {"enum": ["writer", "reader", "retention", "cli"]},
                "message": {
                    "const": (
                        "Some records of this run were changed "
                        "outside orch. To be safe, orch does not "
                        "show them. Nothing was deleted."
                    )
                },
            },
        },
        "record_change": {
            "type": "object",
            "additionalProperties": False,
            "description": (
                "One audit line in "
                "alerts/<YYYY-MM-DD>.jsonl for a "
                "person's proven change to the record "
                "(activity.md, Delete detail). No path, "
                "no record content."
            ),
            "required": ["v", "schema", "at", "change", "by", "ticket", "deleted"],
            "properties": {
                "v": {"const": 1},
                "schema": {"const": "orch.record-change/1"},
                "at": {"$ref": "#/$defs/time"},
                "change": {"enum": ["record.delete_detail"]},
                "by": {"type": "string", "pattern": "^human:[^\\u0000-\\u001f]{1,58}$"},
                "ticket": {"type": "string", "pattern": "^t_[a-z0-9]{6,16}$"},
                "deleted": {"type": "integer", "minimum": 0},
            },
        },
        "read_status": {
            "type": "object",
            "additionalProperties": False,
            "required": ["run", "status", "reason", "message"],
            "properties": {
                "pending": {"type": "integer", "minimum": 0},
                "changed": {"type": "integer", "minimum": 0},
                "removed": {"type": "integer", "minimum": 0},
                "run": {"oneOf": [{"type": "null"}, {"$ref": "#/$defs/run"}]},
                "status": {"enum": ["ok", "unavailable", "tampered"]},
                "reason": {
                    "enum": [
                        "missing",
                        "io",
                        "skipped",
                        "pending",
                        "link",
                        "reparse",
                        "hardlink",
                        "foreign_owner",
                        "not_regular",
                        "not_dir",
                        "swapped",
                        "content",
                        "removed",
                        "unverified",
                        "old_key",
                        "unchecked",
                    ]
                },
                "message": {"type": "string", "maxLength": 500},
            },
        },
        "record_meta": {
            "type": "object",
            "additionalProperties": False,
            "required": ["schema", "since", "keep_days", "max_mb"],
            "properties": {
                "schema": {"const": "orch.record/1"},
                "since": {"$ref": "#/$defs/time"},
                "keep_days": {"type": "integer", "minimum": 0},
                "max_mb": {"type": "integer", "minimum": 0},
            },
        },
    },
}
