# METADATA
# title: Storage HMAC keys older than rotation limit or owned by leavers
# description: An active Google Cloud Storage HMAC key is older than the rotation limit or belongs to an
#   inactive or departed user. HMAC keys are long-lived static credentials that do not appear in service
#   account key listings.
# custom:
#   id: gcp_hmac_key_leaver_or_aged
#   kind: type
#   short: Aged or leaver GCS HMAC key
#   severity: high
#   step: app_state
#   updated: '2026-11-29'
#   fix:
#   - Deactivate and delete the unused or aged HMAC key in Cloud Storage settings, and migrate workloads
#     to short-lived credentials.
package muster.checks.gcp_hmac_key_leaver_or_aged

import rego.v1

_is_active_email(email) if {
	some a in input.active_emails
	a == email
}

_is_aged(k) if {
	k.age_days != null
	k.age_days > input.max_credential_age_days
}

_owner_left(k) if {
	k.sa_email != ""
	not endswith(k.sa_email, ".gserviceaccount.com")
	count(input.active_emails) > 0
	not _is_active_email(k.sa_email)
}

_reason_age(k) := [concat("", [format_int(k.age_days, 10), "d old (> ", format_int(input.max_credential_age_days, 10), "d)"])] if {
	_is_aged(k)
} else := []

_reason_owner(k) := ["owner is inactive or departed in IdP"] if {
	_owner_left(k)
} else := []

_subject_id(k) := k.sa_email if {
	k.sa_email != ""
} else := k.access_id

deny contains finding if {
	some k in input.hmac_keys
	upper(k.state) == "ACTIVE"
	reasons := array.concat(_reason_age(k), _reason_owner(k))
	count(reasons) > 0
	finding := {
		"app": "gcp",
		"subject": concat("", [_subject_id(k), " · ", k.project]),
		"severity": "high",
		"step_kind": "app_state",
		"item": concat("", ["active GCS HMAC key ", k.access_id, " (", concat("; ", reasons), ")"]),
		"raw": k.raw,
	}
}
