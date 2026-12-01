# Working with Muster

How to manage baselines, preview changes in CI, and read user pages. For core concepts, see [concepts.md](concepts.md).

## Baselines in the dashboard

**`when` expressions use CEL.** You write rules using Common Expression Language (`&&`, `||`, `!`, `==`, `!=`, `in`, `<`, `<=`, `>`, `>=`, `startsWith`, `endsWith`, `contains`). Legacy `and`/`or`/`not`/`not in` syntax is translated automatically so older versions keep working.

**Attributes come from your IdP schema.** The baseline editor offers only the attributes present in your identity provider's profile schema (for Okta, base and custom attributes across all user types). Click **Refresh attributes** (`POST /api/v1/baselines/attributes/refresh`) whenever you add a new Okta attribute so you can use it right away.

Publishing a baseline that references an unknown attribute is rejected. During a sync, a user missing an attribute that a `when` rule reads does not match (even under `not`), and the *"Users without an attribute that a baseline reads"* check lists them.

Baselines are versioned in PostgreSQL (or SQLite locally):

- **Initial import:** On first boot, Muster imports `MUSTER_SPEC_PATH` as version 1. Each publish creates a new immutable version recording the YAML, SHA-256 hash, author, timestamp, reason, source (`file`, `ui`, `api`, or `restore`), and access gains/losses.
- **Live reload:** The latest version takes effect on the next sync without a restart. If the file on disk changes later, Muster logs a warning and **Settings › Baselines** offers to load it into the editor—it never overwrites your live spec silently.
- **Publish guardrails:** Every publish runs the same diff as Preview first. Unparseable rules, apps with no active integration, or tenant changes are rejected, and any change that removes access requires a reason. Optimistic concurrency (`base_version`) prevents overwriting someone else's concurrent edit (`409 Conflict`).
- **Version history:** You can inspect any previous version, load it into the editor, preview it, and publish it to restore it (`spec.restore`).
- **Per-baseline API:** `GET /api/v1/baselines` and `GET|PUT|DELETE /api/v1/baselines/{id}`. Re-sending the exact same body is a no-op. Note that per-baseline API writes re-serialize the YAML, so inline YAML comments are not preserved.

## Baseline YAML schema

A baseline spec declares a tenant, SLA targets, and one or more `baselines` (see [`specs/acme.yaml`](../specs/acme.yaml) for a full example):

### Top-level fields

| Field | Required | Default | Description |
| --- | --- | --- | --- |
| `tenant` | Yes | — | Lowercase UUID v4 tenant ID; must match `MUSTER_TENANT`. |
| `sla_minutes` | No | `60` | Positive integer; minutes before missing joiner access becomes past-SLA. |
| `leaver_sla_minutes` | No | `sla_minutes` | Minutes before retained leaver access becomes past-SLA. |
| `mover_overlap_minutes` | No | `sla_minutes` | Minutes a mover's old access may overlap before becoming past-SLA. |
| `baselines` | Yes | — | Non-empty list of baseline objects. |

### Baseline fields (`baselines[]`)

| Field | Required | Description |
| --- | --- | --- |
| `id` | Yes | Unique identifier for the baseline (e.g. `eng-platform`). |
| `when` | Yes | CEL expression over IdP profile attributes (max 2000 characters). |
| `grant` | Yes | Non-empty list of target grants. |

### Grant fields (`baselines[].grant[]`)

| Field | Required | Default | Description |
| --- | --- | --- | --- |
| `app` | Yes | — | Target app ID (e.g. `workspace`, `gcp`, `slack`). |
| `group` | Yes | — | Target group name in the IdP / app. |
| `path` | No | `auto` | Verification path (`auto`, `group`, `federation`, `seat`, `usergroup`). |
| `role` | No | — | Expected role in the app group (e.g. `member`). |
| `binding` | No | — | Cloud IAM role binding (e.g. `roles/container.developer` for GCP). |
| `scope` | No | — | Cloud resource scope (e.g. `projects/platform-prod` for GCP). |
| `pool` | No | — | Workforce Identity Federation pool ID (GCP `path: federation`). |
| `principal_group` | No | `group` | Group claim mapped by the federation pool (when it differs from `group`). |
| `expected_ou` | No | — | Expected organizational unit path for matched users (Workspace OU check). |

## Previewing baseline changes (Spec Diff & CI)

Before a baseline change goes live, you can preview its exact impact against your live directory without writing anything:

- **Gains, losses, and moves** per user, keyed by `(user, app, path, group)`. Moving a grant from one baseline to another is shown as a move rather than a loss plus a gain.
- **Baseline summary** with matched-user counts and expected grants per chain before and after.
- **Risk flags**, grouped by impact level:
  - *High:* `removal`, `baseline_removed`, `tenant_change`, `invalid_when`, `no_connector`
  - *Medium:* `broad_when` (matches ≥50% of users), `large_gain`, `empty_group`
  - *Low:* `coverage_gap`, `sla_change`

You can run a preview in three ways:

1. **Dashboard:** In **Settings › Baselines**, edit the spec, click **Preview the change**, review the diff, and either **Publish** or **Copy as Markdown** for a pull request.
2. **REST API:** `POST /api/v1/spec/preview` with `{proposed, current?}` (add `?format=markdown` for a ready-to-paste PR comment).
3. **CLI:** Run `muster diff proposed.yaml [--base current.yaml] [--url URL] [--format markdown|json]` (reads `MUSTER_URL` and `MUSTER_TOKEN`, falling back to `MUSTER_API_TOKEN`; exits `0` on no change, `1` on changes, `2` on error), or `python -m muster.spec_preview proposed.yaml --base current.yaml [--api URL | --people people.json | --live] [--fail-on high,removal]` (reads `MUSTER_API_TOKEN` when calling `--api`).

See `deploy/github/spec-preview.yml` for a GitHub Actions example that posts a PR comment from a running Muster instance without needing vendor credentials in CI.

## User pages

Each user's page (`/ui/people/<id>`, backed by `GET /api/v1/people/detail`) gives you a single view of their identity and access:

- **Lifecycle state:** Current IdP status and *"Moved on"* or *"Left on"* dates.
- **Access:** Every expected grant with its result (*Arrived*, *Removed*, *Missing*, *Not removed*, or *Not provable*), SLA status, and time to arrive or revoke from their hire date (`MUSTER_HIRE_DATE_ATTRIBUTE`), move, or exit. Grants that already existed before Muster began tracking show *"There at the first check"*.
- **Risks & inventory:** Active risk findings on the user's accounts, followed by their linked accounts, profile attributes, and group memberships.
