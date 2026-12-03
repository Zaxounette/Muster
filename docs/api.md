# REST API

Muster exposes its REST API under `/api/v1`, served by FastAPI. You can explore the live OpenAPI schema at `/docs` on any running instance.

## Authentication, Permissions & Errors

In `team` mode, every `/api/v1` route (except `/api/v1/auth/config` and `POST /api/v1/auth/login`) requires an authenticated principal. In `legacy` mode, routes require a bearer token whenever `MUSTER_API_TOKENS` is set. Cookie-authenticated writes also require a CSRF header (`X-CSRF-Token`).

- **Permissions:** Routes check fine-grained permission atoms rather than role names (see [auth.md](auth.md) for the 6 built-in roles and 14 permission atoms):
  - Dashboard, findings, grants, people, coverage, and setup reads require `findings:read`.
  - Finding/group triage (`acknowledge`, `mute`, `assign`, `reopen`, ticket links, and `add-to-baseline`) requires `findings:write` (`add-to-baseline` also requires `spec:write`).
  - Spec and baseline reads require `spec:read`; publishing, editing, restoring, or refreshing attributes requires `spec:write`.
  - Manual sync (`POST /api/v1/reconcile`) requires `reconcile:run`; toggling checks or marking setup reviewed requires `settings:write`.
  - Integration inventory reads require `connectors:read`, test reads require `connectors:test`, and saving config requires `connectors:write`.
  - User listing requires `users:read`, user edits/session revocations require `users:write`, tenant API tokens require `api_tokens:write`, and audit log reads require `audit:read`.
- **Error format:** Errors return JSON with `{"detail": "..."}` (or FastAPI's validation error array on `422 Unprocessable Entity`). Common status codes are `400` (invalid input or spec error), `401` (unauthenticated), `403` (missing permission or CSRF token), `404` (not found), `409` (optimistic-concurrency conflict such as stale `base_version`), and `429` (rate limit or test-read cooldown).

## Routes

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/healthz`, `/readyz` | Process liveness / database + schema-head readiness |
| GET | `/`, `/tests`, `/people`, `/access`, `/reports`, `/settings/*` | Built dashboard at root when `MUSTER_FRONTEND_DIR` exists (legacy `/ui/*` returns `308`) |
| GET | `/api/v1/overview` | Counts, chains, per-tier sync runs, and watermarks |
| GET | `/api/v1/chains` | Per-chain conformance |
| GET | `/api/v1/capabilities` | Active connector capabilities, apps, and paths |
| GET | `/api/v1/setup` | Onboarding checklist status (integrations, sync, baselines) |
| POST | `/api/v1/setup/baselines-reviewed` | Mark initial baselines as reviewed in onboarding |
| GET | `/api/v1/grants?app=&result=&q=` | Expected grant list |
| GET | `/api/v1/grants/{id}` | Single grant with every hop, history, and changes |
| GET | `/api/v1/risks/{id}` | Single risk check with its steps |
| GET | `/api/v1/people` | Directory people list with access/finding counts |
| GET | `/api/v1/people/detail` | Single person's lifecycle state, grants, risks, and accounts |
| GET | `/api/v1/findings?status=&kind=&app=&group_id=` | Findings (`status=open` by default, `all` for everything) |
| POST | `/api/v1/findings/{finding_id}/acknowledge` | Acknowledge with `{"note": "..."}` |
| POST | `/api/v1/findings/{finding_id}/mute` | Mute with `{"minutes": 240, "note": "..."}` (auto-expires) |
| POST | `/api/v1/findings/{finding_id}/assign` | Assign or unassign an owner (`{"owner": "..."}`) |
| POST | `/api/v1/findings/{finding_id}/reopen` | Clear acknowledgement and mute |
| GET | `/api/v1/findings/{finding_id}/baseline-options` | Candidate baselines for adding an unexplained/mover grant |
| POST | `/api/v1/findings/{finding_id}/add-to-baseline` | Add a finding's grant directly to a baseline and publish |
| GET | `/api/v1/finding-groups?status=&app=` | Root-cause groups with blast radius and members |
| GET | `/api/v1/finding-groups/{gid}` | Single root-cause group |
| POST | `/api/v1/finding-groups/{gid}/acknowledge\|mute\|assign\|reopen` | Apply an action to every eligible member finding |
| POST | `/api/v1/finding-groups/{gid}/links` | Attach an external remediation/ticket link to a group |
| DELETE | `/api/v1/finding-groups/{gid}/links/{link_id}` | Remove a remediation/ticket link from a group |
| GET | `/api/v1/finding-types`, `/finding-types/{id}` | Check catalog and per-check details |
| PUT | `/api/v1/finding-types/{id}/enabled` | Activate or deactivate a check |
| GET | `/api/v1/runs` | Sync history with scope |
| GET | `/api/v1/incidents?app=&state=` | Vendor incidents (`state=active\|resolved\|all`) |
| POST | `/api/v1/reconcile?scope=fast\|medium\|full` | Trigger a sync tier now (default `full`) |
| GET | `/api/v1/spec` | Live spec: YAML, parsed spec, version, `file_differs` |
| PUT | `/api/v1/spec` | Publish `{yaml, reason, base_version}` as a new version |
| GET | `/api/v1/spec/versions`, `/api/v1/spec/versions/{n}` | Version history; one version with its YAML |
| POST | `/api/v1/spec/versions/{n}/restore` | Restore an older version as a new version |
| GET | `/api/v1/baselines`, `/api/v1/baselines/{baseline_id}` | Baselines as JSON with `spec_version` |
| PUT, DELETE | `/api/v1/baselines/{baseline_id}` | Create, replace, or remove a single baseline |
| POST | `/api/v1/baselines/match` | Evaluate a `when` expression against live directory people |
| GET | `/api/v1/baselines/attributes` | Known IdP profile attributes for baseline rules |
| POST | `/api/v1/baselines/attributes/refresh` | Refresh IdP profile attributes from the live directory |
| POST | `/api/v1/baselines/{baseline_id}/draft` | Validate and normalize a draft baseline without publishing |
| POST | `/api/v1/baselines/{baseline_id}/preview` | Preview access gains/losses for a single baseline change |
| GET | `/api/v1/spec/source` | Baseline spec file text on disk |
| POST | `/api/v1/spec/preview?format=json\|markdown` | Diff a proposed spec against the live directory |
| GET | `/api/v1/auth/config` | Public login and auth-mode discovery |
| POST | `/api/v1/auth/login`, `/auth/logout` | Local session login / revoke current session |
| GET | `/api/v1/me` | Caller identity, role, and permission atoms |
| GET | `/api/v1/me/sessions` | Active sessions for the caller |
| POST | `/api/v1/me/sessions/{id}/revoke`, `/me/sessions/revoke-all` | Revoke one or all sessions for the caller |
| GET | `/api/v1/users` | List tenant user accounts |
| PATCH | `/api/v1/users/{user_id}` | Update a user's role or disabled state |
| POST | `/api/v1/users/{user_id}/sessions/revoke-all` | Revoke all active sessions for a user |
| GET, POST | `/api/v1/tokens` | List / create tenant-wide API tokens |
| POST | `/api/v1/tokens/{id}/rotate` | Rotate an API token secret |
| DELETE | `/api/v1/tokens/{id}` | Revoke an API token |
| GET | `/api/v1/audit?action=&actor=&limit=&offset=` | Audit log |
| GET | `/api/v1/connectors` | Integration inventory: health, schedule, capabilities |
| GET | `/api/v1/connectors/{plugin_id}` | Single integration details |
| PUT | `/api/v1/connectors/{plugin_id}/config` | Save integration settings and encrypted secrets |
| GET | `/api/v1/connectors/{plugin_id}/mapping` | Inspect integration field/push mappings |
| POST | `/api/v1/connectors/{plugin_id}/test` | Run a bounded read-only test read (30s cooldown) |
| GET | `/api/v1/coverage-gaps?app=` | Plan-gated steps, grouped by app, step, and requirement |
| GET | `/api/v1/leavers` | Watched leavers, exit state, and expected removals |
| GET | `/api/v1/movers` | Watched movers, old access to remove, and state |
| GET | `/api/v1/coverage?app=&reason=&path=&days=&product=` | Proof levels per app, 30-day trend, and backlog |
| GET | `/api/v1/changes?group=&person=&source=` | Stored vendor change events |

## Response details

- **Grant detail** (`/api/v1/grants/{id}`) also returns `history` (newest 50 periods), `history_total`, `history_since`, `last_run_id`, and `changes` (related change events with `likely_cause`). Each hop includes `gap` (when plan-gated) and `raw` (the exact vendor response for that step).
- **Findings** (`/api/v1/findings`) carry `root_kind` and `group_id` linking back to their root cause, and **root-cause groups** carry `likely_cause`.
