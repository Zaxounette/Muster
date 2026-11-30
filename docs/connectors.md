# Connectors

Plugins, what each connector reads, and how to set them up. Every connector only reads. For settings, see [configuration.md](configuration.md).

## Plugins

Every vendor integration is a plugin. The core composes the selected plugins
into one `World`; the evaluator and scheduler never import a vendor module, so
adding a tool is a new plugin rather than a core change.

Built-ins:

| Plugin id | Provides | Requires |
| --- | --- | --- |
| `demo_data` | directory, group directory, workspace/slack/gcp probes | nothing |
| `okta` | directory (people, groups, push status, rules) | `MUSTER_OKTA_ORG_URL`, `MUSTER_OKTA_TOKEN` |
| `workspace` | Workspace probe, group directory, nested-group expansion | `MUSTER_GOOGLE_SERVICE_ACCOUNT_FILE`, `MUSTER_GOOGLE_WORKSPACE_DOMAIN` |
| `gcp` | GCP probe (needs a group directory; uses expansion when present) | `MUSTER_GOOGLE_SERVICE_ACCOUNT_FILE` |
| `slack` | Slack probe: seat on any plan, user groups on paid plans, IdP groups with SCIM | `MUSTER_SLACK_TOKEN`; optional `MUSTER_SLACK_SCIM_TOKEN`, `MUSTER_SLACK_ADMIN_TOKEN` |

Selection:

- `MUSTER_PLUGINS=okta,workspace,gcp,slack` selects explicitly.
- Empty `MUSTER_PLUGINS` falls back to the `MUSTER_CONNECTORS` preset: `none` (the
  default) → no connector, `demo_data` → `demo_data`, `live` → `okta,workspace,gcp,slack`.
- Zero connectors is a normal state: the API and the worker start, passes read
  nothing, and the dashboard says to add a connector in Settings › Connections.
  The development setup (`docker-compose.yml`, `.env.example`) selects `demo_data`.

At startup the core rejects unknown plugin ids, missing credentials (naming the
exact variables per plugin), two plugins claiming the same capability,
unresolved dependencies (for example `gcp` without a group directory), and a spec
whose declared apps no selected plugin covers.

A plugin is a `PluginSpec` plus a factory that returns an object implementing one
or more narrow contracts from `connectors/plugin.py`:

- `people`, `idp_group`, `push_mapping`, `rule_status` for a directory;
- `group_email`, `group_members` for a group directory;
- `expand_members` for optional nested-group expansion (a GCP group grant is
  `verified_at_app` only when membership is expanded and the binding resolves);
- `observe(target, person)` for one app probe.

A spec can also declare `remedy(context) -> Remedy | None`: numbered fix steps
and an optional link to the vendor's admin page for a root cause step the
plugin owns (`push`, `rule`, `app_state`, ...). The root cause page shows them;
the core asks each selected plugin and adds only the last step ("Run
reconcile"). It is a pure function: no vendor call, no credential in the URL,
and the core drops any link that is not `https://`. Point to a stable admin
page and say in the steps where to go from there, rather than guess a deep
link. The link is a link only: nothing writes to the vendor.

A spec can also give `setting_labels` ({setting: label}) for the connector form, for
example `{"okta_org_url": "Org URL"}`; the variable name stays as secondary text.
Without it, the core makes a plain label from the setting name.

**Baseline functionality never depends on a premium plan or an exclusive
credential.** If a vendor needs an enterprise tier or a single-tenant token to
prove group membership, the plugin still verifies what the cheapest usable plan
exposes and reports the rest as `unverifiable`. Premium checks are opt-in, and
never take a credential the customer needs for their own provisioning.

Retries (`connectors/http.py`, under every connector's HTTP client): a read
is tried **three times in all**. Retried: 408, 429, 500, 502,
503, 504 and network errors, waiting the server's `Retry-After` when it gives
one, else exponential backoff with full jitter (0.5 s, then 1 s; at most 8 s a
wait and 60 s a request). Never retried: 400, 401, 403, 404, which answer the
same on every try. Writes are never retried unless a connector allows a method
that is safe to repeat. The next pass is the outer retry.

Vendor limits worth knowing: Okta reports Group Push *status*, not per-user
failure detail. Workspace reads use a service account that holds a custom
read-only admin role (read users, groups and org units), with no delegation;
the Workspace domain is then required, because Google answers HTTP 400 to
`customer=my_customer` for such an account. Workspace admin role assignments
(built-in and custom roles, direct vs group-based) use
`admin.directory.rolemanagement.readonly`; when the scope is missing,
`admin_role_not_read` is reported. The admin audit log (`changes`)
is read from Cloud Logging instead of the Reports API, which needs
delegation to a user (without `MUSTER_GOOGLE_ORGANIZATION`, it falls back to
`admin.reports.audit.readonly`). Workspace also requests
`admin.directory.user.security` for leaver token/ASP checks and, when
`MUSTER_GOOGLE_GROUP_SETTINGS=true`, `apps.groups.settings` for group-setting
risks; Google offers no read-only variant for those two scopes, so they can
theoretically mutate, though the connector only issues GET reads with them.
When `MUSTER_GOOGLE_GMAIL_DELEGATION=true`, Workspace reads active Gmail
mailbox delegates (`users.settings.delegates.list`) with the strictly read-only
`https://www.googleapis.com/auth/gmail.readonly` scope via domain-wide delegation
and verifies the IAM state of both direct user delegates and expanded group
delegates (including nested groups).
When `MUSTER_GOOGLE_LICENSING=true`, Workspace reads license assignments with
`https://www.googleapis.com/auth/apps.licensing` to flag missing licenses on
active baseline users and paid seats still held by suspended accounts.
The GCP base IAM binding check uses `cloud-platform.read-only`, while the
effective-access check (C1), key-creation checks (`roles/iam.securityReviewer`,
`roles/logging.viewer`, `roles/serviceusage.apiKeysViewer`), and Workforce
Identity Federation reads need the `cloud-platform` scope: Google has no
read-only scope for role reads or Policy Troubleshooter, so the service
account's IAM roles are what keep it read-only (checked against a live
tenant). On the GCP **group** path, expanded membership plus a resolved binding
proves effective access (`verified_at_app`); without expansion, or with a
conditional binding, it stays `config_and_logs`. The **federation** path stays
`config_and_logs` because Data Access logs for STS are not read, so actual use
cannot be observed.

Slack is the worked example of the rule:

| Tier | Credential | Proves | Plan |
| --- | --- | --- | --- |
| seat | bot token, `users:read` + `users:read.email` | account exists, active, member vs guest | any plan |
| user group | same bot token + `usergroups:read` | membership in a Slack workspace user group | paid (Pro and above) |
| IdP group | SCIM bearer token | IdP group membership reached Slack | Business+/Grid |

A Slack **user group** is not an **IdP group**. `usergroups.list` returns
workspace user groups that people manage in Slack (or that Business+ SCIM
creates); on Enterprise Grid, groups synced from the IdP are a separate object
and are only visible through SCIM. So the user-group tier is a real group read on
a cheaper plan, but it does not by itself prove the IdP provisioning chain.

The SCIM token is optional and never taken implicitly, because many tenants can
mint only one and the IdP needs it for actual provisioning. Set `path` per grant
in the spec:

- `seat` — presence only, explicit lower assurance;
- `usergroup` — workspace user group via bot token, `unverifiable` without
  `usergroups:read` or a paid plan;
- `group` — IdP group, `unverifiable` without SCIM;
- `auto` (default) — IdP group when SCIM is configured, seat otherwise. It never
  guesses that a user group is an IdP group.

Every plugin is read-only: there is no code path that mutates a vendor.

Third-party plugins register through a normal entry point, no core patch needed:

```toml
[project.entry-points."muster.plugins"]
acme = "acme_watch.plugin:PLUGIN"
```

Plugins run in-process, which means they are trusted code with the service's
credentials. Install only pinned, reviewed packages; an out-of-process plugin
host is future work. Configuration (`MUSTER_PLUGINS`, the Connectors page) only
picks plugin ids among the installed ones; it never names a module to import,
and an unknown id is an error.

A plugin's setting names must not be core settings:
a plugin that names one (for example `env`, `database_url` or
`allow_private_destinations`) is refused when the plugins load, and a value
saved for a core name in the Connectors page is never applied. Give each
setting its own name, for example with the plugin id as a prefix
(`acme_token`).

### The core knows no vendors

Everything vendor-specific comes from the plugins, through `PluginSpec`:
their settings and defaults (`settings_defaults`; any `MUSTER_<NAME>` or
`MUSTER_<NAME>_FILE` that is not a core setting reaches them), membership of the
`live` preset, app display names (`app_labels`), the cadence tier of each
app (`tiers`), the IdP's name (`idp_label`), each app's part of a chain label
and whether it gets a push step (`chain_label`, `pushed`), paths that need no
coverage-gap requirement (`gap_free_paths`), the response fields to check on
a real tenant (`contracts`, `group_path`), and their finding types. A
third-party plugin that gives none of these gets generic words ("IdP →
app", a push step, no tier). Kept in the core on purpose: status page formats
(generic formats that plugins pick), and the step kinds that plugins and the
core share.

## Connectors in the dashboard

Admins (`connectors:write`) can enable, disable and rotate connectors in
Settings › Connections, without a restart: the next pass rebuilds the
connectors. A save tests the connector first and refuses a failed credential
check (an admin can save anyway), and the full set must still work together
(one directory, no app claimed twice, every app in the spec covered).

Secrets are write-only. Either paste the value, which is encrypted at rest with
`MUSTER_SECRET_KEY` (a Fernet key; comma-separated keys rotate), or store a
reference: `env:MUSTER_CONNECTOR_<NAME>` (or the connector's own `MUSTER_` setting) or `file:/path` under `MUSTER_SECRET_FILE_DIR`. A connector
with no saved config keeps its environment settings, and a field the dashboard
does not set falls back to the environment. Google keys can be pasted as JSON
(`google_service_account_json`) instead of a file path. Every save is audited
(`connector.config.update`) with field names only, never values.

## Connector inventory

The **Connectors** page (and `/api/v1/connectors`) states exactly what each
connector can and cannot see. Connecting and rotating connectors is in
Settings › Connections (see "Connectors in the dashboard" above).

- **Inventory.** Enabled plugins first, then installed-but-not-enabled ones,
  with their source (built-in or entry point) and which settings are set.
  Setting *values* are never returned, only `configured: true/false`.
- **Health.** Every reconcile pass records per-plugin read counts (ok/failed),
  the last good read and the last error, redacted before storage, in
  `connector_health`. Status is `healthy`, `degraded`, `error`,
  `misconfigured`, `unknown` or `disabled`, from whichever is newer: the last
  pass or the last test read.
- **Schedule.** The tiers that read through the plugin, their last run and the
  next expected poll.
- **Capability matrix.** Each plugin declares `capabilities` on its
  `PluginSpec` (what a read proves, and what it needs: plan, scope or optional
  token). A test read marks each one `ok`, `unavailable` (plan or permission
  gap, not a failure), `error` or `skipped`.
- **Test read.** Plugins may implement `test_read(context) -> TestReadResult`:
  a few single-page, read-only calls against the objects the spec names. Slack
  reports granted and missing scopes, Okta its rate-limit headers; vendors that
  report neither say so rather than guessing. Test reads are gated by
  `connectors:test`, CSRF-protected for sessions, audited as `connector.test`
  and limited to one per connector every 30 seconds.

Writing a plugin's `test_read` uses `connectors/probe.py`: `run_check` maps a
401 or timeout to `error`, and a 402/403 or `CoverageGap` to `unavailable`.

## Okta API service app

Instead of the SSWS API token, the Okta plugin can use an API service app:
OAuth 2.0 client credentials with a private key JWT (Okta takes only a key,
not a client secret, for its own API). Set `MUSTER_OKTA_CLIENT_ID`,
`MUSTER_OKTA_PRIVATE_KEY` (PEM; secret, stored encrypted, never shown again; a
key pasted on one line is fine) and, if the app has several keys,
`MUSTER_OKTA_KEY_ID`. With both a key and a token, the key wins. In Okta: create
an API Services app with public key / private key authentication, turn off
"Require DPoP", grant these scopes only: `okta.users.read`,
`okta.groups.read`, `okta.apps.read`, `okta.logs.read`, `okta.roles.read`,
`okta.schemas.read`, `okta.userTypes.read`, `okta.profileMappings.read`, and
give the app an admin role:

- **Organization Administrator:** reads the profile schema (the attribute list
  of the baseline editor and the configuration checks). Okta's custom admin
  roles have no permission for the profile schema, and the Read-only
  Administrator gets HTTP 403. This role can also write in Okta; Muster only
  reads, and every call it makes is a GET.
- **Admin roles** (`/api/v1/iam/assignees/users`): Organization Administrator
  gets HTTP 403; only a Super Administrator can read them. Without it, the risk
  "Admin roles not read" names the error, and Okta admins are not checked.

## Group Push per tool (Okta)

- The Okta connection drawer has a section "Group Push: which Okta app
  pushes to each tool": one line per tool a baseline grants (connected or
  not), with a Select of Okta's active apps (Group Push apps first, the
  proposal marked) and one Save. It replaces the free-text
  `okta_push_apps` field; the saved value is the same `tool=id` list.
- The save runs the test read, which reads each chosen app and says per
  tool whether it is active and has Group Push on.
- The GCP group path is checked in Okta's Google app (it reads a Google
  group that Okta pushes).
- For plugin authors: `PluginSpec.mapping` (a `MappingSpec`) declares such a
  per-tool setting; `GET /connectors/{id}/mapping` gives the tools, the
  current choice, the choices and the proposals. The core names no vendor.

## Workspace changes from Cloud Logging

Why: the Reports API needs domain-wide delegation to a user. A person who
leaves takes that access with them, and a dedicated account costs a seat.
Cloud Logging needs neither.

Setup, once:

1. In the Google Admin console: Account settings > Legal and compliance >
   Sharing options > Google Cloud Platform sharing options: **Enabled**.
   Google offers this on every Workspace edition and on Cloud Identity.
2. Give the product's service account `roles/logging.viewer` on the
   organization (the GCP connector already asks for it).
3. Set `MUSTER_GOOGLE_ORGANIZATION` to the organization id (digits, or
   `organizations/<id>`).

How: one `entries:list` read (a POST that changes nothing) on
`organizations/<id>` per pass, filter `protoPayload.serviceName="admin.googleapis.com"`
and the time window, scope `logging.read`. The entries carry the same event
names, parameters and ids as the Reports API, so switching sources does not
duplicate events.

Cost: none expected. The events are Admin Activity audit logs, kept in the
organization's `_Required` bucket (400 days); reads have a quota (60 a minute
per project), not a fee. No Pub/Sub, sink or bucket is created.

Limits: only events after sharing is on. Google publishes no delay (4 seconds
in our test tenant). If sharing is turned off the reads return nothing; the
connector test cannot tell that from a quiet month, so with no event in 30
days it says to check the setting.

**Risk: `roles/logging.viewer` on the organization.** It lets the product read
every Admin Activity audit log of the organization: every admin change in
every Google Cloud project and folder and on the organization (who, from which
IP address, what changed), and every Workspace admin event once sharing is on.
It does not give Data Access logs (`roles/logging.privateLogViewer`) and it
cannot change anything. It also shows the logging setup (sinks, metrics,
buckets). If that is too wide:

- a custom role with only `logging.logEntries.list` and `logging.logs.list`
  removes the logging setup reads (still all Admin Activity logs);
- a sink of only `admin.googleapis.com` events to a log bucket with a log
  view, and `roles/logging.viewAccessor` on that view, limits the product to
  Workspace admin events. A user-defined bucket is billed past its free
  allowance, so this is not the default.

An event relates to a grant when it touched the grant's group (for membership
events, only when it was also about this person) or the person alone. It is a
**likely cause** when it happened up to 6 hours before (or 10 minutes after) the
start of the grant's current problem, taken from history and the finding. The
grant drawer lists **What changed** for 30 days with the full event on request;
root causes carry it too. Likely means correlation, not proof.

## Slack capability check

Read-only, no writes to Slack, and no email addresses in the output:

```bash
export MUSTER_SLACK_TOKEN=xoxb-...      # Windows: $env:MUSTER_SLACK_TOKEN='xoxb-...'
python scripts/slack-check.py --group sales-emea
```

It prints the workspace, the scopes Slack actually granted, member counts, and the
user groups visible to the bot. Add `--email person@example.com` to check that a
person resolves to a seat, and with `--group` whether they are a member of that
workspace user group.

## Validate against a real tenant

Read-only. Builds each connector from the environment (or `.env`), runs every
read the product makes, and checks that the response fields our code parses
are really there (mocks can hold fields a vendor never sends):

```bash
python -m muster.validate slack okta workspace gcp --out reports
```

It writes `reports/validation-<connector>-<time>.md` and `.json`: checks,
field presence and timings only, never names, emails, ids or tokens. Exit
code 1 when a required field is missing or a read fails.
