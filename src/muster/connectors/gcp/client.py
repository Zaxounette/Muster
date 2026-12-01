from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

import httpx

from ...textkeys import email_key, member_key
from ..base import ConnectorError
from ..google_auth import TokenProvider
from ..http import json_object, object_list, vendor_client

GCP_SCOPES = ["https://www.googleapis.com/auth/cloud-platform.read-only"]
CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"


class GcpConnector:
    """Reads IAM policy bindings. Never grants anything."""

    BASE = "https://cloudresourcemanager.googleapis.com/v1"
    BIGQUERY = "https://bigquery.googleapis.com/bigquery/v2"
    STORAGE = "https://storage.googleapis.com/storage/v1"
    COMPUTE = "https://compute.googleapis.com/compute/v1"

    def __init__(self, token: TokenProvider, client: httpx.Client | None = None) -> None:
        self._token = token
        # Read-only GCP endpoints (:getIamPolicy, entries:list, iam:troubleshoot) use POST.
        self._client = client or vendor_client("gcp", timeout=20, methods=frozenset({"GET", "HEAD", "POST"}))

    def project_bindings(self, scope: str) -> list[dict[str, Any]]:
        """scope is `projects/<id>` or `folders/<id>`; the v1 API takes it verbatim."""
        encoded_scope = "/".join(quote(part, safe="") for part in scope.split("/"))
        response = self._client.post(
            f"{self.BASE}/{encoded_scope}:getIamPolicy",
            headers={"Authorization": f"Bearer {self._token()}"},
            json={"options": {"requestedPolicyVersion": 3}},
        )
        response.raise_for_status()
        return object_list(json_object(response).get("bindings", []), "the IAM policy bindings")

    def bindings_for(self, scope: str, role: str) -> list[dict[str, Any]]:
        return [b for b in self.project_bindings(scope) if b.get("role") == role]

    def binding_members(self, scope: str, role: str) -> set[str]:
        return {
            member_key(member)
            for binding in self.bindings_for(scope, role)
            for member in binding.get("members", [])
        }

    # -- S9: keys and who made them (read-only) ---------------------------------

    IAM = "https://iam.googleapis.com/v1"
    APIKEYS = "https://apikeys.googleapis.com/v2"
    LOGGING = "https://logging.googleapis.com/v2"
    CLOUDASSET = "https://cloudasset.googleapis.com/v1"
    CREATE_METHODS = ("google.iam.admin.v1.CreateServiceAccountKey", "google.api.apikeys.v2.ApiKeys.CreateKey")
    LOG_DAYS = 400

    def _get_json(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        response = self._client.get(url, headers={"Authorization": f"Bearer {self._token()}"}, params=params)
        response.raise_for_status()
        return json_object(response)

    def _pages(self, url: str, field: str, params: dict[str, Any] | None = None, limit: int = 10) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        params = dict(params or {})
        for _ in range(limit):
            body = self._get_json(url, params)
            items.extend(body.get(field) or [])
            token = body.get("nextPageToken")
            if not token:
                break
            params["pageToken"] = token
        else:
            raise ConnectorError(f"GCP response for {field} exceeded {limit} pages")
        return items

    def service_account_keys(self, project: str) -> list[dict[str, Any]]:
        """User-managed keys that are not disabled, with their service account."""
        out = []
        proj = quote(project, safe="")
        for account in self._pages(f"{self.IAM}/projects/{proj}/serviceAccounts", "accounts", {"pageSize": 100}):
            email = account.get("email") or ""
            body = self._get_json(f"{self.IAM}/projects/{proj}/serviceAccounts/{quote(email, safe='@')}/keys",
                                  {"keyTypes": "USER_MANAGED"})
            for key in body.get("keys") or []:
                if not key.get("disabled") and str(key.get("keyType") or "USER_MANAGED").upper() == "USER_MANAGED":
                    out.append({**key, "serviceAccount": email})
        return out

    def service_accounts(self, project: str) -> list[dict[str, Any]]:
        """#259: Service accounts in a project."""
        proj = quote(project, safe="")
        return self._pages(f"{self.IAM}/projects/{proj}/serviceAccounts", "accounts", {"pageSize": 100})

    def service_account_iam_policy(self, project: str, email: str) -> list[dict[str, Any]]:
        """#259: Resource-level IAM bindings on a single service account (read-only getIamPolicy)."""
        proj = quote(project, safe="")
        response = self._client.post(
            f"{self.IAM}/projects/{proj}/serviceAccounts/{quote(email, safe='@')}:getIamPolicy",
            headers={"Authorization": f"Bearer {self._token()}"},
            json={"options": {"requestedPolicyVersion": 3}},
        )
        response.raise_for_status()
        return list(json_object(response).get("bindings") or [])

    def bigquery_datasets(self, project: str) -> list[dict[str, Any]]:
        """#259: BigQuery datasets in a project."""
        proj = quote(project, safe="")
        return self._pages(f"{self.BIGQUERY}/projects/{proj}/datasets", "datasets")

    def bigquery_dataset(self, project: str, dataset_id: str) -> dict[str, Any]:
        """#259: BigQuery dataset metadata including access[] ACL entries."""
        proj = quote(project, safe="")
        return self._get_json(f"{self.BIGQUERY}/projects/{proj}/datasets/{quote(dataset_id, safe='')}")

    def api_keys(self, project: str) -> list[dict[str, Any]]:
        return [k for k in self._pages(f"{self.APIKEYS}/projects/{quote(project, safe='')}/locations/global/keys", "keys")
                if not k.get("deleteTime")]

    def key_creators(self, project: str) -> dict[str, str]:
        """Key id (the last part of its name) → the email that made it, from Admin Activity logs."""
        since = (datetime.now(UTC) - timedelta(days=self.LOG_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        methods = " OR ".join(f'"{m}"' for m in self.CREATE_METHODS)
        escaped_project = project.replace("\\", "\\\\").replace('"', '\\"')
        body = {
            "resourceNames": [f"projects/{project}"],
            "filter": (f'logName="projects/{escaped_project}/logs/cloudaudit.googleapis.com%2Factivity" '
                       f"AND protoPayload.methodName=({methods}) AND timestamp>=\"{since}\""),
            "orderBy": "timestamp desc", "pageSize": 1000,
        }
        creators: dict[str, str] = {}
        for _ in range(3):
            response = self._client.post(f"{self.LOGGING}/entries:list",
                                         headers={"Authorization": f"Bearer {self._token()}"}, json=body)
            response.raise_for_status()
            page = response.json()
            for entry in page.get("entries") or []:
                payload = entry.get("protoPayload") or {}
                who = ((payload.get("authenticationInfo") or {}).get("principalEmail") or "").lower()
                result = payload.get("response") or {}
                names = (result.get("name"), (result.get("response") or {}).get("name"),
                         (result.get("response") or {}).get("uid"), result.get("uid"), payload.get("resourceName"))
                for name in names:
                    if who and isinstance(name, str) and name:
                        creators.setdefault(name.rstrip("/").rsplit("/", 1)[-1], who)
            if not page.get("nextPageToken"):
                break
            body["pageToken"] = page["nextPageToken"]
        return creators

    # -- C1: effective access (Policy Troubleshooter, read-only) -----------------

    TROUBLESHOOTER = "https://policytroubleshooter.googleapis.com/v3/iam:troubleshoot"

    def role_permissions(self, role: str) -> list[str]:
        """The permissions of a predefined (roles/x) or custom (projects/p/roles/x) role."""
        encoded_role = "/".join(quote(part, safe="") for part in role.split("/"))
        return list(self._get_json(f"{self.IAM}/{encoded_role}").get("includedPermissions") or [])

    def search_all_iam_policies(self, organization: str) -> list[dict[str, Any]]:
        """#57: every IAM allow-policy binding across the organization, folders, and projects."""
        org = organization.removeprefix("organizations/").strip()
        if not org:
            return []
        return self._pages(
            f"{self.CLOUDASSET}/organizations/{quote(org, safe='')}:searchAllIamPolicies",
            "results",
            {"pageSize": 500},
            limit=20,
        )

    def iam_policy_actors(self, organization: str) -> dict[tuple[str, str, str], str]:
        """#57: (scope, role, member_lower) -> actor email from SetIamPolicy Admin Activity logs."""
        org = organization.removeprefix("organizations/").strip()
        if not org:
            return {}
        since = (datetime.now(UTC) - timedelta(days=self.LOG_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        body: dict[str, Any] = {
            "resourceNames": [f"organizations/{org}"],
            "filter": (
                f'logName:"cloudaudit.googleapis.com%2Factivity" '
                f'AND protoPayload.methodName:"SetIamPolicy" AND timestamp>="{since}"'
            ),
            "orderBy": "timestamp desc",
            "pageSize": 1000,
        }
        actors: dict[tuple[str, str, str], str] = {}
        for _ in range(3):
            response = self._client.post(f"{self.LOGGING}/entries:list",
                                         headers={"Authorization": f"Bearer {self._token()}"}, json=body)
            response.raise_for_status()
            page = response.json()
            for entry in page.get("entries") or []:
                payload = entry.get("protoPayload") or {}
                who = email_key((payload.get("authenticationInfo") or {}).get("principalEmail") or "")
                resource = _short(str(payload.get("resourceName") or ""))
                if not who or not resource:
                    continue
                deltas = ((payload.get("serviceData") or {}).get("policyDelta") or {}).get("bindingDeltas") or []
                for delta in deltas:
                    if str(delta.get("action") or "").upper() != "ADD":
                        continue
                    role = str(delta.get("role") or "")
                    member = str(delta.get("member") or "").strip().lower()
                    if role and member:
                        actors.setdefault((resource, role, member), who)
                for binding in ((payload.get("request") or {}).get("policy") or {}).get("bindings") or []:
                    role = str(binding.get("role") or "")
                    if not role:
                        continue
                    actors.setdefault((resource, role, ""), who)
                    for member in binding.get("members") or []:
                        m = str(member or "").strip().lower()
                        if m:
                            actors.setdefault((resource, role, m), who)
            if not page.get("nextPageToken"):
                break
            body["pageToken"] = page["nextPageToken"]
        return actors

    def troubleshoot(self, principal: str, resource: str, permission: str) -> dict[str, Any]:
        response = self._client.post(
            self.TROUBLESHOOTER, headers={"Authorization": f"Bearer {self._token()}"},
            json={"accessTuple": {"principal": principal, "fullResourceName": resource,
                                  "permission": permission}})
        response.raise_for_status()
        return json_object(response)

    # -- C2: the workforce pool behind a federation binding (read-only) ----------

    def pool_providers(self, pool: str) -> list[dict[str, Any]]:
        """The providers of a workforce pool (iam.securityReviewer has providers.list)."""
        return self._pages(f"{self.IAM}/locations/global/workforcePools/{quote(pool, safe='')}/providers",
                           "workforcePoolProviders", {"pageSize": 100})

    def workforce_pools(self, organization: str) -> list[dict[str, Any]]:
        """The pools of an organization, deleted ones too (workforcePools.get is not in the role)."""
        return self._pages(f"{self.IAM}/locations/global/workforcePools", "workforcePools",
                           {"parent": f"organizations/{organization}", "showDeleted": "true", "pageSize": 100})

    def workload_identity_pools(self, project: str) -> list[dict[str, Any]]:
        """Workload Identity Pools in a GCP project (read-only)."""
        return self._pages(
            f"{self.IAM}/projects/{quote(project, safe='')}/locations/global/workloadIdentityPools",
            "workloadIdentityPools",
            {"pageSize": 100},
        )

    def workload_pool_providers(self, pool_resource_name: str) -> list[dict[str, Any]]:
        """Providers of a Workload Identity Pool (read-only)."""
        return self._pages(
            f"{self.IAM}/{pool_resource_name.lstrip('/')}/providers",
            "workloadIdentityPoolProviders",
            {"pageSize": 100},
        )

    def hmac_keys(self, project: str) -> list[dict[str, Any]]:
        """#266 (G7): Google Cloud Storage HMAC keys in ``project`` (read-only)."""
        return self._pages(
            f"{self.STORAGE}/projects/{quote(project, safe='')}/hmacKeys",
            "items",
            {"showDeleted": "false"},
        )

    def compute_project_metadata(self, project: str) -> dict[str, Any]:
        """#266 (G8): Compute Engine project resource including commonInstanceMetadata."""
        return self._get_json(f"{self.COMPUTE}/projects/{quote(project, safe='')}")

    def storage_buckets(self, project: str) -> list[dict[str, Any]]:
        """#266 (G9): Cloud Storage buckets in ``project``."""
        return self._pages(f"{self.STORAGE}/b", "items", {"project": project, "maxResults": 100})

    def bucket_iam_policy(self, bucket: str) -> list[dict[str, Any]]:
        """#266 (G9): Cloud Storage bucket IAM policy bindings."""
        body = self._get_json(
            f"{self.STORAGE}/b/{quote(bucket, safe='')}/iam",
            {"optionsRequestedPolicyVersion": 3},
        )
        return object_list(body.get("bindings", []), "the GCS bucket IAM policy bindings")


def full_resource_name(scope: str) -> str | None:
    """`projects/<id>` or `folders/<id>` as Policy Troubleshooter names it."""
    kind, _, rest = (scope or "").partition("/")
    if kind in ("projects", "folders", "organizations") and rest and "/" not in rest:
        return f"//cloudresourcemanager.googleapis.com/{scope}"
    return None


def pick_permission(scope: str, permissions: list[str]) -> str | None:
    """The permission to test: the scope's own get permission when the role has it."""
    preferred = {"projects": "resourcemanager.projects.get", "folders": "resourcemanager.folders.get",
                 "organizations": "resourcemanager.organizations.get"}.get(scope.partition("/")[0])
    if preferred in permissions:
        return preferred
    return sorted(permissions)[0] if permissions else None



def _status_text(exc: httpx.HTTPError) -> str:
    response = getattr(exc, "response", None)
    return f"HTTP {response.status_code}" if response is not None else type(exc).__name__


FEDERATION_CACHE_SECONDS = 600


class _TimedCache[V]:
    """Values read in the last FEDERATION_CACHE_SECONDS, by key."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._items: dict[tuple[str, ...], tuple[float, V]] = {}

    def get(self, key: tuple[str, ...], read: Callable[[], V]) -> V:
        now = self._clock()
        hit = self._items.get(key)
        if hit is not None and now - hit[0] < FEDERATION_CACHE_SECONDS:
            return hit[1]
        value = read()
        self._items[key] = (now, value)
        return value


def _short(resource: str) -> str:
    return resource.removeprefix("//cloudresourcemanager.googleapis.com/")


