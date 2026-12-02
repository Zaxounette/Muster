# Muster Repository Rules for AI Agents

These rules apply mandatorily to every agent, subagent, and swarm worker operating in this repository.

## 1. Core Security & Tier Invariants
- **Read-only Core:** Muster Core is strictly read-only against customer tools (zero write scopes, zero mutation calls against external vendor APIs).
- **Clean Core / Commercial Boundary:** Core never imports commercial modules directly; all commercial extensions register strictly through `frontend/src/extensions.ts` slots and Python entry points.

## 2. Domain & Test Model Invariants
- **Two user lifecycles only (`Active` and `Leaver`):** Directories only report users as `Active` or `Inactive` (`Leaver`). Never expose `Mover` or `Config` as a user lifecycle in the UI (role-change revocations fold into `Active`, and `/ui/tests` `Lifecycle` filter presents `All | Active | Leavers`).
- **Baseline-agnostic & lifecycle-agnostic tests:** Tests represent one integration and verification target across **all** baselines and both user lifecycles (`Active`, `Leaver`). Never lock a test header, title, or summary to a single `baseline_id`, single group, or single lifecycle. Never fan a single tenant/resource `ConfigIssue` out onto unrelated baseline users.
- **Per-tool & per-test minimum SLA floors:** Effective SLAs respect `max(policy_lifecycle_sla, tool_or_step_floor)` (`0m` immediate breach for risk/posture checks). Any integration with `Pending` (`transient`) items re-polls on the `5m` fast pass and flips to `Passing` immediately upon conformant read without waiting for the SLA window to end.
- **Audit vs. Triage SLA Rule (Principle 16):** Live triage views (`Home`, `/ui/tests`, `Test Detail` header, `Evaluated users`) show overdue duration (`Failing for 5h 2m`), whereas 30-day compliance `History` and audit exports show `SLA met` / `SLA missed` / `Unmonitored` only, with zero provisioning durations.

## 3. Mandatory Design Governance (Local-Only Gate)
- Before creating or modifying any file under `frontend/`, read `frontend/AGENTS.md` and `.agents/skills/ui-blueprint/SKILL.md`.
- **CI/CD Cost Guard:** Keep design, lint, and visual verification **local-only**. Do **not** add new GitHub Actions workflows or expand CI matrices without explicit user approval.
- Run local gates before finishing any frontend change:
  - `node .agents/hooks/check-design.mjs`
  - `node frontend/scripts/check-css.mjs`
  - `npm --prefix frontend run typecheck`
- Note: `.agents/hooks.json` enforces these checks automatically via a local `Stop` hook whenever `frontend/` files are modified.
