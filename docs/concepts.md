# How Muster works

Muster compares the access you declare in YAML (`specs/acme.yaml`) against the real state of your identity provider and apps. For setup and running the app, see the [README](../README.md).

## The access chain

Every baseline grant is evaluated as a chain:

```
HR attribute → IdP profile → rule → IdP group → push / provisioning → app state
```

Each grant evaluates to `conformant` (**Passing**), `drifted` (**Failing**), or `unverifiable` (**Not provable**), with an SLA phase (`transient` inside the SLA window, `stuck` past it) and a root-cause region (`systemic`, `config`, or `out-of-band`).

Findings are durable: each open issue keeps its identity and `first_seen` timestamp across syncs, so age and SLA status survive restarts. When a problem is fixed, the finding closes; if it returns later, a fresh clock starts.

## Access vs. risks

- **Access (grants):** Access explicitly declared by a baseline. Only baseline grants count toward overall health, chain percentages, and proof strength.
- **Risks:** Unexplained group members, unmanaged accounts, configuration issues, and stale integration reads. A finding points to either a grant or a risk, never both.

## Lifecycles

Muster tracks three lifecycles separately so joiner, mover, and leaver counts never mix:

| Lifecycle | What Muster checks | Key settings & APIs |
| --- | --- | --- |
| **Active** | Expected baseline access arrives end-to-end. | `sla_minutes`, `GET /api/v1/grants`, `GET /api/v1/finding-groups` |
| **Movers** | Access from a baseline a user no longer matches is removed (`stale_access`), unless another current baseline still grants it. Includes **Add to baseline** with a full dry-run diff. | `mover_overlap_minutes`, `MUSTER_MOVER_WATCH_DAYS` (default `30`), `GET /api/v1/movers` |
| **Leavers** | Every stored grant is gone after a user leaves (`retained_access`), plus un-baselined app accounts (`no-baseline`). | `leaver_sla_minutes`, `MUSTER_LEAVER_WATCH_DAYS` (default `30`), `GET /api/v1/leavers` |

## SLAs

| Phase | Meaning | Default SLA |
| --- | --- | --- |
| `transient` | Inside the SLA window (`age < sla_minutes`). | `60` min (`sla_minutes`) |
| `stuck` | Past the SLA window (`age >= sla_minutes`). | `mover_overlap_minutes` / `leaver_sla_minutes` override |
| `no_sla` | Risks and configuration checks (no SLA clock). | — |

## Proof strength and coverage gaps

Conformance says whether access looks right; **Proof strength** (**Reports**) says how strongly you can prove it:

| Verification level | What it proves |
| --- | --- |
| `verified_at_app` | Confirmed directly in the downstream app (or via expanded group membership + IAM binding). |
| `app_presence` | Account exists and is active downstream, without proof of group membership. |
| `config_and_logs` | Proven through IAM bindings, federation setup, or admin logs rather than direct app membership. |
| `idp_signals_only` | Proven only from identity provider state and push status. |
| `unverifiable` | Cannot be verified yet (for example, a plan limit or missing read). |

When a read requires a higher tool plan tier or an optional token, Muster records a **coverage gap** in **Reports** instead of raising a false finding. Missing API scopes that you can grant stay findings.

## Change-only history and tool outages

Muster stores grant history per **state change**, not per sync:

| Concept | Behavior |
| --- | --- |
| **Periods** | Unchanged syncs extend the current period (`confirmations` count, `last_seen`). Only changes in result, phase, verification, or step status open a new period. |
| **Exact responses** | Each step keeps up to 16 KB of scrubbed API JSON so you can inspect the raw evidence without noisy history diffs. |
| **Change correlation** | Reads directory and app audit logs to highlight a **Likely cause** (6 h before to 10 min after a break starts). |
| **Tool outages** | Polls connected tools' public status feeds sparsely (at most every `MUSTER_STATUS_MIN_INTERVAL_SECONDS`, default `300`s, and only for failing chains). Outages annotate affected periods as `outage` or `partial` without hiding findings. |
| **Retention** | `MUSTER_HISTORY_RETENTION_DAYS` (`0` = keep forever). |
| **Synthetic history** | `MUSTER_SYNTHETIC_HISTORY=true` backfills labelled demo history on startup for `demo_data`. |

For integration setup, see [integrations.md](integrations.md). For the full test catalog, see [tests.md](tests.md).
