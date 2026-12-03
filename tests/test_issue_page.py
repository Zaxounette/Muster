"""M4: the issue page says what happened in 3 sentences and gives one fix list."""

from __future__ import annotations

import re

from muster.groups import LAST_STEP
from muster.titles import MAX_FIX_STEPS, human_age, one_fix


def _issues(client):
    out = []
    for issues in ("breaks", "risks"):
        for g in client.get("/api/v1/finding-groups", params={"issues": issues}).json()["groups"]:
            out.append(client.get(f"/api/v1/finding-groups/{g['id']}").json())
    return out


def test_what_happened_and_one_fix_on_every_issue(client):
    pages = _issues(client)
    assert pages
    for page in pages:
        sentences = page["what_happened"]
        assert len(sentences) == 1, sentences
        text = " ".join(sentences)
        # Never the step's status line, a "Z" time, ages/counts, or the IdP shorthand (D5, C3, C1).
        assert "healthy since" not in text and not re.search(r"\d{2}:\d{2}Z", text) and "IdP" not in text
        assert not re.search(r"\b(Found|This started|It affects)\b", text)
        fix = page["fix"]
        assert 1 <= len(fix) <= MAX_FIX_STEPS and fix[-1] == LAST_STEP
        assert len(set(fix)) == len(fix)
    push = next(p for p in pages if p["kind"] == "systemic")
    assert push["app"] == "idp"
    assert push["what_happened"][0] == "Okta failed to push this group."
    if push["group"]:
        assert push["group"] not in " ".join(push["what_happened"])
    assert all(m["detail"] for m in push["members"])
    assert any("Push Groups" in step for step in push["fix"])
    # Plugin steps for this issue win; the check's general steps are not added (D4).
    for step in push["finding_type"]["fix"]:
        assert step not in push["fix"]


def test_the_fix_rules():
    assert one_fix({"steps": ["A", "B", LAST_STEP]}, ["C"], LAST_STEP) == ["A", "B", LAST_STEP]
    assert one_fix(None, ["C", "D", "C"], LAST_STEP) == ["C", "D", LAST_STEP]
    many = [f"S{i}" for i in range(9)]
    assert one_fix({"steps": many}, None, LAST_STEP) == ["S0", "S1", "S2", "S3", LAST_STEP]
    assert one_fix(None, None, LAST_STEP) == [LAST_STEP]
    assert (human_age(5), human_age(134), human_age(120), human_age(4 * 24 * 60)) == ("5 min", "2 h 14 min", "2 h", "4 days")
