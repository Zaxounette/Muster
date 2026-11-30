# API

The REST API under `/api/v1`, served by FastAPI; the live OpenAPI schema is at `/docs`.

## Routes

All `/api/v1` routes require an authenticated principal in `team` mode, and a
bearer token when `MUSTER_API_TOKENS` is set in `legacy` mode. Cookie-authenticated
write routes also require a CSRF header (`X-CSRF-Token`).

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/healthz`, `/readyz` | liveness / database + schema-head readiness |
| GET | `/ui/` | built dashboard, when `MUSTER_FRONTEND_DIR` exists |
| GET | `/api/v1/overview` | counts, chains, per-tier runs, and watermarks |
| GET | `/api/v1/chains` | per-chain conformance |
| GET | `/api/v1/grants?app=&result=&q=` | grant list |
| GET | `/api/v1/grants/{id}` | one grant with every hop |
| GET | `/api/v1/risks/{id}` | one risk with its steps |
| GET | `/api/v1/findings?status=&severity=&kind=&app=` | findings; `status=open` by default, `all` for everything |
| POST | `/api/v1/findings/{id}/acknowledge` | `{"note": "..."}` |
| POST | `/api/v1/findings/{id}/mute` | `{"minutes": 240, "note": "..."}`; expires on its own |
| POST | `/api/v1/findings/{id}/reopen` | clear ack and mute |
| GET | `/api/v1/finding-groups?status=&severity=&app=` | root-cause groups with blast radius and members |
| GET | `/api/v1/finding-groups/{id}` | one root-cause group |
| POST | `/api/v1/finding-groups/{id}/acknowledge\|mute\|reopen` | apply an action to every eligible member finding |
| GET | `/api/v1/finding-types`, `/finding-types/{id}` | check catalog and per-check details |
| PUT | `/api/v1/finding-types/{id}/enabled` | turn a risk check on or off |
| GET | `/api/v1/runs` | reconcile history with scope |
| GET | `/api/v1/incidents?app=&state=` | vendor incidents; `state=active\|resolved\|all` |
| POST | `/api/v1/reconcile?scope=fast\|medium\|full` | run a tier now (default `full`) |
| GET | `/api/v1/spec` | live spec: YAML, parsed spec, version, `file_differs` |
| PUT | `/api/v1/spec` | publish `{yaml, reason, base_version}` as a new version |
| GET | `/api/v1/spec/versions`, `/api/v1/spec/versions/{n}` | version history; one version with its YAML |
| POST | `/api/v1/spec/versions/{n}/restore` | publish an old version again |
| GET | `/api/v1/baselines`, `/api/v1/baselines/{id}` | baselines as JSON with `spec_version` |
| PUT, DELETE | `/api/v1/baselines/{id}` | create, replace, or remove one baseline |
| GET | `/api/v1/spec/source` | the spec file text on disk |
| POST | `/api/v1/spec/preview?format=json\|markdown` | diff a proposed spec (and optional base) against the live directory |
| GET | `/api/v1/auth/config` | public login/config discovery |
| POST | `/api/v1/auth/login`, `/auth/logout` | local session login / revoke current session |
| GET | `/api/v1/me` | caller identity, role, and permission atoms |
| GET | `/api/v1/me/sessions` | active sessions for the caller |
| POST | `/api/v1/me/sessions/{id}/revoke`, `/me/sessions/revoke-all` | revoke one or all sessions |
| GET/POST | `/api/v1/tokens` | list / create tenant-wide API tokens |
| POST | `/api/v1/tokens/{id}/rotate` | rotate an API token secret |
| DELETE | `/api/v1/tokens/{id}` | revoke an API token |
| GET | `/api/v1/audit?action=&actor=&limit=&offset=` | audit log |
| GET | `/api/v1/connectors` | connector inventory: health, schedule, capability matrix |
| GET | `/api/v1/connectors/{id}` | one connector |
| POST | `/api/v1/connectors/{id}/test` | run a bounded read-only test read (30s cooldown) |
| GET | `/api/v1/coverage-gaps?app=` | plan-gated steps, grouped by app, step, and requirement |
| GET | `/api/v1/leavers` | each watched leaver, their exit state, and each access |
| GET | `/api/v1/movers` | each mover, the old access that must go, and its state |
| GET | `/api/v1/coverage?app=&reason=&path=&days=&product=` | proof levels per app, 30-day trend, backlog with next steps (grant hops carry `proof_limit`) |
| GET | `/api/v1/changes?group=&person=&source=` | stored vendor change events |

Grant detail also returns `history` (newest 50 periods), `history_total`,
`history_since`, `last_run_id`, and `changes` (related change events, with
`likely_cause`); each hop carries `gap` when it is a coverage gap and `raw`, the
exact response the downstream tool gave for that step. Root causes carry
`likely_cause`.

`/findings` also accepts `group_id=`, and each finding carries `root_kind` and
`group_id`.
