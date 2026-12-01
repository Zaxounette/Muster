"""#61: attribute names from the profile schema, the publish check, missing values, the warning."""

from __future__ import annotations

import httpx
import pytest
import yaml
from sqlalchemy import delete

from muster import attributes, specstore
from muster.config import settings
from muster.connectors.base import ConnectorError, Person
from muster.connectors.okta import OktaConnector
from muster.db import get_session_factory
from muster.models import Watermark


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def _schema(base: list[str], custom: list[str]) -> dict:
    return {"definitions": {"base": {"properties": {n: {"title": n} for n in base}},
                            "custom": {"properties": {n: {"title": n} for n in custom}}}}


def test_okta_attribute_names_include_custom_attributes_of_every_user_type():
    """Base and custom attributes, of the default type and of a custom user type."""
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/meta/types/user":
            return httpx.Response(200, json=[
                {"name": "user", "default": True,
                 "_links": {"schema": {"href": "https://acme.okta.test/api/v1/meta/schemas/user/osc1"}}},
                {"name": "contractor", "default": False,
                 "_links": {"schema": {"href": "https://acme.okta.test/api/v1/meta/schemas/user/osc2"}}}])
        if path == "/api/v1/meta/schemas/user/osc1":
            return httpx.Response(200, json=_schema(["department", "email"], ["region", "hireDate"]))
        if path == "/api/v1/meta/schemas/user/osc2":
            return httpx.Response(200, json=_schema(["department"], ["agency"]))
        raise AssertionError(path)

    okta = OktaConnector("https://acme.okta.test", "token", client=_client(handler))
    assert okta.attribute_names() == ["agency", "department", "email", "hireDate", "region"]


def test_okta_attribute_names_fall_back_to_the_default_schema_and_report_a_refusal():
    def default_only(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/meta/types/user":
            return httpx.Response(403, json={"errorSummary": "no permission"})
        if request.url.path == "/api/v1/meta/schemas/user/default":
            return httpx.Response(200, json=_schema(["department"], ["costCenterCode"]))
        raise AssertionError(request.url.path)

    okta = OktaConnector("https://acme.okta.test", "token", client=_client(default_only))
    assert okta.attribute_names() == ["costCenterCode", "department"]

    def refused(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"errorSummary": "You do not have permission to perform the requested action"})

    okta = OktaConnector("https://acme.okta.test", "token", client=_client(refused))
    with pytest.raises(ConnectorError, match="HTTP 403 .You do not have permission"):
        okta.attribute_names()


class _World:
    def __init__(self, names=None, error=None, people=()):
        self._names, self._error, self._people = names, error, list(people)

    def attribute_schemas(self):
        world = self

        class Reader:
            def attribute_names(self):
                if world._error:
                    raise ConnectorError(world._error)
                return world._names

        return [("okta", Reader())]

    def people(self):
        return self._people


@pytest.fixture()
def db():
    session = get_session_factory()()
    yield session
    session.execute(delete(Watermark).where(Watermark.key == f"attributes:{settings.tenant}"))
    session.commit()
    session.close()


def test_refresh_keeps_the_last_good_list_when_a_read_fails(db):
    first = attributes.refresh(db, _World(names=["region", "department", "Department2"]))
    assert first.names == ("department", "Department2", "region") and first.known and first.error is None
    failed = attributes.refresh(db, _World(error="Okta did not give the profile schema: HTTP 403"))
    assert failed.names == first.names and failed.known and "HTTP 403" in failed.error
    assert attributes.stored(db).error == failed.error
    none = attributes.refresh(db, object())
    assert none.error == "no connector reads a profile schema"


def test_publish_refuses_an_attribute_that_is_not_in_the_schema(client, db):
    from muster.spec import when_attributes

    live = client.get("/api/v1/spec").json()
    data = yaml.safe_load(live["yaml"])
    used = sorted({a for b in data["baselines"] for a in when_attributes(b["when"])}, key=str.casefold)
    attributes.refresh(db, _World(names=used))
    data["baselines"][0]["when"] = 'favouriteColour == "blue"'
    refused = client.put("/api/v1/spec", json={"yaml": specstore.dump(data), "reason": "Test an unknown attribute"})
    assert refused.status_code == 422
    assert "favouriteColour" in refused.json()["detail"] and "Refresh attributes" in refused.json()["detail"]
    # The schema list is what the editor shows.
    body = client.get("/api/v1/baselines/attributes").json()
    assert body["names"] == used and body["known"] is True and body["source"] == "okta"


def test_the_attribute_list_endpoint_reads_once_and_refresh_reads_again(client, db):
    body = client.get("/api/v1/baselines/attributes").json()
    assert set(body) == {"names", "read_at", "source", "error", "known"}
    refreshed = client.post("/api/v1/baselines/attributes/refresh")
    assert refreshed.status_code == 200 and set(refreshed.json()) == set(body)


def test_attribute_missing_is_a_row_per_person_who_lacks_a_value():
    from muster.evaluate import attribute_missing_issues
    from muster.spec import Baseline, Spec

    spec = Spec(tenant="7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e", baselines=(Baseline(id="emea", when='region == "EMEA"', grants=()),),
                sla_minutes=60, raw={})
    people = [Person("p1", "Ana", "ana@acme.test", "active", {"region": "EMEA"}),
              Person("p2", "Bo", "bo@acme.test", "active", {"region": None}),
              Person("p3", "Cy", "cy@acme.test", "active", {}),
              Person("p4", "Di", "di@acme.test", "deprovisioned", {})]
    [(plugin, issue)] = attribute_missing_issues(spec, _World(people=people))
    assert plugin == "directory" and issue.code == "attribute_missing" and issue.people == ("p2", "p3")
    assert issue.subject == "attribute region" and "emea" in issue.item
