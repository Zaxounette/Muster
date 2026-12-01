"""Text is shown exactly as written (no rewriting), names the IdP where code composes it, no Z times."""

from __future__ import annotations

import re

from muster.finding_types import CORE_FILE
from muster.rego.metadata import parse_rego_file


def test_catalog_text_is_returned_exactly_as_written(client):
    written = {m.id: m for m in (parse_rego_file(p) for p in sorted(CORE_FILE.glob("*.rego")))}
    shown = {t["id"]: t for t in client.get("/api/v1/finding-types", params={"all": "true"}).json()["types"]}
    for type_id, meta in written.items():
        assert shown[type_id]["title"] == meta.title, type_id
        assert shown[type_id]["fix"] == list(meta.fix), type_id


def test_composed_text_names_the_identity_provider(client):
    groups = client.get("/api/v1/finding-types").json()["groups"]
    assert {g["id"]: g["title"] for g in groups}["limits"] == "Okta limits"


def test_the_api_names_the_identity_provider(client):
    assert client.get("/api/v1/setup").json()["idp_name"] == "Okta"
    # No bare "IdP" in shown text (GLOSSARY); plugin and catalog text may say "the identity provider".
    bad = re.compile(r"\bIdP\b|\d{2}:\d{2}Z")
    for issues in ("breaks", "risks"):
        for g in client.get("/api/v1/finding-groups", params={"issues": issues}).json()["groups"]:
            page = client.get(f"/api/v1/finding-groups/{g['id']}").json()
            texts = [page["title"], page["line"], *page["what_happened"], *page["fix"],
                     page["root"]["name"], page["root"]["detail"] or "", page["root"]["note"] or ""]
            texts += [m["detail"] or "" for m in page["members"]]
            assert not [t for t in texts if bad.search(t)], [t for t in texts if bad.search(t)]
    grant = client.get("/api/v1/grants", params={"limit": 1}).json()["grants"][0]
    hops = client.get(f"/api/v1/grants/{grant['id']}").json()["hops"]
    assert not [h["name"] for h in hops if bad.search(h["name"])]
    types = client.get("/api/v1/finding-types").json()
    rows = types["types"] if isinstance(types, dict) else types
    assert not [t["title"] for t in rows if bad.search(t["title"])]
