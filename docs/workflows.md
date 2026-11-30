# Working with Muster

Baselines, CI for baselines, persona unit tests, and person pages. For the
concepts, see [concepts.md](concepts.md).

## Baselines in the product (versioned spec)

**`when` expressions use CEL.** Rules evaluate with Common Expression Language
(`&&`, `||`, `!`, `==`, `!=`, `in`, `<`, `<=`, `>`, `>=`, `startsWith`,
`endsWith`, `contains`); existing `and`/`or`/`not`/`not in` expressions are
translated automatically so stored versions keep working.

**Attributes come from the profile schema.** The baseline editor offers only
the attributes in the identity provider's profile schema (Okta: the base and
custom attributes of every user type), in a searchable list. **Refresh
attributes** reads the schema again, so a new Okta attribute can be used at
once. Publishing a spec (UI, YAML, or API) that names another attribute is
refused with that name. During a pass, a person with no value for an attribute
that a `when` reads does not match (also under `not`), and the risk "People
without an attribute that a baseline reads" lists them.
`GET /api/v1/baselines/attributes`, `POST /api/v1/baselines/attributes/refresh`.

Baselines are stored in the database and versioned:

- On first boot, the file (`MUSTER_SPEC_PATH`) is imported as version 1. Each
  publish creates a new immutable version (YAML, SHA-256, who, when, why,
  source `file`/`ui`/`api`/`restore`, and the gains/losses of the change). The
  latest version is live; the next reconcile pass uses it with no restart. When
  the file changes on disk later, the server logs a warning and Settings ›
  Baselines offers to load the file into the editor; it is never applied
  silently.
- **Publish rules:** the same diff as the preview runs first. A rule that
  cannot be evaluated, an app no connector reads, or a tenant change is
  refused; a change that removes access needs a reason. `base_version` provides
  optimistic concurrency (409 when someone published after you started).
  Audited as `spec.publish` and `spec.restore`.
- **Versions:** the page lists every version; load an old one into the editor,
  preview it, and publish it to restore it (a new version that records
  `restored_from`).
- **Per-baseline API:** `GET /api/v1/baselines`,
  `GET|PUT|DELETE /api/v1/baselines/{id}`. A `PUT` with the same body again is
  a no-op (no new version). Writes re-serialise the YAML, so comments in the
  spec are not kept after a per-baseline write.

## Spec preview and diff (CI for baselines)

Before a baseline change ships, the preview computes what it would do with the
live directory, without writing anything:

- **Gains, losses, and moves** per person, keyed by `(person, app, path, group)`:
  moving a grant from one baseline to another is a move, not a loss plus a gain.
- **Baselines** added, removed, or modified, with matched-people counts and the
  `when` and target changes; **expected grants per chain** before and after.
- **Risks**, most severe first: `removal` and `baseline_removed`,
  `tenant_change` and `invalid_when` (high); `no_connector` for an app no
  selected connector reads (high); `broad_when` (a rule matching at least half
  of the people), `large_gain`, and `empty_group` (an IdP group with no members
  yet) (medium); `coverage_gap` for a new target whose steps the plan cannot
  read, and `sla_change` (low).

Three ways to run it:

- **Settings › Baselines:** edit the spec, **Preview the change**, read the
  result, then **Publish** it or **Copy as Markdown** for a pull request.
- **API:** `POST /api/v1/spec/preview` with `{proposed, current?}`;
  `format=markdown` returns a ready PR comment.
- **CLI:** `muster diff proposed.yaml [--base current.yaml] [--url URL] [--format markdown|json]`
  (posts to `/api/v1/spec/preview` with `MUSTER_TOKEN`; exit 0 for no change, 1
  for changes, 2 on error), or `python -m muster.spec_preview proposed.yaml --base
  current.yaml [--api URL | --people people.json | --live] [--fail-on
  high,removal]`. Each gained or lost grant shows its last use when the
  connector implements `LastUse` (`last used <date>`, `never used`, or
  `usage not read`). `deploy/github/spec-preview.yml` is a GitHub Actions
  example that asks a running instance for the preview (no vendor credentials
  in the pipeline), comments on the pull request, and fails on high risks.

## Baseline unit tests

A persona file states the access that some attributes must give, and CI checks
it on every spec change with no directory read and no secret:

```yaml
personas:
  - name: Sales rep in EMEA
    attributes: {department: Sales, jobLevel: L2, region: EMEA, workerType: Employee}
    gets: [slack/sales-emea, workspace/emea-oncall]   # app/group
    never: [gcp/eng-platform]
    only: true                              # nothing more than gets
    baselines: [sales-emea, emea-oncall]    # optional: exactly these match
```

```bash
python -m muster.spec_test specs/acme.yaml specs/acme.tests.yaml [--format json] [--output report.md]
```

A persona fails when it misses a `gets` grant, has a `never` grant, has more
than `gets` with `only`, matches other baselines, or does not set an attribute
that a rule reads. A grant that no baseline gives at all fails too (most often
a typo). Exit code 0 when all pass, 2 when one fails, 1 on a bad file. This
repository's CI runs it on `specs/acme.yaml`; `deploy/github/spec-tests.yml` is
the example for a spec repository.

## Person page

The **Person page** (`/ui/people/<id>`) shows:

- the IdP state and "Moved on" or "Left on";
- **Access:** each grant with its result (Arrived or Removed, Missing or Not
  removed inside or past the SLA, Not provable) and the time taken from the
  hire date (`MUSTER_HIRE_DATE_ATTRIBUTE`), move, or exit to arrival or removal
  ("There at the first check" when it was present before history started);
- **Risks** on the person's accounts, followed by accounts, attributes, and
  groups.

`GET /api/v1/people/detail` returns `access`, `risks`, and `lifecycle_since`.
