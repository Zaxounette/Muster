# How Muster works

Concepts: the chain model, lifecycles, issues and root causes, proof strength, history and vendor context. For how to run the product, see the [README](../README.md).

## The chain model

Every grant is evaluated as a chain:

```
HR attribute → IdP profile → rule → IdP group → push / provisioning → app state
```

Per-grant outcome is `conformant`, `drifted` or `unverifiable`, with a phase
(`transient` inside the SLA window, `stuck` past it) and a region (`systemic`,
`config`, `out-of-band`). Verification level says how strongly the outcome was
proven: `verified_at_app`, `app_presence`, `config_and_logs`,
`idp_signals_only`, `unverifiable`. `app_presence` means the account provably
exists and is active downstream, without proof of group membership.

The customer declares intent in a small YAML spec (`specs/acme.yaml`); the
evaluator compares that declaration with observed downstream state. It never
parses IdP rule languages.

Findings are durable: a row keeps its identity and `first_seen` across passes, so
age (and therefore `stuck`) survives restarts. A problem that disappears is
closed; if it returns later the same row is reused with a fresh clock.

## Access and risks

A **grant** (shown as "Access") is only access that a baseline gives. Each grant
has a lifecycle: `active` (joiners included), `mover` or `leaver`. Anything a
check finds that no baseline gives is a **risk**, its own object: an app account
the identity provider does not know, a member no baseline expects, a
configuration check (unused access included), or a connection with no
successful read. A finding points at a grant (`grant_id`) or a risk
(`risk_id`), never both. Checks build their results with
`baseline_id=no-baseline` in memory; the pass stores them in the `risks` and
`risk_steps` tables, never as grants. So every total and percentage (Home, chain
health, proof strength, and the people directory) counts access only.
`GET /api/v1/grants` is access only; `GET /api/v1/risks/{id}` gives a risk with
its steps.

Result words in the UI: **Right**, **Not right**, **Not provable** for
`conformant`, `drifted`, `unverifiable`. Detail pages keep the precise words
(Missing, Not removed, inside or past the SLA). API codes do not change.

## The dashboard

Six pages: **Home**, **Issues**, **People**, **Access**, **Reports** (Proof
strength), and **Settings** (Connections, Baselines, Checks, Users/API tokens).
The lifecycle is a filter, not a product: Issues and Access have Active, Movers,
and Leavers, each with its own counts (leaver counts never mix with the others).
People has Everyone, Moved, and Left. Home shows the setup steps first while a
necessary step is open, then what needs action. The sidebar footer shows when
the last check ran and "Check now". Below 1200 px the sidebar is a 64 px icon
rail; tablet (1024 px) and desktop only, no phone layout.

URLs: `/ui/home`, `/ui/issues[?lifecycle=movers|leavers]`,
`/ui/issues/rc/<id>`, `/ui/people[?show=moved|left]`, `/ui/people/<id>`,
`/ui/access[?lifecycle=…]`, `/ui/reports`,
`/ui/settings/<connections|baselines|checks|users>`. Old URLs
(`/ui/<baseline|leavers>/<page>`) still open the same view.

## Breaks and risks (the Issues page)

An issue is a **break** (about an access: it did not arrive, did not go, or
changed in the app; an SLA runs) or a **risk** (about a risk: configuration
or an account that can cause a break or a leak; no SLA).

- The Issues page has two tabs, "Breaks" and "Risks", each with its count
  of issues (`?issues=risks`). Breaks keep their SLA sections; risks are one
  list. `GET /finding-groups` and `GET /findings` take
  `issues=breaks|risks|all` (default all); `/finding-groups` returns both
  tab counts in `issues`.
- The navigation badge is the number of breaks past the SLA: the same
  number as Home's "Needs action" and the Breaks tab's "past the
  SLA" section. Home also says how many risks are open.

## Leavers

Active access checks prove that expected access **arrives**; leaver checks
prove that a leaver's access is **gone**. Both use the same engine, connectors
and settings, with separate counts and findings: the API takes
`?product=baseline|leavers` on `/overview`, `/grants`, `/findings`,
`/finding-groups` and `/coverage` (`baseline`, the default, never counts
leaver grants), and `lifecycle=` where the list has one.

- **Who is a leaver:** a person the directory reports as not active
  (suspended, deprovisioned) whose status changed in the last
  `MUSTER_LEAVER_WATCH_DAYS` (default 30). Okta also reads SUSPENDED and
  DEPROVISIONED users; `statusChanged` is the leave time. Without a time, the
  first pass that saw the person inactive is used (`left_at_source: observed`).
- **What is checked:** every access the person had (their stored grants) and
  every baseline their retained attributes still match. The grant keeps its id,
  so its history shows the exit (`expected: removed`).
- **Exit steps:** Okta profile inactive; IdP group (still listed is noted, not a
  verdict: reactivation restores it); then each app through the optional plugin
  protocol `RemovalProbe.observe_exit` (`ok` = no access, `drift` = access
  remains). Workspace: account suspended or deleted. Slack: account deactivated
  (works on every plan). GCP: the group that holds the binding no longer lists
  the person; federation: the IdP cannot issue a token (sessions issued before
  last until they expire: `usage_not_observed`). A plugin without a removal read
  gives `removal_not_read`, never a pass.
- **Verdict:** access that remains is a `retained_access` finding: high inside
  the leaver SLA (spec `leaver_sla_minutes`, default `sla_minutes`), critical
  after it. Leaver root causes never merge with active or mover ones.
- **Pages:** People › Left (each leaver, overall state and each access) and
  Issues › Leavers (root causes and findings, with the usual actions).
  `GET /api/v1/leavers` gives the same data.
- The development tenant has three leavers, Marco (Slack still active, after
  the SLA), Elif (still in the GCP group, inside the SLA) and Gustavo (exit
  verified), and one mover, Nora (Engineering to Finance 2 h ago; the
  Workspace group still lists her). `MUSTER_DEMO_DATA_LIFECYCLE=false` removes them.

## Movers

Muster checks that each person's access matches their baselines: new access
arrives (joiner checks) and, for a mover, old access goes. People › Moved lists
movers; `stale_access` findings appear in Issues › Movers, with their own root
causes.

When an active person no longer matches a
baseline that still exists, that baseline's access must go. The first pass
that sees the mismatch is the move time (`grants.lifecycle_since`). The
check keeps the grant id with `expected: removed`: the HR attribute (the old
rule), the IdP group (still a member = access remains, since the person is
active), and the person-level steps of the normal app read, inverted
(present = remains, missing = removed). Group-level steps (IAM binding,
federation) are left out because they stay for the other members. When the
person keeps other access in the same app, a seat read cannot prove one
group's removal (`seat_only`). Access that another current baseline still
grants is not checked (a move between baselines). A narrowed rule in a spec
edit is checked the same way. Old access is `stale_access`: medium inside
`mover_overlap_minutes` (spec; default `sla_minutes`), high after it. A
proven removal stays watched for `MUSTER_MOVER_WATCH_DAYS` (default 30); old
access that remains is watched until it is gone. The mover's new access is a
normal active access check. `GET /api/v1/movers`.

**Add to baseline.** Sometimes old access is not privilege creep: the new
baseline is missing access that the person still needs. On a `stale_access`
finding (or its root cause), **Add to baseline** sits next to Acknowledge and
Mute. It lists the person's current baselines and, before anything changes,
discloses exactly what the update does: the YAML added and the version it
makes; the baseline's rule and everyone it matches now; who gains the access
(names and emails, with the people other than the mover called out) and who
already has it from another baseline; that anyone who matches the rule later
also gets it and loses it when they stop matching; who is not in the IdP
group yet (the baseline makes the system expect the access, but only the IdP
gives it, so each of them shows as a new finding right after the change until
a group rule or an assignment adds them); and the risks (one quiet line when
there are none). The operator decides: **Add** publishes a new spec version
with a reason (same checks and audit as any publish, plus
`finding.add_to_baseline`). On the next pass the access is expected under the
new baseline, so the mover check and its finding close. When only this person
needs the access, **Mute instead** opens the mute dialog for the same finding.
API:
`GET /api/v1/findings/{id}/baseline-options`,
`POST /api/v1/findings/{id}/add-to-baseline {baseline_id, reason, dry_run}`.

## Root-cause grouping

Findings are per grant, so one broken Group Push used to show as one finding per
stranded new hire. Each finding now records its **root hop**: the culprit's
`caused_by` when a connector knows it (a push that never replayed, a partial
push), otherwise the failing hop itself (a renamed group behind a federation
binding). Findings that share `(tenant, baseline, app, group, root hop)` form one
root-cause group with a stable id.

- **Blast radius** is people affected out of the people the baseline expects in
  that group, counted by person, not by grant.
- **Group actions** apply to the member findings that exist now and are eligible
  (acknowledge → open ones, reopen → acknowledged/muted ones). Each is one audit
  event (`finding_group.*`) listing the finding ids. Decisions survive
  reconciles, like single-finding actions.
- **A newcomer is never covered silently.** Someone who joins a group after it
  was acknowledged or muted arrives as an open finding, because new impact is
  news.
- Vendor incidents remain context only on groups too.

The Issues page opens on **Root causes** (an accordion of groups, worst and
widest first, with what broke, the evidence, and the people affected); **All
findings** keeps the per-grant table.

## Issue titles and short rows

Every issue has a title "<what> · <where>" and one line, written by the
server (`title`, `line` on each issue), so the list, the issue page, the
Home and alert titles say the same thing, with the identity provider's
real name.

- Breaks: what comes from the kind and the step that broke ("Push failed",
  "Missing in Google Workspace", "Not removed in Slack", "Changed outside
  Okta", "Cloud binding broken"); where is the group. A leaver's account
  that no baseline covers: "Account not removed in Slack · <person>".
- Risks: what is the check's `short` name (a new optional catalog field, 40
  characters at most; every built-in check has one); where is the one
  affected item, else "3 people" or "3 items".
- A list row is two lines at most: the title and one line, each cut with an
  ellipsis; the full text is in a tooltip and on the issue page.

## The issue page

`GET /finding-groups/{id}` adds `what_happened` and `fix`, and the issue page
shows one card:

- **What happened**: 3 sentences at most: what is wrong now (from the kind
  and the broken step; never the step's own status line, so a broken push
  never reads "healthy since"; a failed push quotes the tool's own reason),
  who it affects, and since when ("This started 2 h 14 min ago.").
- **Fix**: one numbered list, 5 steps at most: the steps for this issue from
  the plugin when it gives some, else the check's steps, never both; the
  last step stays.
- "About this check" opens the check page (its description and general
  steps). "Show the evidence" (closed) has the step's detail and note, the
  evidence line and the likely cause.
- One H1 per page: the page title, or on an issue page the issue title after
  the breadcrumb. The sidebar wordmark is not a heading.

## Coverage gaps (plan limits are not findings)

When a step can only be read with a higher plan (SKU) or an opt-in premium
credential, for example IdP group membership in Slack, which needs SCIM on
Business+ or Enterprise Grid, the connector marks that step with `gap` naming
what would unlock it. The core then:

- never creates a finding for it, never assigns a severity and never alerts;
- still creates a finding for a real failure on another step of the same chain;
- keeps the grant result honest (`unverifiable` when nothing else proves it);
- records it in `coverage_gaps` (open/closed like findings) and shows it on the
  Home and Settings › Connections, and in the grant trace.

A missing API scope is not a gap: the operator can fix it, so it stays a
finding. In Slack, user groups on a free plan and SCIM without Business+/Grid
(or without the opt-in token) are gaps.

## Proof strength (coverage backlog)

Conformance says whether access looks right; coverage says how strongly that is
proven. **Reports › Proof strength** shows the share of grants at each verification
level (overall, per app, and the change over 30 days from history) and a
backlog: for each grant below `verified_at_app`, why, who can act on it and the
next step.

- Reasons come from stored steps only: a step's `gap` becomes `plan_limit`
  (with its requirement), and a step's `proof_limit` code is used as is.
  Connectors pick codes from a fixed vocabulary: `usage_not_observed`,
  `no_group_expansion`, `conditional_binding`, `seat_only`, `missing_scope`,
  `read_failed`. The level itself adds `seat_only`, `config_only` or
  `idp_only` when no step names a reason.
- Each item names who can act: your connector, your configuration, your plan,
  or a product limit. Items that you can fix sort first.
- Each item has one of two resolution paths (`path`, filter with `?path=`):
  - **coverage**: a higher plan (SKU) or opt-in credential lets the system read
    a step it cannot read now, for example Slack Business+ or Enterprise Grid
    for SCIM (`plan_limit`).
  - **accuracy**: the step is read, but proves less because something is
    missing in a tool or its setup: a scope, a connector, nested group
    expansion, usage logs, or a failed read (every other code).

  `summary.paths` counts items and grants for each path; the page shows them as
  two cards, **Increase coverage** and **Increase accuracy**.
- Coverage never creates findings.

Grant IDs are stable: `tenant:baseline:app:path:group:person`.

Acknowledgements and mutes survive reconciles; a mute reopens automatically once
`muted_until` passes. A tier only closes findings for grants it actually
evaluated, so a `fast` pass cannot quietly close an IAM finding.

## Grant history (change-only)

History is stored per change, not per run. A period is one stretch of
unchanged state: the run that first saw it, the run that last confirmed it,
how many runs confirmed it (proof of continuous monitoring), its duration, and
what changed when it began (for example `result: drifted -> conformant`,
`app_state step: drift -> ok`). An unchanged pass only updates the open period
in place, so storage grows with events, not with polling: broken → fixed →
broken is three rows whatever the cadence.

A change is a difference in result, phase, region, verification,
expected/actual, or any hop's status or cause. Free text (evidence strings with
read times) is not compared, so real connectors do not open a period per pass;
the text is kept in the period's snapshot as first observed. A grant the
baseline no longer expects closes its period as `withdrawn`.
`MUSTER_HISTORY_RETENTION_DAYS` (default `0` = keep forever) prunes closed periods
older than that on full passes. The grant drawer shows the history as a strip
and a list.

## Synthetic history (development tenant)

The synthetic tenant (`demo_data` plugin) is static, so its real history only
starts when the server first runs. With `MUSTER_SYNTHETIC_HISTORY=true` (default;
only plugins with a `dev_seed` hook use it, real plugins never do), startup
back-fills a scripted, labelled past once per database:

- hire dates per person; a new hire's grant starts with its drift;
- each open finding's drift starts at that finding's `first_seen` in the
  database and turns from transient to stuck after the spec's SLA, exactly as
  reconcile classifies it, so timelines agree with the findings;
- past broken-then-fixed episodes on grants that are healthy now (for example
  Sam's push mapping 12 days ago, Leo's out-of-band removal 2 days ago);
- run counts estimated from each app's cadence.

Seeding only writes before each grant's first real period, extends that period
when the state is the same, and marks every row it touches `synthetic`. The
grant drawer tags those periods. Scripts live in
`connectors/demo_data_history.py`.

## Exact downstream responses

Every step of a chain keeps the response the downstream tool gave for it:
the Okta user record and Group Push mapping, the Workspace member or user
record (or a statement of what the member list did not contain), the GCP
`getIamPolicy` bindings for the role, the Slack user object, user group or
SCIM body. When a read fails, the step keeps the vendor's HTTP status and
body. Responses are capped at 16 KB and passed through the credential
scrubber; free text is never compared for history, so this adds no history
noise. The grant trace shows each one under **Show the response from <app>**.

## Change correlation

Plugins may implement `ChangeLog.changes(since, until)`: read-only audit
events with the groups and people they touched and the exact vendor JSON. The
core reads each source at the start of every pass, keeps one watermark per
source (`changes:<plugin>`; the first read looks back 7 days), stores events
once (`change_events`), and never fails a pass because a feed failed.

- **Okta**: System Log, filtered to `group.*`, `application.provision*` and
  `user.lifecycle*` events; targets give the groups and people.
- **Google Workspace**: the admin events (group membership, group and user
  changes). With `MUSTER_GOOGLE_ORGANIZATION` set, they are read
  from Cloud Logging at the Google Cloud organization, with the product's
  service account: no user account, no delegation, no Pub/Sub. See
  "Workspace changes from Cloud Logging" in [connectors.md](connectors.md). Without it, the Admin Reports
  API is used, with its own token (`admin.reports.audit.readonly`); Google
  refuses that API to a service account that only holds an admin role, so it
  works only with delegation to a user, which the product does not do. The
  connector test says so.
- **GCP and Slack**: no change feed yet; their problems show no recorded change.

## Vendor incidents and outages

A vendor outage looks like broken access from our side, so the app also reads
public status pages and feeds. Sources are declared **by each plugin**, never in
the core:

| Plugin | Source | Format |
| --- | --- | --- |
| Okta | `status.okta.com/api/v2/summary.json` | Statuspage.io |
| Workspace | `google.com/appsstatus/dashboard/incidents.json` | Google incidents JSON |
| GCP | `status.cloud.google.com/incidents.json` | Google incidents JSON |
| Slack | `status.slack.com/feed/rss` | RSS 2.0 (Atom also supported) |

- Read-only public endpoints, no vendor plan or credential, short timeout, one
  collection at boot plus `MUSTER_STATUS_INTERVAL_SECONDS` (default 300s).
- **Polling is deliberately sparse**: only apps whose chain has a failure
  (drifted or unverifiable grants) are polled, and each app is fetched at most
  once every `MUSTER_STATUS_MIN_INTERVAL_SECONDS` (default 300s), using the
  persisted `checked_at` so restarts cannot hammer a vendor. Healthy chains show
  `state: idle` and cause zero outbound calls.
- A failed status fetch becomes `state: unknown` with the error, never a crash;
  one failing vendor does not block the others.
- Active incidents appear as `vendor_status` / `active_incidents` in
  `/api/v1/overview`, as `vendor_incident` on findings for that app, and via
  `/api/v1/incidents?app=&state=`. **Incidents never close, mute or downgrade a
  finding.**
- A failed app read during reconcile is now isolated per grant: it becomes
  `unverifiable` with a "did not respond" hop instead of aborting the pass, and
  never counts as `conformant` or `drifted`.
- RSS is a history feed, not a live status object: only items without resolution
  wording from the last 6 hours count as active.
- The demo data tenant ships an outage scenario: Slack's Web API times out on the
  seat check while the SCIM drift finding for Priya Nair stands unchanged, and a
  resolved incident proves history is not treated as active.

### Vendor outages in grant history

An incident enters a grant's history only when it had an effect on a read:

- **Impact:** a step's read failed (`proof_limit = read_failed`) and the
  failure began inside an incident for the same app, from 30 minutes before
  the vendor posted it (status pages lag) until it was resolved. A failed read
  already changes the state, so it is its own period. That period is tagged:
  - `outage` when the failed read is the only problem: the history shows the
    outcome **Vendor outage**, a less critical outcome than drifted or
    unverifiable;
  - `partial` when a real failure stands beside it: the outcome stays, with a
    note that names the incident.
- **No impact:** every read succeeded during the incident. History does not
  change.
- A failure that began long before an incident is not blamed on it.
- Tagging is metadata (`outage_effect`, `outage` on each period; `outcome` in
  the API). It never changes the state hash, a finding, or coverage.
  It runs after each pass and after each status poll, so an incident that the
  vendor posts late still tags the period afterwards.
- The development tenant has two labelled synthetic incidents: a Slack Web API
  incident that stopped Priya's reads for about 2 hours 6.5 days ago (outage
  period), and a GCP console incident with no read impact (no history change).
