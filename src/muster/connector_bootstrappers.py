"""Zero-trust, customer-owned quick-setup bootstrappers for integrations (#52)."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

_SLACK_MANIFEST_YAML = """\
display_information:
  name: Muster (Read-Only)
  description: Read-only identity and access posture sync for Muster
features:
  bot_user:
    display_name: Muster
    always_online: false
oauth_config:
  scopes:
    bot:
      - users:read
      - users:read.email
      - usergroups:read
settings:
  org_deploy_enabled: false
  socket_mode_enabled: false
  token_rotation_enabled: false
"""

_GCP_BOOTSTRAP_SH = """\
#!/usr/bin/env bash
set -euo pipefail

export ORG_ID="YOUR_ORG_ID"
export PROJECT_ID="YOUR_PROJECT_ID"
SA_NAME="muster-readonly"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud iam service-accounts create "$SA_NAME" \\
  --project="$PROJECT_ID" \\
  --display-name="Muster Read-Only"

for role in \\
  roles/iam.securityReviewer \\
  roles/logging.viewer \\
  roles/serviceusage.apiKeysViewer \\
  roles/cloudasset.viewer \\
  roles/bigquery.metadataViewer; do
  gcloud organizations add-iam-policy-binding "$ORG_ID" \\
    --member="serviceAccount:${SA_EMAIL}" \\
    --role="$role"
done

gcloud iam service-accounts keys create muster-sa.json \\
  --iam-account="$SA_EMAIL" \\
  --project="$PROJECT_ID"
"""

_WORKSPACE_DWD_SCOPES = ",".join([
    "https://www.googleapis.com/auth/admin.directory.group.readonly",
    "https://www.googleapis.com/auth/admin.directory.user.readonly",
    "https://www.googleapis.com/auth/admin.directory.rolemanagement.readonly",
    "https://www.googleapis.com/auth/logging.read",
    "https://www.googleapis.com/auth/drive.metadata.readonly",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
])

_OKTA_TERRAFORM_HCL = """\
resource "okta_app_oauth" "muster_readonly" {
  label                      = "Muster (Read-Only)"
  type                       = "service"
  grant_types                = ["client_credentials"]
  token_endpoint_auth_method = "private_key_jwt"

  jwks {
    kid = "muster-key-1"
    kty = "RSA"
    e   = "AQAB"
    n   = var.muster_public_jwk_n
  }
}

resource "okta_app_oauth_api_scope" "muster_readonly_scopes" {
  app_id = okta_app_oauth.muster_readonly.id
  issuer = "https://${var.okta_org_name}.${var.okta_base_url}"
  scopes = [
    "okta.users.read",
    "okta.groups.read",
    "okta.apps.read",
    "okta.logs.read",
    "okta.roles.read",
    "okta.schemas.read",
    "okta.userTypes.read",
    "okta.profileMappings.read",
  ]
}

resource "okta_app_oauth_role_assignment" "muster_readonly_role" {
  client_id = okta_app_oauth.muster_readonly.client_id
  type      = "READ_ONLY_ADMIN"
}
"""


def bootstrap_for(plugin_id: str) -> dict[str, Any] | None:
    """Return zero-trust quick-setup metadata for ``plugin_id``, or ``None``."""
    if plugin_id == "slack":
        return {
            "title": "1-Click Slack App Manifest",
            "summary": "Create a read-only Slack bot app directly in your Slack workspace using a pre-filled manifest.",
            "estimated_time": "~1 min",
            "action_url": f"https://api.slack.com/apps?new_app=1&manifest_yaml={quote(_SLACK_MANIFEST_YAML)}",
            "action_label": "Create Slack App",
            "snippet": _SLACK_MANIFEST_YAML.strip(),
            "snippet_language": "yaml",
            "steps": [
                "Click Create Slack App and choose your workspace.",
                "Review the read-only bot scopes (users:read, users:read.email, usergroups:read) and click Install to Workspace.",
                "Copy the Bot User OAuth Token (xoxb-...) and paste it into Muster.",
            ],
            "notes": [
                "Optional: add MUSTER_SLACK_SCIM_TOKEN for IdP-synced SCIM groups on Business+ / Enterprise Grid.",
            ],
        }

    if plugin_id == "gcp":
        return {
            "title": "Read-Only Service Account Bootstrapper",
            "summary": "Run a 1-shot gcloud script in Cloud Shell to create a least-privilege read-only service account and key.",
            "estimated_time": "~2 min",
            "action_url": "https://shell.cloud.google.com/",
            "action_label": "Open Cloud Shell",
            "snippet": _GCP_BOOTSTRAP_SH.strip(),
            "snippet_language": "bash",
            "steps": [
                "Open Cloud Shell and set ORG_ID and PROJECT_ID in the script.",
                "Run the script to create muster-readonly with read-only IAM, Logging, Asset, API Keys, and BigQuery roles.",
                "Download muster-sa.json and select it in Muster's JSON key file picker.",
            ],
            "notes": [
                "All five roles are strictly read-only; Organization ID is auto-discovered from the key.",
            ],
        }

    if plugin_id == "workspace":
        return {
            "title": "Workspace Read-Only & Delegation Setup",
            "summary": "Grant a service account read-only Directory access, plus optional Domain-Wide Delegation for Gmail/Calendar.",
            "estimated_time": "~3 min",
            "action_url": "https://admin.google.com/ac/owl/domainwidedelegation",
            "action_label": "Open Domain-Wide Delegation",
            "snippet": _WORKSPACE_DWD_SCOPES,
            "snippet_language": "text",
            "steps": [
                "In Google Admin Console, assign a custom read-only admin role (Users, Groups, Org Units, Roles) to your service account.",
                "If auditing Gmail/Calendar delegation or Drive, add the service account Client ID in Domain-Wide Delegation with the comma-separated read-only scopes below.",
                "Upload the service account JSON key and enter your Workspace domain in Muster.",
            ],
            "notes": [
                "Core user/group directory reads work with a custom read-only admin role alone (no Domain-Wide Delegation required).",
            ],
        }

    if plugin_id == "okta":
        return {
            "title": "Okta OAuth 2.0 Service App (Terraform)",
            "summary": "Provision an Okta API Service App with private_key_jwt and strictly read-only *.read scopes.",
            "estimated_time": "~3 min",
            "action_url": None,
            "action_label": None,
            "snippet": _OKTA_TERRAFORM_HCL.strip(),
            "snippet_language": "hcl",
            "steps": [
                "Generate an RSA keypair (openssl genrsa -out muster-okta.pem 2048) and apply the Terraform snippet with the public JWK.",
                "Optionally grant Organization Administrator (for schemas/userTypes) or Super Administrator (for admin role assignees).",
                "Enter your Okta Org URL and Client ID, then choose muster-okta.pem in Muster's PEM file picker.",
            ],
            "notes": [
                "Alternatively, you can paste a read-only Okta API token (MUSTER_OKTA_TOKEN) directly.",
            ],
        }

    return None
