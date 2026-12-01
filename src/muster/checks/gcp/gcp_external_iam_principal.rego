# METADATA
# title: External-domain principals in Google Cloud IAM
# description: An IAM policy binding on a Google Cloud organization, folder, or project includes a user,
#   group, or service account outside the organization's domain. External principals sit outside the identity
#   provider and are not removed when employees leave.
# custom:
#   id: gcp_external_iam_principal
#   kind: type
#   short: External IAM principal
#   severity: high
#   step: app_state
#   updated: '2026-11-28'
#   fix:
#   - Remove the external principal from the IAM policy binding, or move access into an approved internal
#     group.
#   - If external access is required for a partner, accept the row with a waiver (an owner, a reason, and
#     an end date).
package muster.checks.gcp_external_iam_principal

import rego.v1

_has_external_prefix(member) if {
	startswith(member, "user:")
}

_has_external_prefix(member) if {
	startswith(member, "group:")
}

_has_external_prefix(member) if {
	startswith(member, "serviceAccount:")
}

_is_google_managed_sa(p_domain) if {
	startswith(p_domain, "gcp-sa-")
	endswith(p_domain, ".iam.gserviceaccount.com")
}

_is_org_project_sa(p_domain, org_projects) if {
	suffix := ".iam.gserviceaccount.com"
	endswith(p_domain, suffix)
	prefix := substring(p_domain, 0, count(p_domain) - count(suffix))
	segs := split(prefix, ".")
	sa_proj := segs[count(segs) - 1]
	some p in org_projects
	p == sa_proj
}

_is_external_iam_member(member, domain, org_projects) if {
	_has_external_prefix(member)
	colon := indexof(member, ":")
	colon >= 0
	principal := trim_space(lower(substring(member, colon + 1, -1)))
	at := indexof(principal, "@")
	at >= 0
	p_domain := substring(principal, at + 1, -1)
	p_domain != ""
	p_domain != domain
	not endswith(p_domain, concat("", [".", domain]))
	p_domain != "cloudservices.gserviceaccount.com"
	not _is_google_managed_sa(p_domain)
	not _is_org_project_sa(p_domain, org_projects)
}

deny contains finding if {
	input.workspace_domain != ""
	some b in input.iam_bindings
	not b.early_handled
	_is_external_iam_member(b.member, input.workspace_domain, input.org_projects)
	finding := {
		"app": "gcp",
		"subject": concat("", [b.member, " · ", b.role, " on ", b.scope]),
		"severity": "high",
		"step_kind": "app_state",
		"item": concat("", ["external principal outside ", input.workspace_domain, " with ", b.role, " on ", b.scope, b.cond_suffix]),
		"raw": b.raw,
	}
}
