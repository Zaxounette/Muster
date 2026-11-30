# What Muster tests

Every check that Muster runs, what it reads and what it reports. Check words live in YAML catalogs, not in code. For the concepts, see [concepts.md](concepts.md).

## The check catalog

A finding type is data. `src/muster/finding_types.yaml` holds the
types any vendor can have, in words with no vendor name; a connector ships
its own file for the types only its vendor has
(`connectors/okta_types.yaml`). One schema:

```yaml
types:
  group_external_members:
    title: Baseline groups with external members
    description: >-
      Accounts from outside the organization are members of a group ...
    fix:
      - Remove each external account from its group.
    severity: medium      # the default; an item can be more or less severe
    step: app_state       # rule | idp_profile | idp_group | push | app_state
```

A plugin declares the ids it reports (`PluginSpec.finding_types`) and its file
(`finding_catalog`). Its issues carry an id, the affected item and its
specifics, never words. The server does not start when a type is defined
twice, a declared type is not defined, or a type lacks a field; an issue with
an undeclared type is logged and dropped. `GET /api/v1/finding-types` lists
every type with its words, default severity, where it is defined and which
connectors use it (derived from the declarations).

Every type has `updated`, the date its words last changed (required). The core
file also holds the access finding kinds (`kinds:`, for example "Access after
the exit"): their severity is computed for each finding, so they have no
default. Each type and kind has its own page, Settings › Checks ›
the type (`/ui/settings/checks/<id>`; API
`GET /api/v1/finding-types/{id}`): the description, the recommended fix, the
default severity, where it sits in the chain, where it is defined,
who reports it, when its words last changed, and the open findings and root
causes now.

## Turning checks on and off (Settings › Checks)

- One card per group: **Rules and groups**, **People and accounts**, **Apps
  and keys** and **IdP limits** (with the IdP's name), then **Access** (the
  access kinds, always on). A catalog entry may set `group: rules | people |
  apps | limits`; else its step decides.
- One line per check: an on/off switch, the title (its page has the
  details), and who reports it.
- Off: the next check does not report it and its open issues close.
  `PUT /finding-types/{id}/enabled` (`settings:write`, audited as `check.off`
  and `check.on`); `GET /finding-types` returns `groups` and `enabled`.
  Migration `c9e5a1b37d64` adds `check_settings`.
- The demo plugin's label is "Demo data".

## Who reports a check

- The core reports 8 checks itself (unexplained members, admins, two accounts
  for one email, same-name users, placeholder emails, email mismatch, extra
  app members, unused access); each says so. Before, 7 of them read "Nothing
  installed reports it".
- Settings › Checks hides a check that neither the core nor an
  installed plugin can report, and says how many it hides, with "Show them".
  `GET /finding-types?all=true` lists them; `hidden` gives the count. A
  hidden check's page still opens by its URL. With the built-in plugins,
  none is hidden.

## Silent configuration failures

Two checks on each full pass, for failures that the vendor documents but does
not alert on. Neither ever fails a pass.

- **Members that no baseline expects** (core, every directory plugin): a
  person in an IdP group that a baseline grants, whom no baseline expects,
  is a finding of the kind `unexplained_member` (medium). A rule that stops
  keeps the members it added; a manual add is outside every rule.
- **Directory configuration** (optional plugin contract
  `ConfigAudit.config_issues(context)`): the context gives the attributes the
  baselines read and the groups they grant; the plugin returns issues with
  a code, a subject, what is wrong, the actions, a severity, the people it
  affects and the exact vendor response. Each becomes a `directory_config`
  finding. Each part of a plugin's check reads on its own: when a
  part's read fails (after the retries, see connectors.md), the plugin names
  it in `config_unread()` (`ConfigUnread`: the part, the request with the
  vendor's status and error, and the finding types it reports). The core keeps
  the last findings of those types open (not judged this pass), the other
  parts update as usual, and a core risk `config_not_read` ("Configuration not
  read") shows the part and the error until a full pass reads it again. A
  plugin whose whole check raises keeps all its findings open the same way.
  Okta's parts: group rules (the user-type check needs them too), user types,
  profile mappings, HR imports (System Log), app provisioning.
  - **Okta**: a custom user type that lacks attributes that rules or
    baselines read (Okta reads them as null, so those people never match;
    high); a rule in INVALID state (high); a profile mapping with
    `isMemberOfGroup` or `isMemberOfGroupName`, which Okta does not update
    on a membership change (medium); a rule that reads membership of a group
    another rule fills, near 2,000 rules, or near 100 target groups (low).
    Reads `/api/v1/meta/types/user` and each type's schema,
    `/api/v1/groups/rules`, `/api/v1/mappings` and each mapping.

  - **Google Workspace**: on each Google group that a baseline
    grants (Workspace grants, and GCP grants on the group path), members
    whose email domain is not one of the customer's domains (read-only,
    the scopes it already has); high when the group carries a GCP binding.
    Opt-in with `MUSTER_GOOGLE_GROUP_SETTINGS=true` and the scope
    `apps.groups.settings`: who can join (anyone, or anyone in the domain,
    without approval) and whether external members are allowed on a group
    with a GCP binding. Google gives no read-only variant of that scope: it
    can also change group settings; the connector only reads with it.

These findings are **finding types**: one root cause per type, with
a title, a description and fix steps in general words (no account, group or
rule names), and one row per affected item (an account, a person, a group, a
rule, a mapping) that shows what is specific to it. Each row is its own
finding, so acknowledge and mute work per item. They have no
SLA, are not grants (Coverage and the chain table leave them out), and their
fix steps are the type's own actions. A plugin keeps its types' words in its
catalog, not in code: see "The check catalog".

## HR import health

A stopped HR import freezes old data in every grant, so the Okta plugin
checks the import on each full pass (read-only; all words in
`connectors/okta_types.yaml`):

- **Imports**, from the System Log events `system.import.start`,
  `system.import.complete` and `system.import.roadblock` of the last 7 days,
  one row per app that imports: stopped by an import safeguard
  (`import_safeguard_stop`, high), failed (`import_failed`, high), or no
  successful import for 48 hours or an import that ran more than 6 hours
  (`import_stale`, medium). An app with no import events in 7 days is not
  checked. Without System Log access, this check is skipped and the others
  run.
- **End dates**, from the profile attribute in the plugin setting
  `okta_termination_attribute` (default `terminationDate`; a date or a date
  and time) and Okta's `timezone` attribute (UTC when empty). A date ends at
  the end of that day in the person's time zone. One row per person: still
  active more than 4 hours after the end (`active_after_termination`, high),
  or deactivated more than 4 hours after it (`termination_lag`, medium; the
  usual cause is an import that deactivates on UTC time).

## Identity join health

The people directory joins each app account to an IdP person by email. On
each full pass the core checks those joins (`identity.py`, vendor-neutral;
rows from plugin id `directory`, no SLA):

- `email_mismatch` (medium): an active app account with an email no IdP user
  has, whose name matches exactly one active IdP person (an email change
  that did not reach the app). It replaces `unmanaged_account` for that
  account.
- `duplicate_app_accounts` (medium): two or more active accounts in one app
  with the same email, letter case ignored.
- `duplicate_people` (low): two or more active IdP people with the same name
  (often a rehire with the old account still active).
- `placeholder_email` (medium): an active IdP person with a placeholder email
  (`noemail@`, `tbd@`, `example.com`, `.invalid`, ...).

Names compare with case, accents and spaces ignored.

## Admin roles

Access rules cannot give admin roles, so every admin is outside the
baselines. Plugins mark privileged accounts (`Person.privilege`,
`Account.privilege`, stored as `directory_accounts.privilege`):

- Okta: `GET /api/v1/iam/assignees/users`, then the roles of at most 50 of
  them (`/api/v1/users/{id}/roles`). Not readable (401, 403, 404): an
  `admin_role_not_read` row (medium) with Okta's status and error, never an
  empty "no admins".
- Google Workspace: reads `GET /customer/{customer}/roles` and
  `GET /customer/{customer}/roleassignments` (with
  `admin.directory.rolemanagement.readonly`) to include custom roles and show
  whether each admin role was given directly (`high` severity when
  `google_group_admin_roles` is enabled, `low` when the edition does not
  support group-based assignment) or through a group (`medium`), along with
  the `ASSIGN_ROLE` actor when present in the audit log. When the scope is
  missing (401/403/404), `privilege_unread()` reports `admin_role_not_read`
  and directory `isAdmin`/`isDelegatedAdmin` flags remain the fallback.
- Slack: `is_primary_owner`, `is_owner`, `is_admin`.

A plugin that reads admin roles and can fail says so with the optional
`PrivilegeRead.privilege_unread()`; the core turns a reason into the
`admin_role_not_read` row.

The core makes one `admin_role` row (medium) per active admin account.

## Slack apps that a person who left added

With the optional setting `slack_admin_token` (a workspace admin's user
token with the `admin` scope; write-only, encrypted like every secret), the
Slack plugin reads `team.integrationLogs` (at most 10 pages of 100). An app
or integration whose last change is on (added, enabled) and whose adder has
a deactivated Slack account is a row of `app_owner_left` (medium,
`connectors/slack_types.yaml`). Without the token the check does not run and
**Test the connection** shows it as skipped. The bot token is never used for
the log, and the admin token is used for nothing else.

Already covered elsewhere: a deactivated member turned into a guest is an
active account of a leaver (`retained_access` in the leaver window,
`unmanaged_account` after it). Not covered: members left after an IdP group
is deleted on Enterprise Grid (a premium plan).

## GCP keys that people who left made

For each `projects/<id>` scope the baselines use (at most 10), the GCP plugin
lists user-managed service account keys (not disabled) and API keys, and
finds who made each one in the Admin Activity audit log
(`CreateServiceAccountKey`, `ApiKeys.CreateKey`; always on, kept 400 days).
A key whose maker is a user who is not an active IdP person is a row:
`sa_key_creator_left` (high) or `api_key_creator_left` (medium), in
`connectors/gcp_types.yaml`. The API key string is never stored. Roles for
the plugin's service account: `roles/iam.securityReviewer`,
`roles/logging.viewer`, `roles/serviceusage.apiKeysViewer`; a missing role
skips only that read. Without an IdP read the check does not run.

## Direct user bindings in Google Cloud

When `MUSTER_GOOGLE_ORGANIZATION` is set, the GCP plugin scans the organization's
IAM allow-policies with Cloud Asset Inventory (`searchAllIamPolicies`) for
direct `user:` bindings across organizations, folders, and projects
(`direct_user_bindings` in `connectors/gcp_types.yaml`). Non-conditional
bindings on baseline targets stay with `extra_app_member` so one binding
never produces two rows. Conditional bindings are shown with their condition
text; service accounts and `principal://` workforce identities are excluded.
Roles holding sensitive IAM or impersonation permissions (listed in
`gcp_types.yaml`) are `high` severity; others are `medium`. `SetIamPolicy`
Admin Activity events add the actor when inside the 400-day retention window.
Missing `cloudasset.assets.searchAllIamPolicies` (`roles/cloudasset.viewer`)
is reported in `config_unread` (`config_not_read`), not as a finding.

## Google groups: who can add members and change attribution

When `MUSTER_GOOGLE_GROUP_SETTINGS=true`, `WorkspaceConnector.config_issues`
checks `whoCanModerateMembers` and `whoCanAdd` on baseline and GCP-bound
groups and reports `group_who_can_add` (`high` when the group has a GCP
binding, `medium` otherwise) if owners or members can add people outside the
identity provider push. `WorkspaceConnector.changes` also reads the Workspace
`groups_enterprise` activity report (ignoring 400/403 if unavailable on the
plan) and `member_add_attribution` classifies `ADD_GROUP_MEMBER` /
`add_member` events (including nested groups) against `MUSTER_GOOGLE_OKTA_API_ADMIN`
to attach non-verdict `Added by` evidence (`usage_not_observed` when outside
the retention window).

## App accounts that the identity provider did not provision

When the identity provider plugin implements `AppAssignmentSource` (Okta reads
`GET /api/v1/apps/{appId}/users` for the app discovered by `_push_app_ids`),
`identity.unprovisioned_issues` compares active app accounts against active
identity provider users. An active app account whose user is active in the
identity provider but has no app assignment is reported as
`unprovisioned_account` (`medium`, in `finding_types.yaml`). An account that
is assigned in the identity provider with a non-`PROVISIONED` status (such as
`STAGED`) sets `proof_limit="app_user_not_provisioned"` instead of a finding;
accounts unknown to the identity provider remain `unmanaged_account` without a
duplicate row; and HTTP 401/403 reading Okta app users sets
`proof_limit="missing_scope"` with no finding.

## Who created each Workspace account

For each `unmanaged_account` and `unprovisioned_account` in Workspace,
`WorkspaceConnector.user_create_attribution` looks up the `CREATE_USER` admin
event (180 days in Reports API, 400 days in Cloud Logging) and compares the
actor against `MUSTER_GOOGLE_OKTA_API_ADMIN`:
- Created by a person: shown as `"Created by <actor> · <time>"` with the exact
  event JSON and elevated to `high` severity.
- Created by the Okta API admin: shown as `"Created by Okta · <time>"` at
  `medium` severity.
- Outside the retention window or unreadable audit log: attaches a non-verdict
  `Created by` evidence step with `usage_not_observed` or `missing_scope`.

## Apps where Okta does not deactivate users

For each active Okta app that Okta's Application Features API supports
(Google Workspace, Microsoft 365, Slack, Zoom, Zscaler, Okta org-to-org; at
most 20), the Okta plugin reads `GET /api/v1/apps/{id}/features`. When
`USER_PROVISIONING` is on and `update.lifecycleDeactivate` is not, the app is
a row of `app_deactivation_off` (high): Okta creates users there but leaves
the accounts of leavers active (in Google Workspace: not suspended). Not
read: Google's license and admin-role removal options (not in the API).

## The rule is the one that fills the group

The Rule step and the "rule is not active" hint on unexplained members ask
the directory for the rule of the target group: `rule_status(baseline_id,
group)`. Okta reads the group rules once a minute and takes the rules whose
`actions.assignUserToGroups.groupIds` holds the group's id; when several
rules fill the group, it is active if one of them is. With no such rule it
falls back to a rule named like the baseline id. A directory plugin written
before this takes the baseline id only and still works.

## A push app for each app

The Push step asks the directory for the push mapping of the target's group
and app: `push_mapping(group, app)`. Okta finds the Okta app that pushes to
it, in this order: the optional setting `okta_push_apps`
(`workspace=0oa1,slack=0oa2`); else the active Okta apps of that kind
(`google` for Google Workspace, `slack` for Slack), each tried for a mapping
of the group; else `okta_push_app_id`, as before. The list call filters by
`sourceGroupId` (and the result is filtered again), so another group's
mapping is never read. Okta's statuses: `ACTIVE` is ok; `ERROR` is drift with
Okta's error summary; `INACTIVE` is drift (Okta does not push the group).

## Extra members on the app side

On each full pass, the core asks each app plugin that can list them who
holds each baseline target on the app side (`app_members(target)`): Google
Workspace group members, Slack user-group members (usergroup path), and GCP
`user:` members bound directly to the target role (unconditional bindings).
A person there whom no baseline expects for that target, who is not in the
IdP group (those are unexplained members), and who is not a leaver (the exit
checks own those) is a row of `extra_app_member` (medium): access added in
the app, past the identity provider. A read error skips that target.

## Workforce Identity Federation principals

A federation grant can name its pool: `pool` (the Workforce Identity pool
id) and `principal_group` (the group value that the pool maps from the IdP;
the default is the group name). The federation step then matches
`principalSet://iam.googleapis.com/locations/global/workforcePools/<pool>/group/<group>`
in the role's bindings. Without `pool`, that group in any pool counts; a
plain `group:<email>` binding still counts, as before. A conditional binding
is not proof (as on the group path). The fields are in the baselines editor
(More fields) and the spec diff.

## No step says "ok" without a read

- The first step is **Profile attributes**: it reads the identity provider's
  profile attributes, not the HR system. HR import health is its own check.
- The GCP **Federation session** step on a joiner's federation grant is
  "not read" (`federation_session`, status unknown): nothing observes the
  token exchange. Like the evidence step, it never decides a verdict; the
  IAM binding does. The leaver's federation step stays as it was: it rests
  on the directory status, which is read.
- One list of non-verdict steps (`NON_VERDICT_KINDS`) for the pass, the grant
  drawer and the synthetic history.

## Push failures for single people

A group push can look healthy while Okta skips or fails single people. The
Okta plugin classifies these System Log events as `push_failed_person` (or
`push_succeeded_person`): `app.user_management.grouppush.mapping.okta.users.ignored`
(Okta skipped the user: most often not assigned to the app, or not
provisioned there yet), and `application.provision.user.push`, `.sync` and
`.push_profile` by outcome. Per person (and group, when the event names one),
the latest signal in 24 hours wins; a success clears an earlier failure. A
grant of that person that already fails after the push gets the push step
marked as failed with Okta's message and reason, so the push is the root
cause. A grant that looks fine is never flagged, and a group failure wins
over a person failure.

## The rule exclusion trap

When an admin removes a person by hand from a group that a rule fills, Okta
puts them on the rule's exclusion list (`conditions.people.users.exclude`)
and the rule never adds them back. The Okta rule audit reads that list for
rules that fill a baseline group: each active person on it is a
`rule_excluded_person` row (medium), and a rule with 90 or more of the 100
allowed exclusions is a `rule_exclusion_limit` row (low). No new API call:
the rule list is read already. Leavers are left out (the exit checks own
them).

## Polling change feed and rechecks

A change-log plugin can offer `poll(cursor, since) -> (events, cursor)`.
The Okta plugin uses Okta's polling form: `since` with no `until`, ascending
order, then the `next` link Okta returns (also on an empty page), which is
kept as the cursor. It follows only System Log links of its own org, reads
at most 20 pages each poll, and starts again from the latest event time when
Okta refuses an old cursor. The watermark holds `{"at": time, "next": cursor}`.

A change can take minutes to reach the app, so the grants that a change
touched are checked again 5, 15 and 60 minutes after it: a tier pass adds
their apps to its own. A change that arrives late is due at once. The hourly
full pass stays the backstop.

## Usage signals

A step "Last use" shows when the person last used the access. It never
changes the result of a grant.

- Source in this version: the Google account's last sign-in
  (`lastLoginTime` on the Directory API user record, already read; no new
  scope). Workspace grants use it; GCP grants on the group path use it too,
  with the note that it is the account sign-in, not the use of the role.
  Federation grants have no Google account, so no step yet.
- Unused: last use, or the account's creation when the person never signed
  in, at least `MUSTER_USAGE_DAYS` (default 90) days ago. The step is a warning
  and the grant also gets a finding "Access that is not used" (low).

## Nested groups on the Workspace path

A Google group can hold other groups. The Workspace checks walk them: the
direct members (`members.list`), then each member of type GROUP the same
way, up to 10 levels, never reading a group twice on one path.

- A person in the group only through nested groups is ok, with the path
  ("member through eng-platform") and a note: the access depends on the
  nested group staying in the group, which the identity provider does not
  see.
- Extra members are people, never groups, with the same "through"
  path. A leaver still in through a nested group is "still listed through".
- One read per nested group. A member of type CUSTOMER (every user of the
  account) is not expanded.

## The federation setup

On the federation path, the step "Federation setup" reads what Google holds
behind the binding: the workforce pool and its providers
(`workforcePools.providers.list`, in `roles/iam.securityReviewer`). The pool
is the grant's `pool`, else the pool named in the binding.

- Drift: the pool does not exist, is disabled or deleted, has no active
  provider, or no active provider maps `google.groups` (then tokens carry no
  groups and a group binding never matches).
- Notes on an ok step: another active provider does not map groups;
  `google.groups` comes from an expression (check that it keeps the group
  name); a provider has an attribute condition (a person it excludes cannot
  sign in).
- The group name must match exactly; a binding that differs only in case is
  flagged as a warning.
- More than 400 groups in the IdP: an evidence warning. Google refuses a
  sign-in with more than 400 groups in the token, unless the IdP sends fewer.
  The count comes from the directory (Okta: one read per person, kept 10
  minutes).
- With `MUSTER_GOOGLE_ORGANIZATION` set, the pool state is read too, and a
  leaver's step says how long an earlier session lasts (the pool's session
  length).
- These reads use the `cloud-platform` scope (the IAM API refuses
  the read-only one); the IAM role keeps them read-only.
- Not read: STS Data Access logs (billed), and the IdP side of the token.

## Effective access on the Google-group path

Set `MUSTER_GCP_EFFECTIVE_ACCESS=true` (or turn on "Check effective access" in
the GCP connector) to ask Google's Policy Troubleshooter, for each person
on the group path, whether they hold the role on the project or folder.
Google expands the groups and reads the policies of the scope and of its
parent folders and organization, so it sees a role held through a parent
or a nested group.

- The check is at role level: Google lists the role bindings that include
  the person. It does not test the permissions inside the role, so deny
  policies are not checked. The call needs one permission as input (the
  scope's own `get` when the role has it); that permission does not
  decide.
- A binding of the role includes the person: an "Effective access" step
  that is ok, with where and through which member, and the grant is proven
  at the app. No binding includes the person: drift.
- A binding with a condition, a group Google cannot expand for the service
  account, a policy it cannot read, or a failed call: an evidence note
  only. It never makes a grant unverifiable.
- One call per grant. Google publishes no quota for this API, so the
  plugin makes at most 100 calls a minute.
- The service account needs `roles/iam.securityReviewer` (on the
  organization for parent policies), the groups read admin privilege, and
  the Policy Troubleshooter API turned on.
- Federation is not supported by Policy Troubleshooter; that path stays a
  configuration check.
