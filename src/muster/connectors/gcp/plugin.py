from __future__ import annotations

import dataclasses
import fnmatch
import json
import logging
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from functools import lru_cache, partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from ...rego.engine import RegoEngine

import httpx

from ...config import Settings
from ...spec import GrantTarget
from ...status import StatusSource
from ...textkeys import email_key, member_key
from ...timeutil import parse_instant
from ..base import Observation, Person, Stage, Usage, raw_json
from ..plugin import (
    DIRECTORY,
    GROUP_DIRECTORY,
    GROUP_EXPANSION,
    CapabilityInfo,
    ConfigAuditContext,
    ConfigIssue,
    ConfigUnread,
    GroupDirectory,
    GroupExpansion,
    LastUse,
    PluginSpec,
    Remedy,
    RemedyContext,
    TestCheck,
    TestReadContext,
    TestReadResult,
    plugin_setting,
)
from ..probe import run_check, skipped
from .client import CLOUD_PLATFORM_SCOPE, GCP_SCOPES, GcpConnector, _short
from .effective import EFFECTIVE_CALLS_PER_MINUTE, EffectiveAccess, FederationSetup

log = logging.getLogger("muster.connectors.gcp")


class GcpPlugin:
    """App probe for both GCP paths: Google-group IAM and Workforce Federation."""

    apps = frozenset({"gcp"})
    CACHE_TTL = 60.0

    def __init__(
        self, connector: GcpConnector, groups: GroupDirectory, expansion: GroupExpansion | None = None,
        effective: EffectiveAccess | None = None,
        federation: FederationSetup | None = None,
        organization: str = "",
        asset_connector: GcpConnector | None = None,
        max_credential_age_days: int = 180,
        workspace_domain: str = "",
        bigquery_audit: bool = True,
    ) -> None:
        self._gcp = connector
        self._groups = groups
        self._expansion = expansion
        self._effective = effective
        self._federation = federation
        self._organization = organization.removeprefix("organizations/").strip()
        self._asset_gcp = asset_connector or connector
        self._max_credential_age_days = max_credential_age_days
        self._workspace_domain = workspace_domain.strip().lower().lstrip("@")
        self._bigquery_audit = bigquery_audit
        self._config_unread: list[ConfigUnread] = []
        self._bindings_cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
        self._group_members_cache: dict[tuple[str, bool], tuple[float, set[str]]] = {}

    def _bindings_for(self, scope: str, role: str) -> list[dict[str, Any]]:
        """Cached per-pass lookup of IAM bindings for (scope, role)."""
        cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]]
        if not hasattr(self, "_bindings_cache"):
            self._bindings_cache = {}
        cache = self._bindings_cache
        key = (scope, role)
        now = time.monotonic()
        cached = cache.get(key)
        if cached is not None and now - cached[0] < self.CACHE_TTL:
            return cached[1]
        bindings = self._gcp.bindings_for(scope, role)
        cache[key] = (now, bindings)
        return bindings

    def _cached_group_members(self, group: str, expand: bool) -> set[str]:
        """Cached per-pass lookup of Workspace group members (direct or expanded)."""
        cache: dict[tuple[str, bool], tuple[float, set[str]]]
        if not hasattr(self, "_group_members_cache"):
            self._group_members_cache = {}
        cache = self._group_members_cache
        key = (group, expand)
        now = time.monotonic()
        cached = cache.get(key)
        if cached is not None and now - cached[0] < self.CACHE_TTL:
            return cached[1]
        if expand and self._expansion is not None:
            members = self._expansion.expand_members(group)
        else:
            members = self._groups.group_members(group)
        cache[key] = (now, members)
        return members

    def app_members(self, target: GrantTarget) -> set[str] | None:
        """D2: people bound directly (user:) to the target role on the scope, without a condition."""
        if target.app != "gcp" or target.path == "federation" or not target.scope:
            return None
        role = target.binding or "roles/viewer"
        return {email_key(str(m).split(":", 1)[1])
                for b in self._bindings_for(target.scope, role) if not b.get("condition")
                for m in b.get("members") or [] if str(m).startswith("user:")}

    MAX_PROJECTS = 10

    def config_unread(self) -> list[ConfigUnread]:
        """#60 / #57: parts of the last configuration check whose read failed."""
        return list(getattr(self, "_config_unread", []))

    def config_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        """S9: service account keys and API keys that people who left made; #57: direct user bindings; #235: aged SA keys."""
        self._config_unread = []
        issues: list[ConfigIssue] = []
        projects = sorted({s.split("/", 1)[1] for s in context.scopes if s.startswith("projects/")})
        if len(projects) > self.MAX_PROJECTS:
            skipped_projects = projects[self.MAX_PROJECTS:]
            log.warning(
                "GCP config audit truncated to %d of %d projects (MAX_PROJECTS=%d); skipped: %s",
                self.MAX_PROJECTS, len(projects), self.MAX_PROJECTS, ", ".join(skipped_projects),
            )
            self._config_unread.append(ConfigUnread(
                "GCP project limit",
                f"audited {self.MAX_PROJECTS} of {len(projects)} projects (MAX_PROJECTS={self.MAX_PROJECTS}); "
                f"{len(skipped_projects)} project(s) skipped",
                ("dormant_service_credential", "gcp_hmac_key_leaver_or_aged", "gcp_bucket_iam_risk"),
            ))
        if context.active_emails:
            for project in projects[: self.MAX_PROJECTS]:
                try:
                    sa_keys = self._gcp.service_account_keys(project)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 403:
                        self._config_unread.append(ConfigUnread(
                            "service account keys",
                            f"GET projects/{project}/serviceAccounts/*/keys: HTTP 403 "
                            "(grant roles/iam.securityReviewer)",
                            ("dormant_service_credential",),
                        ))
                        sa_keys = []
                    elif exc.response.status_code == 404:
                        sa_keys = []
                    else:
                        raise
                issues += sa_key_age_issues(project, sa_keys, self._max_credential_age_days)
                creators: dict[str, str] = _forbidden_ok(partial(self._gcp.key_creators, project), {})
                if not creators:
                    continue
                api_keys: list[dict[str, Any]] = _forbidden_ok(partial(self._gcp.api_keys, project), [])
                issues += key_issues(project, sa_keys, api_keys, creators, context.active_emails)
        if self._organization:
            issues += self._direct_user_binding_issues(context)
        if self._organization or context.active_emails or any(app == "gcp" for app, _, _ in context.grants):
            issues += self._wif_unrestricted_provider_issues(context, projects)
        if context.active_emails and projects:
            issues += self._sa_resource_iam_issues(context, projects[: self.MAX_PROJECTS])
            if getattr(self, "_bigquery_audit", True):
                issues += self._bigquery_dataset_issues(context, projects[: self.MAX_PROJECTS])
            issues += self._hmac_key_issues(context, projects[: self.MAX_PROJECTS])
            issues += self._project_ssh_metadata_issues(context, projects[: self.MAX_PROJECTS])
            issues += self._bucket_iam_issues(context, projects[: self.MAX_PROJECTS])
        return issues

    def _hmac_key_issues(self, context: ConfigAuditContext, projects: list[str]) -> list[ConfigIssue]:
        """#266 (G7): Flag active GCS HMAC keys older than max_credential_age_days or owned by leavers."""
        now = datetime.now(UTC).replace(tzinfo=None)
        hmac_unread = False
        hmac_keys: list[dict[str, Any]] = []
        for project in projects:
            try:
                keys = self._gcp.hmac_keys(project)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 403 and not hmac_unread:
                    hmac_unread = True
                    self._config_unread.append(ConfigUnread(
                        "GCS HMAC keys",
                        f"GET storage/v1/projects/{project}/hmacKeys: HTTP 403 "
                        "(grant roles/storage.admin or storage.hmacKeys.list)",
                        ("gcp_hmac_key_leaver_or_aged",),
                    ))
                    continue
                if exc.response.status_code in (403, 404):
                    continue
                raise
            for key in keys:
                sa_email = email_key(str(key.get("serviceAccountEmail") or ""))
                access_id = str(key.get("accessId") or key.get("id") or "unknown")
                created = parse_instant(key.get("timeCreated"))
                age_days = (now - created).days if created is not None else None
                hmac_keys.append({
                    "project": project,
                    "state": str(key.get("state") or "ACTIVE"),
                    "sa_email": sa_email,
                    "access_id": access_id,
                    "age_days": age_days,
                    "raw": key,
                })
        if not hmac_keys:
            return []
        return _gcp_rego_engine().evaluate(
            {
                "max_credential_age_days": self._max_credential_age_days,
                "active_emails": sorted(context.active_emails),
                "hmac_keys": hmac_keys,
            },
            only={"gcp_hmac_key_leaver_or_aged"},
        )

    def _project_ssh_metadata_issues(self, context: ConfigAuditContext, projects: list[str]) -> list[ConfigIssue]:
        """#266 (G8): Flag project-wide Compute Engine metadata ssh-keys."""
        active_locals = sorted({e.split("@", 1)[0] for e in context.active_emails if "@" in e})
        ssh_unread = False
        ssh_entries: list[dict[str, Any]] = []
        for project in projects:
            try:
                proj = self._gcp.compute_project_metadata(project)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 403 and not ssh_unread:
                    ssh_unread = True
                    self._config_unread.append(ConfigUnread(
                        "Compute Engine project metadata",
                        f"GET compute/v1/projects/{project}: HTTP 403 (grant roles/compute.viewer)",
                        ("gcp_project_ssh_metadata_key",),
                    ))
                    continue
                if exc.response.status_code in (403, 404):
                    continue
                raise
            items = ((proj.get("commonInstanceMetadata") or {}).get("items") or [])
            for item in items:
                meta_key = str(item.get("key") or "")
                if meta_key not in ("ssh-keys", "sshKeys"):
                    continue
                raw_val = str(item.get("value") or "")
                for line in raw_val.splitlines():
                    entry = line.strip()
                    if not entry or entry.startswith("#"):
                        continue
                    username = entry.split(":", 1)[0].strip() if ":" in entry else "unknown"
                    ssh_entries.append({
                        "project": project,
                        "meta_key": meta_key,
                        "username": username,
                        "raw": {"project": project, "metadata_key": meta_key, "entry": entry},
                    })
        if not ssh_entries:
            return []
        return _gcp_rego_engine().evaluate(
            {"active_locals": active_locals, "ssh_entries": ssh_entries},
            only={"gcp_project_ssh_metadata_key"},
        )

    def _bucket_iam_issues(self, context: ConfigAuditContext, projects: list[str]) -> list[ConfigIssue]:
        """#266 (G9): Audit GCS bucket IAM policies (direct user, group expansion, public, domain)."""
        bucket_unread = False
        bucket_bindings: list[dict[str, Any]] = []
        for project in projects:
            try:
                buckets = self._gcp.storage_buckets(project)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 403 and not bucket_unread:
                    bucket_unread = True
                    self._config_unread.append(ConfigUnread(
                        "GCS bucket IAM policies",
                        f"GET storage/v1/b?project={project}: HTTP 403 "
                        "(grant roles/storage.legacyBucketReader or roles/iam.securityReviewer)",
                        ("gcp_bucket_iam_risk",),
                    ))
                    continue
                if exc.response.status_code in (403, 404):
                    continue
                raise
            for bucket in buckets:
                bucket_name = str(bucket.get("name") or bucket.get("id") or "").strip()
                if not bucket_name:
                    continue
                try:
                    bindings = self._gcp.bucket_iam_policy(bucket_name)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 403 and not bucket_unread:
                        bucket_unread = True
                        self._config_unread.append(ConfigUnread(
                            "GCS bucket IAM policies",
                            f"GET storage/v1/b/{bucket_name}/iam: HTTP 403 "
                            "(grant roles/storage.legacyBucketReader or roles/iam.securityReviewer)",
                            ("gcp_bucket_iam_risk",),
                        ))
                        continue
                    if exc.response.status_code in (403, 404):
                        continue
                    raise
                for binding in bindings:
                    role = str(binding.get("role") or "")
                    for member in binding.get("members") or []:
                        text = str(member or "").strip()
                        user_email = email_key(text.split(":", 1)[1]) if text.startswith("user:") else ""
                        group_email = email_key(text.split(":", 1)[1]) if text.startswith("group:") else ""
                        group_members = sorted(self._safe_group_members(group_email)) if group_email else []
                        bucket_bindings.append({
                            "project": project,
                            "bucket": bucket_name,
                            "role": role,
                            "member": text,
                            "user_email": user_email,
                            "group_email": group_email,
                            "group_members": group_members,
                            "raw": {
                                "project": project,
                                "bucket": bucket_name,
                                "role": role,
                                "member": text,
                                "binding": binding,
                            },
                        })
        if not bucket_bindings:
            return []
        issues = _gcp_rego_engine().evaluate(
            {"active_emails": sorted(context.active_emails), "bucket_bindings": bucket_bindings},
            only={"gcp_bucket_iam_risk"},
        )
        return _sort_issues_by_raw(
            issues,
            {(b["bucket"], b["role"], b["member"]): idx for idx, b in enumerate(bucket_bindings)},
            lambda d: (str(d.get("bucket") or ""), str(d.get("role") or ""), str(d.get("member") or "")),
        )

    def _safe_group_members(self, group_email: str) -> set[str]:
        try:
            members, _, _, _ = self._read_group_members(group_email)
            return {email_key(m) for m in members if m}
        except Exception:
            return set()

    def _sa_resource_iam_issues(self, context: ConfigAuditContext, projects: list[str]) -> list[ConfigIssue]:
        """#259: Verify resource-level IAM policies on project Service Accounts (direct + group)."""
        sa_unread = False
        sa_bindings: list[dict[str, Any]] = []
        for project in projects:
            try:
                accounts = self._gcp.service_accounts(project)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 403 and not sa_unread:
                    sa_unread = True
                    self._config_unread.append(ConfigUnread(
                        "service account IAM policies",
                        f"GET projects/{project}/serviceAccounts: HTTP 403 (grant roles/iam.securityReviewer)",
                        ("gcp_sa_resource_iam_risk",),
                    ))
                    continue
                if exc.response.status_code in (403, 404):
                    continue
                raise
            for account in accounts:
                sa_email = str(account.get("email") or "").strip()
                if not sa_email:
                    continue
                try:
                    bindings = self._gcp.service_account_iam_policy(project, sa_email)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 403 and not sa_unread:
                        sa_unread = True
                        self._config_unread.append(ConfigUnread(
                            "service account IAM policies",
                            f"POST projects/{project}/serviceAccounts/{sa_email}:getIamPolicy: HTTP 403 "
                            "(grant roles/iam.securityReviewer)",
                            ("gcp_sa_resource_iam_risk",),
                        ))
                        continue
                    if exc.response.status_code in (403, 404):
                        continue
                    raise
                for binding in bindings:
                    role = str(binding.get("role") or "")
                    if role not in _SA_RESOURCE_ROLES:
                        continue
                    for member in binding.get("members") or []:
                        text = str(member or "").strip()
                        user_email = email_key(text.split(":", 1)[1]) if text.startswith("user:") else ""
                        group_email = email_key(text.split(":", 1)[1]) if text.startswith("group:") else ""
                        group_members = sorted(self._safe_group_members(group_email)) if group_email else []
                        sa_bindings.append({
                            "project": project,
                            "sa_email": sa_email,
                            "role": role,
                            "member": text,
                            "user_email": user_email,
                            "group_email": group_email,
                            "group_members": group_members,
                            "raw": {
                                "project": project,
                                "serviceAccount": sa_email,
                                "role": role,
                                "member": text,
                                "binding": binding,
                            },
                        })
        if not sa_bindings:
            return []
        return _gcp_rego_engine().evaluate(
            {"active_emails": sorted(context.active_emails), "sa_bindings": sa_bindings},
            only={"gcp_sa_resource_iam_risk"},
        )

    def _bigquery_dataset_issues(self, context: ConfigAuditContext, projects: list[str]) -> list[ConfigIssue]:
        """#259: Verify BigQuery dataset access[] ACLs (direct user, group, allAuthenticatedUsers)."""
        bq_unread = False
        bq_entries: list[dict[str, Any]] = []
        for project in projects:
            try:
                datasets = self._gcp.bigquery_datasets(project)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 403 and not bq_unread:
                    bq_unread = True
                    self._config_unread.append(ConfigUnread(
                        "BigQuery dataset ACLs",
                        f"GET projects/{project}/datasets: HTTP 403 (grant roles/bigquery.metadataViewer)",
                        ("gcp_bigquery_dataset_iam_risk",),
                    ))
                    continue
                if exc.response.status_code in (403, 404):
                    continue
                raise
            for ds in datasets:
                ref = ds.get("datasetReference") or {}
                dataset_id = str(ref.get("datasetId") or str(ds.get("id") or "").split(":")[-1]).strip()
                if not dataset_id:
                    continue
                try:
                    detail = self._gcp.bigquery_dataset(project, dataset_id)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 403 and not bq_unread:
                        bq_unread = True
                        self._config_unread.append(ConfigUnread(
                            "BigQuery dataset ACLs",
                            f"GET projects/{project}/datasets/{dataset_id}: HTTP 403 (grant roles/bigquery.metadataViewer)",
                            ("gcp_bigquery_dataset_iam_risk",),
                        ))
                        continue
                    if exc.response.status_code in (403, 404):
                        continue
                    raise
                ds_name = f"{project}.{dataset_id}"
                for entry in detail.get("access") or []:
                    role = str(entry.get("role") or "")
                    special = str(entry.get("specialGroup") or "").strip()
                    user_email = email_key(str(entry.get("userByEmail") or ""))
                    group_email = email_key(str(entry.get("groupByEmail") or ""))
                    group_members = (
                        sorted(self._safe_group_members(group_email))
                        if (group_email and not special and not user_email)
                        else []
                    )
                    bq_entries.append({
                        "project": project,
                        "dataset_id": dataset_id,
                        "ds_name": ds_name,
                        "role": role,
                        "special": special,
                        "user_email": user_email,
                        "group_email": group_email if (not special and not user_email) else "",
                        "group_members": group_members,
                        "raw": {"project": project, "dataset": dataset_id, "access": entry},
                    })
        if not bq_entries:
            return []
        return _gcp_rego_engine().evaluate(
            {"active_emails": sorted(context.active_emails), "bq_entries": bq_entries},
            only={"gcp_bigquery_dataset_iam_risk"},
        )

    def _wif_unrestricted_provider_issues(
        self,
        context: ConfigAuditContext,
        projects: list[str],
    ) -> list[ConfigIssue]:
        """#249: flag Workforce/Workload Identity Pool providers with empty attributeCondition."""
        wif_providers: list[dict[str, Any]] = []
        workforce_pools: set[str] = {
            group for app, path, group in context.grants
            if app == "gcp" and path == "federation" and group
        }
        if self._organization:
            try:
                for pool in self._gcp.workforce_pools(self._organization):
                    if pool.get("state", "ACTIVE") != "ACTIVE" or pool.get("deleted"):
                        continue
                    pool_name = str(pool.get("name") or "").strip()
                    pool_id = pool_name.rsplit("/", 1)[-1] if pool_name else ""
                    if pool_id:
                        workforce_pools.add(pool_id)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 403:
                    self._config_unread.append(ConfigUnread(
                        "workforce identity pools",
                        f"GET organizations/{self._organization} workforcePools: HTTP 403 "
                        "(grant roles/iam.workforcePoolViewer or roles/iam.securityReviewer)",
                        ("gcp_wif_unrestricted_provider",),
                    ))
                elif exc.response.status_code != 404:
                    raise

        for pool_id in sorted(workforce_pools):
            try:
                providers = self._gcp.pool_providers(pool_id)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 403:
                    self._config_unread.append(ConfigUnread(
                        "workforce identity pool providers",
                        f"GET workforcePools/{pool_id}/providers: HTTP 403 "
                        "(grant roles/iam.securityReviewer)",
                        ("gcp_wif_unrestricted_provider",),
                    ))
                    continue
                if exc.response.status_code == 404:
                    continue
                raise
            for provider in providers:
                provider_name = str(provider.get("name") or provider.get("displayName") or "unknown")
                wif_providers.append({
                    "pool_kind": "workforce",
                    "pool_id": pool_id,
                    "provider_name": provider_name,
                    "provider_id": provider_name.rsplit("/", 1)[-1],
                    "state": str(provider.get("state", "ACTIVE")),
                    "disabled": bool(provider.get("disabled")),
                    "attribute_condition": str(provider.get("attributeCondition") or ""),
                    "raw": provider,
                })

        for project in projects[: self.MAX_PROJECTS]:
            try:
                pools = self._gcp.workload_identity_pools(project)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 403:
                    self._config_unread.append(ConfigUnread(
                        "workload identity pools",
                        f"GET projects/{project}/locations/global/workloadIdentityPools: HTTP 403 "
                        "(grant roles/iam.workloadIdentityPoolViewer or roles/iam.securityReviewer)",
                        ("gcp_wif_unrestricted_provider",),
                    ))
                    continue
                if exc.response.status_code == 404:
                    continue
                raise
            for pool in pools:
                if pool.get("state", "ACTIVE") != "ACTIVE" or pool.get("deleted"):
                    continue
                pool_name = str(pool.get("name") or "").strip()
                if not pool_name:
                    continue
                pool_id = pool_name.rsplit("/", 1)[-1]
                try:
                    providers = self._gcp.workload_pool_providers(pool_name)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 403:
                        self._config_unread.append(ConfigUnread(
                            "workload identity pool providers",
                            f"GET {pool_name}/providers: HTTP 403 (grant roles/iam.securityReviewer)",
                            ("gcp_wif_unrestricted_provider",),
                        ))
                        continue
                    if exc.response.status_code == 404:
                        continue
                    raise
                for provider in providers:
                    provider_name = str(provider.get("name") or provider.get("displayName") or "unknown")
                    wif_providers.append({
                        "pool_kind": "workload",
                        "pool_id": pool_id,
                        "provider_name": provider_name,
                        "provider_id": provider_name.rsplit("/", 1)[-1],
                        "state": str(provider.get("state", "ACTIVE")),
                        "disabled": bool(provider.get("disabled")),
                        "attribute_condition": str(provider.get("attributeCondition") or ""),
                        "raw": provider,
                    })
        if not wif_providers:
            return []
        return _gcp_rego_engine().evaluate(
            {"wif_providers": wif_providers},
            only={"gcp_wif_unrestricted_provider"},
        )

    def _direct_user_binding_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        asset = getattr(self, "_asset_gcp", self._gcp)
        try:
            policies = asset.search_all_iam_policies(self._organization)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 403:
                self._config_unread.append(ConfigUnread(
                    "direct user bindings",
                    f"GET organizations/{self._organization}:searchAllIamPolicies: HTTP 403 "
                    "(grant roles/cloudasset.viewer / cloudasset.assets.searchAllIamPolicies)",
                    ("direct_user_bindings",),
                ))
                return []
            raise
        actors: dict[tuple[str, str, str], str] = _forbidden_ok(
            partial(asset.iam_policy_actors, self._organization), {}
        )
        d2_targets = {
            (scope, role or "roles/viewer")
            for app, path, scope, role in context.target_bindings
            if app == "gcp" and path != "federation" and scope
        }
        sensitive_patterns = _sensitive_permissions()
        role_cache: dict[str, bool] = {}
        seen_custom_role: set[tuple[str, str, str]] = set()
        custom_role_cache: dict[str, list[str] | None] = {}
        custom_role_unread = False
        org_projects = {s.split("/", 1)[1].lower() for s in context.scopes if s.startswith("projects/")}
        for result in policies:
            s = _short(str(result.get("resource") or ""))
            if s.startswith("projects/"):
                org_projects.add(s.split("/", 1)[1].lower())
        domain = getattr(self, "_workspace_domain", "")
        iam_role_bindings: list[dict[str, Any]] = []
        iam_bindings: list[dict[str, Any]] = []
        for result in policies:
            scope = _short(str(result.get("resource") or ""))
            bindings = (result.get("policy") or {}).get("bindings") or []
            for binding in bindings:
                role = str(binding.get("role") or "")
                condition = binding.get("condition")
                cond_text = ""
                if isinstance(condition, dict) and condition:
                    cond_text = str(condition.get("expression") or condition.get("title") or "conditional").strip()
                cond_suffix = f" · condition: {cond_text}" if cond_text else ""
                if role.startswith(("projects/", "organizations/")) and "/roles/" in role:
                    cr_key = (scope, role, cond_text)
                    if cr_key not in seen_custom_role:
                        seen_custom_role.add(cr_key)
                        matched_perms, refused = _custom_role_escalation_perms(asset, role, custom_role_cache)
                        if refused and not custom_role_unread:
                            custom_role_unread = True
                            self._config_unread.append(ConfigUnread(
                                "custom IAM role permissions",
                                f"GET {role}: HTTP 403 (grant iam.roles.get / roles/iam.securityReviewer)",
                                ("gcp_custom_role_escalation",),
                            ))
                        elif matched_perms:
                            iam_role_bindings.append({
                                "scope": scope,
                                "role": role,
                                "cond_suffix": cond_suffix,
                                "custom_escalation_perms": matched_perms,
                                "raw": {
                                    "resource": result.get("resource"),
                                    "role": role,
                                    "permissions": matched_perms,
                                    "binding": binding,
                                },
                            })
                for member in binding.get("members") or []:
                    text = str(member or "").strip()
                    early_handled = (
                        text in ("allUsers", "allAuthenticatedUsers")
                        or text.startswith("domain:")
                        or (text.startswith("principalSet://") and text.endswith("/*"))
                        or text.startswith(("deleted:user:", "deleted:serviceAccount:"))
                    )
                    is_user = text.startswith("user:")
                    email = email_key(text.split(":", 1)[1]) if is_user else ""
                    skip_d2 = bool((not condition and (scope, role) in d2_targets) or early_handled or not is_user or not email)
                    sensitive = False
                    actor = ""
                    if not skip_d2:
                        sensitive = _role_is_sensitive(asset, role, sensitive_patterns, role_cache)
                        actor = actors.get((scope, role, text.lower())) or actors.get((scope, role, "")) or ""
                    iam_bindings.append({
                        "scope": scope,
                        "role": role,
                        "cond_suffix": cond_suffix,
                        "member": text,
                        "member_lower": text.lower(),
                        "early_handled": early_handled,
                        "email": email,
                        "skip_d2": skip_d2,
                        "sensitive": sensitive,
                        "actor": actor,
                        "raw": {
                            "resource": result.get("resource"),
                            "role": role,
                            "member": text,
                            "binding": binding,
                        },
                        "direct_raw": {
                            "resource": scope,
                            "role": role,
                            "member": text,
                            "condition": condition,
                            "actor": actor,
                        },
                    })
        if not iam_role_bindings and not iam_bindings:
            return []
        issues = _gcp_rego_engine().evaluate(
            {
                "workspace_domain": domain,
                "org_projects": sorted(org_projects),
                "iam_role_bindings": iam_role_bindings,
                "iam_bindings": iam_bindings,
            },
            only=set(_GCP_IAM_POLICY_CHECK_IDS),
        )
        order_map: dict[tuple[str, str, str], int] = {}
        for idx, b in enumerate(iam_bindings):
            order_map.setdefault((b["scope"], b["role"], b["member"]), idx)
        for b in iam_role_bindings:
            order_map.setdefault((b["scope"], b["role"], ""), -1)
        return _sort_issues_by_raw(
            _dedupe_issues(issues),
            order_map,
            lambda d: (
                _short(str(d.get("resource") or "")),
                str(d.get("role") or ""),
                str(d.get("member") or ""),
            ),
        )

    def test_read(self, context: TestReadContext) -> TestReadResult:
        def credential() -> str:
            self._gcp._token()
            return "service-account token issued"

        def policy(scope: str) -> Callable[[], str]:
            def run() -> str:
                return f"{len(self._gcp.project_bindings(scope))} bindings on {scope}"
            return run

        checks = [run_check("Issue service-account token", "credential", credential)]
        if checks[0].state == "ok":
            scopes = context.resource_scopes[:3]
            if not scopes:
                checks.append(skipped("Read IAM policy", "bindings", "no GCP scope in the spec"))
            for scope in scopes:
                checks.append(run_check(f"Read IAM policy ({scope})", "bindings", policy(scope)))
        checks.append(
            TestCheck("Group expansion available", "ok" if self._expansion else "unavailable",
                      "group path can reach verified_at_app" if self._expansion
                      else "no group expansion provider; group path stays config_and_logs",
                      "group_path")
        )
        checks.append(
            TestCheck("Effective access (Policy Troubleshooter)", "ok" if self._effective else "unavailable",
                      f"on; at most {EFFECTIVE_CALLS_PER_MINUTE} calls a minute" if self._effective
                      else "off; turn on gcp_effective_access to ask Google for each grant",
                      "effective_access")
        )
        federation = self._federation
        if federation is not None and federation._org:
            def pools() -> str:
                listed = federation._gcp.workforce_pools(federation._org)
                return f"{len(listed)} workforce pool(s) in organizations/{federation._org}"
            checks.append(run_check("Read workforce pools", "federation_config", pools))
        else:
            checks.append(skipped("Read workforce pools", "federation_config",
                                  "set the Google Cloud organization id to read the pool state; "
                                  "providers are read per grant"))
        checks.append(
            TestCheck("Federation usage logs", "unavailable",
                      "STS Data Access logs are not read; federation stays config_and_logs",
                      "federation_usage")
        )
        org = getattr(self, "_organization", "")
        if org:
            asset = getattr(self, "_asset_gcp", self._gcp)
            checks.append(run_check(
                "Search all IAM policies",
                "direct_bindings",
                lambda: f"{len(asset.search_all_iam_policies(org))} policies in organizations/{org}",
            ))
        else:
            checks.append(skipped(
                "Search all IAM policies",
                "direct_bindings",
                "set the Google Cloud organization id to scan organization IAM bindings",
            ))
        return TestReadResult(checks=tuple(checks))

    def last_use(self, target: GrantTarget, person: Person) -> Usage | None:
        """C4: on the group path, the Google account's last sign-in, from the group directory.

        Federation users have no Google account: no usage source yet.
        """
        if target.path == "federation":
            return None
        usage = self._groups.last_use(target, person) if isinstance(self._groups, LastUse) else None
        if usage is None:
            return None
        return dataclasses.replace(usage, note="This is the Google account sign-in, not the use of this role.")

    def observe(self, target: GrantTarget, person: Person) -> Observation:
        email = email_key(person.email)
        group_email = self._groups.group_email(target.group)

        if target.path == "federation":
            role = target.binding or "roles/viewer"
            role_bindings = self._bindings_for(target.scope or "", role)
            # D3: a federation binding names the pool's group, not a Google group.
            policy_members = [m for b in role_bindings if not b.get("condition") for m in b.get("members", [])]
            bound = any(federation_member_matches(m, target, group_email) for m in policy_members)
            # C2: the token's group must match exactly; a case-only difference is a warning.
            near = not bound and any(federation_member_matches(m, target, group_email, exact=False)
                                     for m in policy_members)
            wanted = target.principal_group or target.group
            if bound:
                status, found = "ok", "resolves"
            elif near:
                status, found = "warn", "the binding names the group with other upper and lower case"
            else:
                status, found = "drift", "group not present in the policy"
            stages: list[Stage] = [
                # D4: nothing reads the session; say so, never "ok".
                Stage("federation_session", "Federation session", "unk",
                      "not read: Muster does not see the token exchange; the binding is the proof",
                      "not read", proof_limit="usage_not_observed"),
            ]
            if self._federation is not None:
                pools = ([target.pool.lower()] if target.pool else sorted({
                    parsed[0] for m in policy_members
                    if (parsed := pool_group(m)) and federation_member_matches(m, target, group_email, exact=False)}))
                stages.append(self._federation.stage(pools, wanted))
                limit = self._federation.group_limit(person)
                if limit is not None:
                    stages.append(limit)
            stages += [
                Stage("iam_binding", "IAM binding", status, f"{role} on {target.scope} · {found}",
                      "policy read",
                      (f"The identity provider group is {wanted}. Google's docs do not say if upper and lower case count: "
                       "make the names the same.") if near else None,
                      raw=_binding_raw(target.scope, role, role_bindings)),
                Stage("evidence", "Evidence", "unk",
                      "Data Access logs for the STS API are not read by this connector",
                      "coverage gap", proof_limit="usage_not_observed"),
            ]
            return Observation(
                stages=tuple(stages),
                expected="binding resolves",
                actual="resolves" if bound else "case differs" if near else "missing",
            )

        role = target.binding or "roles/viewer"
        bindings = self._bindings_for(target.scope or "", role)
        matching = [
            b for b in bindings
            if member_key(f"group:{group_email}") in {member_key(m) for m in b.get("members", [])}
        ]
        bound = bool(matching)
        # A conditional binding does not prove that this identity gets access.
        unconditional = any(not b.get("condition") for b in matching)

        stages = []
        if self._expansion is not None and unconditional:
            # Nested groups are common; the direct member list alone would
            # undercount access and could not prove effective entitlement.
            members = self._cached_group_members(target.group, expand=True)
            present = email in members
            stages.append(Stage(
                "group_expansion", "Group membership",
                "ok" if present else "drift",
                f"{target.group} · "
                + ("member present" if present else "member missing")
                + f" after expanding {len(members)} member(s)",
                "group read · includeDerivedMembership",
                raw=_member_raw(self._expansion, target.group, email, True),
            ))
        else:
            members = self._cached_group_members(target.group, expand=False)
            present = email in members
            stages.append(Stage(
                "google_group", "Google group", "ok" if present else "drift",
                f"Google group {target.group} · "
                + ("member present" if present else "member missing"),
                "group read",
                raw=_member_raw(self._groups, target.group, email, False),
            ))
            if self._expansion is None:
                stages.append(Stage(
                    "evidence", "Evidence", "unk",
                    "Nested group expansion unavailable",
                    "direct membership only; nested groups are not resolved",
                    "Without expansion, effective access through nested groups cannot be proven.",
                    proof_limit="no_group_expansion",
                ))
            elif matching and not unconditional:
                stages.append(Stage(
                    "evidence", "Evidence", "unk",
                    "IAM binding is conditional",
                    "condition must be evaluated per request",
                    "A conditional binding cannot be verified without evaluating the attribute "
                    "context of the request.",
                    proof_limit="conditional_binding",
                ))

        stages.append(Stage(
            "iam_binding", "IAM binding", "ok" if bound else "drift",
            f"{role} on {target.scope} · "
            + ("resolves" if bound else "group not present in the policy"),
            "policy read",
            raw=_binding_raw(target.scope, role, bindings),
        ))
        if self._effective is not None:
            stages.append(self._effective.stage(email, target.scope or "", role))
        group_ok = present and bound
        return Observation(
            stages=tuple(stages),
            expected="binding present", actual="present" if group_ok else "missing",
        )


    def _read_group_members(self, group: str) -> tuple[set[str], GroupExpansion | GroupDirectory, str, bool]:
        if self._expansion is not None:
            return self._cached_group_members(group, expand=True), self._expansion, "group_expansion", True
        return self._cached_group_members(group, expand=False), self._groups, "google_group", False

    def observe_exit(self, target: GrantTarget, person: Person) -> Observation:
        """A leaver's GCP access is gone when the group that holds the binding no longer has them.

        Federation: the IdP cannot issue a token to an inactive account, so new
        sessions stop at once; a session issued before lasts until it expires,
        and the STS usage is not read.
        """
        email = email_key(person.email)
        if target.path == "federation":
            # C2: the pool's session length, when the organization is set.
            length = self._federation.session_text([target.pool.lower()]) if (
                self._federation is not None and target.pool) else None
            lasts = f"at most {length} (the pool's session length)" if length else "until it expires"
            stages = [
                Stage("federation", "Federation session", "ok",
                      "the identity provider cannot issue a token to an inactive account",
                      "directory status"),
                Stage("evidence", "Evidence", "unk",
                      f"a session issued before the exit lasts {lasts}; STS usage is not read",
                      "coverage gap", proof_limit="usage_not_observed"),
            ]
            actual = "removed"
            if target.scope:
                role = target.binding or "roles/viewer"
                role_bindings = self._bindings_for(target.scope, role)
                policy_members = {
                    member_key(m)
                    for b in role_bindings if not b.get("condition")
                    for m in b.get("members", [])
                }
                if email and member_key(f"user:{email}") in policy_members:
                    stages.append(Stage(
                        "iam_binding", "Direct IAM binding", "drift",
                        f"{role} on {target.scope} · user:{email} is still bound directly",
                        "policy read",
                        "Remove the direct user binding from the IAM policy.",
                        raw=_binding_raw(target.scope, role, role_bindings),
                    ))
                    actual = "access remains"
                group_email = self._groups.group_email(target.group)
                if group_email and member_key(f"group:{group_email}") in policy_members:
                    members, source, kind, derived = self._read_group_members(target.group)
                    if email in members:
                        stages.append(Stage(
                            kind, "Group membership", "drift",
                            f"{target.group} · still a member (bound via group:{group_email})",
                            "group read" + (" · includeDerivedMembership" if derived else ""),
                            "The Google group also holds this IAM binding, so membership is access.",
                            raw=_member_raw(source, target.group, email, derived),
                        ))
                        actual = "access remains"
            return Observation(stages=tuple(stages), expected="removed", actual=actual)
        members, source, kind, derived = self._read_group_members(target.group)
        listed = email in members
        stages = [Stage(
            kind, "Group membership", "drift" if listed else "ok",
            f"{target.group} · " + ("still a member" if listed else "removed")
            + f" after reading {len(members)} member(s)",
            "group read" + (" · includeDerivedMembership" if derived else ""),
            "The group holds the IAM binding, so membership is access." if listed else None,
            raw=_member_raw(source, target.group, email, derived),
        )]
        if self._expansion is None:
            stages.append(Stage(
                "evidence", "Evidence", "unk", "Nested group expansion unavailable",
                "direct membership only", proof_limit="no_group_expansion",
            ))
        direct_bound = False
        if target.scope and email:
            role = target.binding or "roles/viewer"
            role_bindings = self._bindings_for(target.scope, role)
            policy_members = {
                member_key(m)
                for b in role_bindings if not b.get("condition")
                for m in b.get("members", [])
            }
            if member_key(f"user:{email}") in policy_members:
                direct_bound = True
                stages.append(Stage(
                    "iam_binding", "Direct IAM binding", "drift",
                    f"{role} on {target.scope} · user:{email} is still bound directly",
                    "policy read",
                    "Remove the direct user binding from the IAM policy.",
                    raw=_binding_raw(target.scope, role, role_bindings),
                ))
        return Observation(stages=tuple(stages), expected="removed",
                           actual="access remains" if (listed or direct_bound) else "removed")


_BROAD_SA_IMPERSONATION_ROLES = frozenset({
    "roles/iam.serviceAccountTokenCreator",
    "roles/iam.serviceAccountKeyAdmin",
    "roles/iam.serviceAccountAdmin",
})


def _is_external_iam_member(member: str, domain: str, org_projects: set[str]) -> bool:
    """#247: True if user:/group:/serviceAccount: member is outside domain and org-owned Google SAs."""
    if not member.startswith(("user:", "group:", "serviceAccount:")):
        return False
    principal = member.split(":", 1)[1].strip().lower()
    _, _, p_domain = principal.partition("@")
    if not p_domain or p_domain == domain or p_domain.endswith("." + domain):
        return False
    if p_domain == "cloudservices.gserviceaccount.com":
        return False
    if p_domain.startswith("gcp-sa-") and p_domain.endswith(".iam.gserviceaccount.com"):
        return False
    if p_domain.endswith(".iam.gserviceaccount.com"):
        sa_proj = p_domain.removesuffix(".iam.gserviceaccount.com").split(".")[-1]
        if sa_proj in org_projects:
            return False
    return True


GCP_FINDING_TYPES = (
    "sa_key_creator_left",
    "api_key_creator_left",
    "direct_user_bindings",
    "gcp_deleted_iam_tombstone",
    "gcp_public_iam_binding",
    "dormant_service_credential",
    "gcp_broad_sa_impersonation",
    "gcp_external_iam_principal",
    "gcp_wif_unrestricted_provider",
    "gcp_default_sa_privileged",
    "gcp_custom_role_escalation",
    "gcp_primitive_owner_editor_binding",
    "gcp_sa_resource_iam_risk",
    "gcp_bigquery_dataset_iam_risk",
    "gcp_domain_wide_iam_binding",
    "gcp_broad_principalset_wildcard",
    "gcp_hmac_key_leaver_or_aged",
    "gcp_project_ssh_metadata_key",
    "gcp_bucket_iam_risk",
)

_SA_RESOURCE_ROLES = frozenset({
    "roles/iam.serviceAccountTokenCreator",
    "roles/iam.serviceAccountUser",
    "roles/iam.workloadIdentityUser",
})

_CUSTOM_ROLE_ESCALATION_PATTERNS = (
    "*.setIamPolicy",
    "iam.serviceAccounts.actAs",
    "iam.serviceAccounts.getAccessToken",
    "iam.serviceAccountKeys.create",
    "cloudbuild.builds.create",
)


def _custom_role_escalation_perms(
    connector: GcpConnector,
    role: str,
    cache: dict[str, list[str] | None],
) -> tuple[list[str], bool]:
    """#258: Return (matched escalation permissions, refused_403) for a custom GCP role."""
    if role not in cache:
        try:
            perms = connector.role_permissions(role)
            cache[role] = [
                perm for perm in perms
                if any(fnmatch.fnmatchcase(perm, pat) for pat in _CUSTOM_ROLE_ESCALATION_PATTERNS)
            ]
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 403:
                cache[role] = None
                return [], True
            if exc.response.status_code == 404:
                cache[role] = []
            else:
                raise
    cached = cache[role]
    if cached is None:
        return [], True
    return cached, False


@lru_cache(maxsize=1)
def _sensitive_permissions() -> tuple[str, ...]:
    """#57: load sensitive IAM/impersonation permissions from direct_user_bindings.rego, never hardcoded."""
    from ...rego.metadata import _extract_metadata_yaml

    rego_path = Path(__file__).resolve().parent.parent.parent / "checks" / "gcp" / "direct_user_bindings.rego"
    meta = _extract_metadata_yaml(rego_path.read_text(encoding="utf-8"), rego_path.name)
    perms = (meta.get("custom") or {}).get("sensitive_permissions") or []
    return tuple(str(p).strip() for p in perms if str(p).strip())


def _role_is_sensitive(connector: GcpConnector, role: str, patterns: tuple[str, ...],
                       cache: dict[str, bool]) -> bool:
    if not role or not patterns:
        return False
    if role in cache:
        return cache[role]
    perms: list[str] = _forbidden_ok(partial(connector.role_permissions, role), [])
    hit = any(fnmatch.fnmatchcase(perm, pat) for perm in perms for pat in patterns)
    cache[role] = hit
    return hit

_POOL_GROUP = "principalset://iam.googleapis.com/locations/global/workforcepools/"


def pool_group(member: str) -> tuple[str, str] | None:
    """(pool, group value) of a pool group member; the value keeps its case."""
    text = str(member or "").strip()
    if not text.lower().startswith(_POOL_GROUP):
        return None
    pool, _, rest = text[len(_POOL_GROUP):].partition("/")
    kind, _, value = rest.partition("/")
    return (pool.lower(), value) if kind.lower() == "group" else None


def federation_member_matches(member: str, target: GrantTarget, group_email: str, exact: bool = True) -> bool:
    """D3: does this binding member give the target's federated group the role?

    The member is `principalSet://iam.googleapis.com/locations/global/
    workforcePools/<pool>/group/<group>`. With `pool` in the spec, only that
    pool counts; without it, the group in any pool. The group value is
    `principal_group` (the value the pool maps from the IdP) or the group
    name. C2: the value must match exactly (the token's group is compared as
    sent); exact=False also accepts other upper and lower case. A plain
    `group:<email>` binding still counts, as before.
    """
    if member_key(member) == member_key(f"group:{group_email or ''}"):
        return True
    parsed = pool_group(member)
    if parsed is None:
        return False
    pool, value = parsed
    wanted = target.principal_group or target.group
    same = value == wanted if exact else value.lower() == wanted.lower()
    return same and (not target.pool or pool == target.pool.lower())


def _forbidden_ok[T](read: Callable[[], T], empty: T) -> T:
    """A 403 (a missing read role) skips that read only."""
    try:
        return read()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (403, 404):
            return empty
        raise


def _left(email: str, active: frozenset[str]) -> bool:
    email = email_key(email)
    return bool(email) and "@" in email and not email.endswith(".gserviceaccount.com") and email not in active


_GCP_IAM_POLICY_CHECK_IDS = frozenset({
    "gcp_custom_role_escalation",
    "gcp_public_iam_binding",
    "gcp_domain_wide_iam_binding",
    "gcp_broad_principalset_wildcard",
    "gcp_deleted_iam_tombstone",
    "gcp_broad_sa_impersonation",
    "gcp_default_sa_privileged",
    "gcp_primitive_owner_editor_binding",
    "gcp_external_iam_principal",
    "direct_user_bindings",
})


@lru_cache(maxsize=1)
def _gcp_rego_engine() -> RegoEngine:
    from ...rego.engine import BUILTIN_CHECKS_DIR, RegoEngine
    return RegoEngine((BUILTIN_CHECKS_DIR / "gcp",))


def _dedupe_issues(issues: list[ConfigIssue]) -> list[ConfigIssue]:
    seen: set[tuple[str, str, str]] = set()
    unique: list[ConfigIssue] = []
    for issue in issues:
        key = (issue.code, issue.subject, issue.item)
        if key in seen:
            continue
        seen.add(key)
        unique.append(issue)
    return unique


def _sort_issues_by_raw(
    issues: list[ConfigIssue],
    order_map: dict[tuple[str, str, str], int],
    key_fn: Callable[[dict[str, Any]], tuple[str, str, str]],
) -> list[ConfigIssue]:
    if len(issues) <= 1:
        return issues

    def _idx(issue: ConfigIssue) -> int:
        if not issue.raw:
            return len(order_map)
        try:
            data = json.loads(issue.raw)
        except ValueError:
            return len(order_map)
        if not isinstance(data, dict):
            return len(order_map)
        return order_map.get(key_fn(data), len(order_map))

    return sorted(issues, key=_idx)


def key_issues(project: str, sa_keys: list[dict[str, Any]], api_keys: list[dict[str, Any]], creators: dict[str, str],
               active: frozenset[str]) -> list[ConfigIssue]:
    sa_entries: list[dict[str, Any]] = []
    for key in sa_keys:
        key_id = str(key.get("name") or "").rsplit("/", 1)[-1]
        who = creators.get(key_id, "")
        sa_entries.append({
            "service_account": str(key.get("serviceAccount")),
            "key_id_short": key_id[:8],
            "creator": who,
            "creator_email": email_key(who),
            "raw": {"project": project, "key": key, "creator": who},
        })
    api_entries: list[dict[str, Any]] = []
    for key in api_keys:
        name = str(key.get("name") or "")
        who = creators.get(name.rsplit("/", 1)[-1], "") or creators.get(str(key.get("uid") or ""), "")
        api_entries.append({
            "display_or_id": str(key.get("displayName") or name.rsplit("/", 1)[-1]),
            "creator": who,
            "creator_email": email_key(who),
            "raw": {
                "project": project,
                "key": {k: v for k, v in key.items() if k != "keyString"},
                "creator": who,
            },
        })
    engine = _gcp_rego_engine()
    payload = {
        "project": project,
        "active_emails": sorted(active),
        "sa_keys": sa_entries,
        "api_keys": api_entries,
    }
    issues: list[ConfigIssue] = []
    if sa_entries:
        issues.extend(engine.evaluate(payload, only={"sa_key_creator_left"}))
    if api_entries:
        issues.extend(engine.evaluate(payload, only={"api_key_creator_left"}))
    return issues


def sa_key_age_issues(
    project: str,
    sa_keys: list[dict[str, Any]],
    max_age_days: int = 180,
    *,
    now: datetime | None = None,
) -> list[ConfigIssue]:
    """#235: Flag user-managed GCP service account keys older than max_age_days."""
    ref = now or datetime.now(UTC).replace(tzinfo=None)
    issues: list[ConfigIssue] = []
    for key in sa_keys:
        if key.get("disabled"):
            continue
        if str(key.get("keyType") or "USER_MANAGED").upper() != "USER_MANAGED":
            continue
        created = parse_instant(key.get("validAfterTime"))
        if created is None:
            continue
        age_days = (ref - created).days
        if age_days <= max_age_days:
            continue
        key_id = str(key.get("name") or "").rsplit("/", 1)[-1]
        issues.append(ConfigIssue(
            code="dormant_service_credential",
            subject=f"key {key.get('serviceAccount')} · {key_id[:8]}",
            app="gcp",
            severity="high",
            step_kind="app_state",
            item=f"in {project}; user-managed key is {age_days}d old (over {max_age_days}d)",
            raw=raw_json({"project": project, "key": key}),
        ))
    return issues


def _binding_raw(scope: str | None, role: str, bindings: list[dict[str, Any]]) -> str:
    """The bindings for this role exactly as getIamPolicy returned them."""
    return raw_json({"resource": scope, "role": role, "bindings": bindings})


def _member_raw(source: object, group: str, email: str, derived: bool) -> str | None:
    reader = getattr(source, "member_raw", None)
    return reader(group, email, derived) if callable(reader) else None


def _build(settings: Settings, capabilities: Mapping[str, object]) -> GcpPlugin:
    import muster.connectors.gcp as _gcp_pkg

    groups = cast(GroupDirectory, capabilities[GROUP_DIRECTORY])
    expansion = cast(GroupExpansion | None, capabilities.get(GROUP_EXPANSION))
    connector = GcpConnector(_gcp_pkg.google_token(settings, scopes=GCP_SCOPES))
    effective_on = bool(plugin_setting(settings, "gcp_effective_access"))
    org = str(plugin_setting(settings, "google_organization") or "")
    # Role reads, Policy Troubleshooter and workforce pool reads refuse
    # cloud-platform.read-only (found against a live tenant): they get their own
    # token with the full scope only when an opt-in feature needs it.
    full = (
        GcpConnector(_gcp_pkg.google_token(settings, scopes=[CLOUD_PLATFORM_SCOPE]))
        if (effective_on or org)
        else connector
    )
    effective = EffectiveAccess(full) if effective_on else None
    federation = FederationSetup(full, org, capabilities.get(DIRECTORY))
    return GcpPlugin(
        connector,
        groups,
        expansion,
        effective,
        federation,
        organization=org,
        asset_connector=full,
        max_credential_age_days=int(getattr(settings, "service_credential_max_age_days", 180)),
        workspace_domain=str(plugin_setting(settings, "google_workspace_domain") or ""),
        bigquery_audit=bool(plugin_setting(settings, "gcp_bigquery_audit")),
    )


def remedy(context: RemedyContext) -> Remedy | None:
    """Fix steps for Google Cloud IAM and federation (design critique, Next 10)."""
    if context.app != "gcp":
        return None
    if context.hop_kind == "iam_binding":
        return Remedy(
            steps=(
                "In the Google Cloud console, open IAM for the project or folder of this baseline.",
                "Check that the affected group has the role that the baseline expects. Add the binding, "
                "or correct the role, with your normal change process.",
            ),
            console_url="https://console.cloud.google.com/iam-admin/iam",
            console_label="Open IAM in Google Cloud",
        )
    if context.hop_kind == "effective_access":
        return Remedy(
            steps=(
                "In the Google Cloud console, open IAM for the project or folder and look for the role "
                "that the step names. Policy Troubleshooter shows which bindings Google reads.",
                "Add the affected group to a binding of this role, or correct the binding, "
                "with your normal change process.",
            ),
            console_url="https://console.cloud.google.com/iam-admin/troubleshooter",
            console_label="Open Policy Troubleshooter",
        )
    if context.hop_kind == "federation_config":
        return Remedy(
            steps=(
                "In the Google Cloud console, open Workforce Identity Federation and the pool that the step names.",
                "Make sure that one provider is active and maps google.groups from the groups that the "
                "identity provider sends, then sign in again as a test user.",
            ),
            console_url="https://console.cloud.google.com/iam-admin/workforce-identity-pools",
            console_label="Open Workforce Identity Federation",
        )
    if context.hop_kind == "federation":
        return Remedy(
            steps=(
                "In the Google Cloud console, open the workforce identity pool that the identity provider uses.",
                "Check the attribute mapping and the provider status, then sign in again as a test user.",
            ),
        )
    return None


def _chain(target: GrantTarget) -> str:
    return "GCP federation" if target.path == "federation" else "group → GCP IAM"


def _pushed(target: GrantTarget) -> bool:
    # The group path reads a Google group that the IdP pushes; federation reads none.
    return target.path != "federation"


PLUGIN = PluginSpec(
    id="gcp",
    app_labels={"gcp": "Google Cloud (GCP)"},
    finding_types=GCP_FINDING_TYPES,
    finding_catalog=str(Path(__file__).resolve().parent.parent.parent / "checks" / "gcp"),
    settings_defaults={"google_service_account_file": "", "google_service_account_json": "", "google_workspace_domain": "",
                       "gcp_effective_access": False, "google_organization": "", "gcp_bigquery_audit": True},
    optional_settings=("gcp_effective_access", "google_organization", "gcp_bigquery_audit"),
    live_preset=True,
    tiers={"gcp": "medium"},
    chain_label=_chain,
    pushed=_pushed,
    setting_labels={"google_service_account_file": "Service account key file", "google_service_account_json": "Service account key (JSON)",
                    "gcp_effective_access": "Check effective access (Policy Troubleshooter)",
                    "google_organization": "Google Cloud organization id"},
    remedy=remedy,
    provides=frozenset({"app:gcp"}),
    requires=frozenset({GROUP_DIRECTORY}),
    requires_settings=("google_service_account_file",),
    setting_alternatives=(("google_service_account_file", "google_service_account_json"),),
    secret_settings=("google_service_account_json",),
    description="GCP IAM bindings and Workforce Identity Federation; needs a group directory.",
    label="Google Cloud IAM",
    capabilities=(
        CapabilityInfo("credential", "Service account", "the key is valid and can mint tokens",
                       "cloud-platform.read-only"),
        CapabilityInfo("bindings", "IAM policy bindings", "the role is bound to the group or principal",
                       "resourcemanager.projects.getIamPolicy on each scope"),
        CapabilityInfo("group_path", "Group path to verified_at_app",
                       "effective access via expanded group membership",
                       "a plugin providing group expansion (e.g. Workspace)"),
        CapabilityInfo("effective_access", "Effective access",
                       "Google says the person holds the role, with parent policies and nested groups",
                       "gcp_effective_access on; roles/iam.securityReviewer, "
                       "groups read admin privilege, Policy Troubleshooter API, cloud-platform scope "
                       "(no read-only scope exists for these calls; the IAM roles allow reads only)", optional=True),
        CapabilityInfo("keys", "Keys and who made them",
                       "service account keys and API keys that people who left made",
                       "roles/iam.securityReviewer, roles/logging.viewer, roles/serviceusage.apiKeysViewer",
                       optional=True),
        CapabilityInfo("federation_config", "Federation setup",
                       "the pool exists and has an active provider that maps google.groups",
                       "roles/iam.securityReviewer (providers list), cloud-platform scope; the organization id "
                       "adds the pool state and its session length"),
        CapabilityInfo("federation_usage", "Federation usage",
                       "a federated principal actually used the binding",
                       "STS Data Access logs (not read yet)", optional=True),
        CapabilityInfo("direct_bindings", "Direct user bindings",
                       "every user: IAM binding across the organization, folders, and projects",
                       "roles/cloudasset.viewer (cloudasset.assets.searchAllIamPolicies) and google_organization",
                       optional=True),
    ),
    factory=_build,
    status_sources=(
        StatusSource(app="gcp", format="google_incidents", url="https://status.cloud.google.com/incidents.json"),
    ),
)
