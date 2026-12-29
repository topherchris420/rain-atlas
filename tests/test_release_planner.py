import json

from test_release_board import FIXTURE

from rain_atlas.cli import main
from rain_atlas.observatory.release_planner import (
    Approval,
    ChangeRequest,
    Completion,
    Evidence,
    ReleasePlanner,
    Status,
    WorkPackage,
    revised_baseline,
)


def example():
    build = WorkPackage("build", "Build artifact", "r1", ("test",))
    release = WorkPackage("release", "Review release", "r1", ("human",), ("build",))
    parallel = WorkPackage("docs", "Review docs", "r1", ("lint",))
    return (
        ReleasePlanner(
            (build, release, parallel),
            reviewers={
                "dana": frozenset({"engineering", "release"}),
                "lee": frozenset({"release"}),
            },
        ),
        build,
    )


def test_stale_evidence_and_parallel_suggestions_do_not_write_audit():
    planner, _ = example()
    evidence = (
        Evidence("build", "test", "old", Status.READY),
        Evidence("docs", "lint", "r1", Status.READY),
    )
    assert planner.evaluate_readiness("build", iter(evidence), ()).status is Status.UNKNOWN
    assert planner.suggest_reprioritization("release", iter(evidence), ()) == ("docs",)
    assert planner.audit == ()


def test_completions_are_bound_to_plan_revision():
    planner, _ = example()
    evidence = (Evidence("release", "human", "r1", Status.READY),)
    old = Completion("build", "r1", "other-plan")
    assert planner.evaluate_readiness("release", evidence, (old,)).status is Status.BLOCKED
    current = Completion("build", "r1", planner.plan_revision)
    assert planner.evaluate_readiness("release", evidence, (current,)).status is Status.READY


def test_approvals_are_independent_proposal_bound_and_applied_once():
    planner, build = example()
    old_revision = planner.plan_revision
    request = ChangeRequest("change", old_revision, revised_baseline(build, "r2"))
    owner = Approval("dana", "engineering", request.proposal_id)
    self_approval = Approval("dana", "release", request.proposal_id)
    stale = Approval("lee", "release", "old-proposal")
    assert not planner.apply_change_request(request, (owner, self_approval)).applied
    assert not planner.apply_change_request(request, (owner, stale)).applied
    assert planner.plan_revision == old_revision
    other = Approval("lee", "release", request.proposal_id)
    assert planner.apply_change_request(request, (owner, other)).applied
    assert planner.plan_revision != old_revision
    assert not planner.apply_change_request(request, (owner, other)).applied
    record, latest = (json.loads(entry) for entry in planner.audit[-2:])
    assert latest["previous"] == record["digest"]
    assert latest["at"].endswith("+00:00")


def test_invalid_change_keeps_original_plan_even_with_approvals():
    planner, build = example()
    revision = planner.plan_revision
    request = ChangeRequest("cycle", revision, revised_baseline(build, "r2", dependencies=("release",)))
    approvals = [
        Approval(name, role, request.proposal_id)
        for name, role in [("dana", "engineering"), ("lee", "release")]
    ]
    result = planner.apply_change_request(request, approvals)
    assert not result.applied
    assert "cycle" in result.reason
    assert planner.plan_revision == revision


def test_replay_cli_does_not_infer_human_approval(capsys):
    args = ["observatory", "release-plan", str(FIXTURE), "--snapshot", "2"]
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ci_verdict"] == "ready"
    assert result["authorization"] == "not evaluated"
    assert result["readiness"][-1]["package_id"] == "review-release"
    assert result["readiness"][-1]["status"] == "unknown"
