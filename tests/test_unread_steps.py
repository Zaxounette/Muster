"""D4: no step says "ok" without reading anything."""

from __future__ import annotations

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.connectors.base import NON_VERDICT_KINDS
from muster.evaluate import evaluate


def test_the_federation_session_is_not_read_and_does_not_decide():
    results = [r for r in evaluate(get_spec(), DemoDataWorld()) if r.chain and "federation" in r.chain.lower()]
    assert results
    for result in results:
        session = [h for h in result.hops if h.name == "Federation session"]
        assert session and all(h.status == "unk" and h.kind == "federation_session" for h in session)
        assert all("token" not in (h.evidence or "") or h.evidence == "not read" for h in session)
    assert "federation_session" in NON_VERDICT_KINDS
    # The binding still decides: a federation grant with a good binding is conformant.
    assert any(r.result == "conformant" for r in results)


def test_the_profile_step_says_what_it_read():
    hops = [h for r in evaluate(get_spec(), DemoDataWorld()) for h in r.hops if h.kind == "hr_attribute"]
    assert hops and all(h.name == "Profile attributes" and h.evidence == "Okta profile attributes"
                        for h in hops)
