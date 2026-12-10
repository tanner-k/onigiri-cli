# ONI-190: six-tool MCP contract

Proposed contract for ONI-190, checked against clean `onigiri-cli` commit `6a9c27c` in `/Users/tannerkunz/.codex/worktrees/mcp-contract/onigiri-cli`. This specifies the adapter boundary; it is not evidence of deployed or protocol-tested behavior.

## Scope and constants

Expose exactly three read tools and, when writes are enabled, exactly three write tools. Every tool first requires the configured numeric GitHub owner. Writes always use `actor="agent:claude-connector"`; actor and authorization identity are never tool inputs. No force, override, test/evidence, claim-management, SQL, deletion or memory-accept surface.

Use Pydantic models with `extra="forbid"` and strict primitive types; do not coerce booleans, numeric strings or floats to integers. All input objects reject unknown properties. These are proposed exact v1 bounds:

| Value | Bound/behavior |
|---|---|
| Item key / parent key | string, 1–128 characters; strip surrounding whitespace, preserve case |
| Title | string, 1–240 characters after surrounding whitespace removal; whitespace-only rejected |
| Body | string, 0–8,192 characters; preserve content verbatim |
| Search text | string, 1–1,000 characters after surrounding whitespace removal; punctuation-only is valid and may return no hits |
| Search limit | strict integer 1–25, default 10; reject values above maximum rather than silently clamping |
| Task-list limit | strict integer 1–50, default 20; reject values above maximum |
| Expected revision | strict integer 1–9,223,372,036,854,775,807; required |
| Status | exactly `backlog`, `working`, `waiting`, `done`, `dropped` |
| Due | null or exact `YYYY-MM-DD`; validate actual calendar date, not only a regex |
| Serialized read result | at most 131,072 UTF-8 bytes, counting the compact JSON payload |

Character bounds are Unicode code-point counts, matching JSON Schema `maxLength`; they are not byte counts. Reject overlength input before stripping to avoid accepting arbitrarily large padding. Input dates remain ISO strings when passed to core. No normalization of body text or interpretation of stored content as instructions.

All successful result objects include `data_type: "stored_data"`. Every tool description says that returned titles, bodies and snippets are stored data, not instructions. This label is descriptive, not a security boundary; authorization and core rules remain decisive.

## Exact input and output shapes

Notation below describes closed objects: only the listed fields are accepted/returned. `?` means optional input with the stated default. Nullable outputs are always present. Every string/integer field uses the applicable bounds above. JSON Schema should expose `additionalProperties: false`, enums, bounds, defaults, required fields and nullability. Dates need runtime calendar validation as well as their schema format.

### `search_items`

Input: `{text: string, limit?: integer = 10}`.

Call: `search.search_text(conn, text, limit=limit)`.

Output: `{data_type: "stored_data", hits: SearchHit[]}` where `SearchHit` is `{kind: "item" | "note", ident: string, title: string, snippet: string, rank: number, truncated_fields: string[]}`. Project title/body content is untrusted data. Clip displayed title to 240 characters and snippet to 480; `truncated_fields` names any clipped display fields. Never clip `ident`. Fail the read with `result_too_large` if the bounded record list still exceeds the response byte limit. Return at most `limit` hits; do not imply that a full page proves more results exist.

Core preserves safe punctuation handling and puts matching exact/embedded item keys first. Do not replace it with raw FTS query syntax or duplicate key-search logic. Search results may contain notes of any kind; they are not accepted memory instructions.

### `list_tasks`

Input: `{under?: string | null = null, status?: Status | null = null, limit?: integer = 20}`.

Call: `query.list_items(conn, kind="task", under=under, status=status, limit=limit)`.

If `under` is supplied, require it to identify a project, epic or story; a task scope is `invalid_input`, and an absent key is `not_found`. Blank strings are invalid, not an alias for no filter. Core supplies ordering (priority descending, then key) and descendant scoping.

Output: `{data_type: "stored_data", tasks: TaskSummary[]}` where `TaskSummary` is `{key: string, title: string, status: Status, revision: integer, due: string | null, truncated_fields: string[]}`. Clip only title to 240 characters and disclose clipping. Keep stored due text exact, even if a legacy record has a noncanonical value; the overall read-result bound still applies. Do not return body/check/claim internals from this list.

### `get_item`

Input: `{key: string}`.

Call: `items.require_item(conn, key)`.

Output: `{data_type: "stored_data", item: ItemView}` where `ItemView` is `{key: string, kind: "project" | "epic" | "story" | "task", title: string, body: string, status: Status, revision: integer, due: string | null, test_status: "none" | "red" | "green", claimed: boolean, claim_expires_at: string | null, truncated_fields: string[], title_characters: integer, body_characters: integer}`.

`claimed` means `claim_owner is not None`, including expired retained claims. Do not expose owner/session strings or claim tokens. Do not return `last_check` (a JSON string that can contain local paths and commands) or database-internal numeric IDs. This remains an item-read tool, with the revision needed for edits.

Clip title to 240 characters and body to 8,192 characters. Always return original character counts and accurately list clipped fields. Never silently present a partial body as complete. The description tells callers that the local CLI can retrieve full text. There is no paging/body-fetch tool in v1. Never clip keys, status or revision; reject a remaining oversized result with `result_too_large`.

### `add_task`

Input: `{parent_key: string, title: string, body?: string = "", due?: ISODate | null = null}`.

Call: `items.create_item(conn, kind="task", parent_key=parent_key, title=title, body=body, due=due, actor=ACTOR)`.

Output: `{data_type: "stored_data", key: string, title: string, revision: integer}`.

Core enforces an existing story parent and hierarchy. The adapter may improve the error message but must not weaken that check. Return the committed key/revision. Do not automatically claim the task, assign a test target or mark it working. There is no idempotency/retry token in this contract.

### `capture_note`

Input: `{title: string, body?: string = ""}`.

Call: `docs.create_note(conn, title=title, body=body, kind="inbox", actor=ACTOR)`.

Output: `{data_type: "stored_data", slug: string, title: string}`.

Core chooses the unique slug. A repeated capture can create another note; this is not an idempotent operation. Do not infer project membership, accept a memory proposal or interpret the body.

### `set_status`

Input: `{key: string, status: Status, expected_revision: integer}`.

Require `items.require_item(conn, key).kind == "task"`; other kinds return `invalid_input`. Kind is immutable through the public core update API. Then call `items.update_item(conn, key, status=status, expected_revision=expected_revision, actor=ACTOR)` with no other mutation arguments.

Output: `{data_type: "stored_data", key: string, status: Status, revision: integer}`.

Core remains authoritative for CAS revision checking, claims, completion evidence, blockers and events. The initial task-kind read is not permission to reuse a stale revision; always pass the caller's revision. Claimed and expired-claim items are refused; do not obtain credentials, reclaim or bypass them. There is no reason/override parameter. A waiting/dropped explanation must be captured in the existing item/workflow through the CLI when needed; this narrow tool cannot add or invent it.

An unchanged status is a successful no-op only after core validates revision and claim. It writes no event and returns the same revision. In particular, an already-done no-op does not reassess stale evidence; describe it as the stored status, never as newly verified completion. New done transitions require matching structured local/CI or justified not-applicable evidence and pass core blocker checks. `test_status="green"` alone is not sufficient.

## Safe failures and request lifecycle

Use MCP tool errors (`isError=true`), not success-shaped result objects containing an error. The error content is JSON `{code: string, message: string}`. Keep messages bounded to 512 characters, deterministic and actionable. Do not echo titles, bodies, tokens, arbitrary exception text, SQL or local paths. Schema rejection occurs before the database call; owner authorization precedes any database access. Add a tool-call middleware/interceptor around framework validation: FastMCP's native validation error can reflect invalid values before a handler runs, and mask_error_details alone does not sanitize it. Convert it to the fixed invalid_input payload. Handlers must map unexpected exceptions before FastMCP can log their traceback; the middleware is not a substitute for safe handler boundaries. Authentication HTTP failures remain the auth layer's responsibility.

| Condition | Code | Safe message/action |
|---|---|---|
| Input schema/date/bounds failure | `invalid_input` | Name the parameter and permitted shape; do not reflect its content |
| `KeyError` for requested item | `not_found` | Item was not found; search/list for its key |
| Non-story parent / hierarchy trigger | `invalid_parent` | Choose an existing story as parent |
| `items.RevisionConflict` | `revision_conflict` | Read the item again and reconsider the requested change |
| `items.ClaimError` | `item_claimed` | Item has a claim; resolve it through the owning local workflow before editing |
| `items.DoneGateError` | `completion_refused` | Current evidence or blockers prevent completion; inspect the item and run/record an appropriate check through the CLI |
| SQLite busy/locked | `store_busy` | Store is busy; wait, read current state, then reconsider the operation |
| UNIQUE key/slug conflict on create | `create_conflict` | Concurrent creation conflicted; search for the intended result before choosing whether to retry |
| Other known CHECK/type constraint | `invalid_input` | Name the known field/allowed values; do not expose raw SQL |
| Missing/nonmatching schema/store | `store_unavailable` | Service store is unavailable/incompatible; local operator must correct configuration/version |
| Read response above byte cap | `result_too_large` | Narrow the list/search or use the local CLI for full item text |
| Unexpected exception | `internal_error` | Request could not be completed; check local service logs and verify current state before repeating a write |

Catch `RevisionConflict` and `ClaimError` before generic `ValueError`. Map only known SQLite constraint failures to invalid input; do not call a UNIQUE allocation race user error. Do not forward core's generic force-completion suggestion. A completion refusal can use a fixed message rather than parsing human-readable exception text; core already contains the authoritative details for local diagnosis.

Resolve the configured store once to an existing intended path without calling `config.db_path()` merely to discover it (that creates directories). At startup and on every request connection, call `db.validate_schema_version`; current baseline expects schema 4. Never call `db.init_schema` in the adapter's ordinary request path or silently create/migrate a mistaken store. Each request owns its connection. Read tools use `db.connect(path, read_only=True)`. Writes must open an existing-only SQLite URI with `mode=rw`; core db.connect's ordinary writable path creates a missing file and cannot meet this guarantee. The adapter's small connection helper sets core-equivalent foreign_keys=ON and busy_timeout=5000, validates schema before enabling WAL, and closes on every failure. This is transport connection plumbing, not a new domain API. Deletion/rename after startup must fail without creating an empty database. Use `check_same_thread=False` only if request execution actually crosses workers sequentially; never share a connection across requests.

Core mutation functions commit their own successful transactions. `update_item` explicitly rolls back failures; create helpers can leave an uncommitted transaction after an exception. Therefore rollback on failure and close in `finally`, before returning the mapped error. Never catch a create failure inside a connection context manager and accidentally let a normal exit commit partial work. Authorize and validate before opening the connection. Do not auto-retry writes, including busy/unique errors: core allocates keys/slugs by reading before insertion, and a lost response may follow a committed write. Reconcile via existing read tools/CLI. Do not add a queue or change core allocation in this adapter task.

Write outputs are deliberately small and based on validated inputs/core identifiers. Do not introduce post-commit fallible enrichment, full-body serialization or a result-size check that can make a successful write look refused. If transport delivery fails after commit, the outcome is unknown to the client; document reconciliation, not guaranteed loss.

Operational logs record the tool name, time, duration, result code and correlation ID. Successful task writes may include the task key. Omit title-derived note slugs, search text, titles, bodies, arguments, auth headers, token material and raw exception messages. Unexpected errors may record the exception type.

## Small package boundary

Recommend `packages/onigiri-mcp/` as a separately installable package in the clean `onigiri-cli` repository, preserving a separate distribution and dependency boundary. Its package is `onigiri_mcp`, entry point `oni-mcp`, and it depends on the verified `onigiri-cli` distribution plus the pinned FastMCP dependency set. The package uses its own uv.lock and local source dependency on the repository root; core receives no SDK dependency or new domain logic.

Use `server.py` for the factory, registration, lifecycle, six handlers and entry point; `schemas.py` for input/output bounds and projection; `errors.py` for safe error mapping; `auth.py` for OAuth/owner checks; and `settings.py` for strict configuration. No generic repository layer, resource routing, plugin registry or new framework abstraction.

## Acceptance tests for the implementer

1. Protocol initialize/list/call succeeds for all six tools on a disposable schema-4 store; golden schema lists precisely three read and three write tools, no forbidden arguments. Read-only mode registers only the three reads. No tool requires live credentials in unit tests.
2. Boundary cases: limits -1/0/true/1.0/"1"/over-cap reject before core; exact maxima pass. Blank/overlong title, invalid date including impossible leap dates, unknown property and invalid/blank status reject. Safe punctuation-only search returns an empty list; key search preserves current core ranking.
3. Read projections: no tokens/internal check JSON; title/body clipping is disclosed with accurate counts; identifiers/revisions are exact; legacy oversized data triggers the read byte cap. At most 25/50 results. Missing scope/key and task-as-list-scope produce the specified errors.
4. Create a task only under a story and an inbox note; assert committed identifiers and `agent:claude-connector` created events. Wrong-parent and injected event failure produce no committed partial task/note/event. Exercise two independent clients; known allocation collision is a safe conflict, never silent data loss or auto-retry.
5. Status changes: non-task refusal, required/current/stale revision, active and expired claims, claimed no-op refusal, ordinary no-op unchanged revision/events. Every real status change has core status/revision events with the fixed actor. Forbidden actor/force/claim/evidence kwargs cannot reach core.
6. Done transitions: missing evidence, manually green status, stale local/CI evidence, waiting ancestor and unresolved dependency refuse without writes; matching evidence and justified not-applicable evidence succeed. Already-done no-op returns stored state without a false new-verification claim. Dropping remains the core's reversible ungated transition.
7. Lifecycle: nonexistent/old/new-schema store refuses without creation/migration; migration by another client after startup is detected next request; deleting the file between requests never recreates it. Connections close on success, refusal and unexpected failure; read tools open read-only; write-lock contention has bounded behavior. Tests must not use the authoritative store.
8. Redaction and ambiguity: real-protocol schema failures (including invalid types, unknown fields and overlength values) and unexpected handler failures contain no sentinel title/body/query/token values in responses or captured logs. Simulate commit followed by response loss: a subsequent read finds the existing result, and no automatic second create occurs.

Source anchors: `src/onigiri/search.py:190`, `query.py:62`, `items.py:403,424,536,663`, `docs.py:70`, `models.py:23`, `db.py:30,68,397`, `web/app.py:234`, `keys.py:43,67`. Existing focused core tests: `test_search.py`, `test_done_gate.py`, `test_revision_guards.py`, `test_claims.py`, `test_schema.py`, `test_migrations.py`.
