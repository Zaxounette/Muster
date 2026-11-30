"""Grant ids: two targets on one group stay apart (found live, 2026-11-17)."""

from __future__ import annotations

from muster.evaluate import find_target, grant_id, parse_grant_id
from muster.spec import Baseline, GrantTarget

LOGS = GrantTarget(app="gcp", group="eng-platform", path="federation", binding="roles/logging.viewer",
                   scope="projects/p", pool="bw-test")
MONITORING = GrantTarget(app="gcp", group="eng-platform", path="federation",
                         binding="roles/monitoring.viewer", scope="projects/p", pool="bw-test")
WORKSPACE = GrantTarget(app="workspace", group="eng-platform", role="member")


def test_two_bindings_on_one_group_get_two_ids():
    baseline = Baseline(id="eng", when="true", grants=(LOGS, MONITORING, WORKSPACE))
    a, b = grant_id("t", baseline, LOGS, "u1"), grant_id("t", baseline, MONITORING, "u1")
    assert a != b
    assert a == "t:eng:gcp:federation:eng-platform:roles/logging.viewer@projects/p@bw-test:u1"
    # A target alone on its group keeps the old id, so its history goes on.
    assert grant_id("t", baseline, WORKSPACE, "u1") == "t:eng:workspace:auto:eng-platform:u1"
    assert grant_id("t", Baseline(id="eng", when="true", grants=(LOGS,)), LOGS, "u1") == \
        "t:eng:gcp:federation:eng-platform:u1"


def test_parse_and_find_the_target():
    baseline = Baseline(id="eng", when="true", grants=(LOGS, MONITORING, WORKSPACE))
    for target in baseline.grants:
        gid = grant_id("t", baseline, target, "u1")
        parsed = parse_grant_id(gid)
        assert (parsed[0], parsed[1], parsed[2], parsed[3], parsed[5]) == \
            ("eng", target.app, target.path, target.group, "u1")
        assert find_target(baseline.grants, gid) is target
    # An old id (no key) still finds a target that is alone on its group.
    assert find_target((LOGS,), "t:eng:gcp:federation:eng-platform:u1") is LOGS
