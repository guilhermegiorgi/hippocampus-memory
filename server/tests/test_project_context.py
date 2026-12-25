"""A new session can recover project state without loading the whole base."""

import pytest

from hippocampus_memory.domain.notes import render_note


@pytest.fixture
def project_notes(base_root):
    """Use existing Markdown shapes, including a decision linked only by supersedes."""
    def write(path, kind, body, **fields):
        target = base_root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            render_note(target.stem, kind, {"aliases": [], "author": "guilherme", **fields}, body),
            encoding="utf8",
        )

    write("entities/projects/dispatch.md", "project", "# Dispatch\n\nTrack freight. [[old-plan]]")
    write(
        "workstreams/active/dispatch-rollout.md",
        "workstream",
        "# Rollout\n\nDeploy [[dispatch]].\n\n"
        "**State (2026-12-03):** Ready for QA.\n\n"
        "**State (2026-12-01):** Drafted.\n\n**Open:** Ask QA.",
        status="active",
        repos=["/demo/dispatch"],
    )
    write("knowledge/decisions/old-plan.md", "decision", "# Old plan\n\nNightly batch.")
    write(
        "knowledge/decisions/new-plan.md",
        "decision",
        "# New plan\n\nProcess arrivals as events.",
        supersedes=["old-plan"],
    )
    write(
        "knowledge/decisions/final-plan.md",
        "decision",
        "# Final plan\n\nDeduplicate each arrival.",
        supersedes=["new-plan"],
    )
    for task, status, extra in [
        ("qa-check", "doing", {"workstream": "dispatch-rollout"}),
        ("rollout-review", "open", {"scope": "/demo/dispatch"}),
        ("completed", "done", {"workstream": "dispatch-rollout"}),
        ("other-project", "open", {"workstream": "dispatch-rollout", "scope": "/demo/other"}),
        ("unrelated", "open", {}),
    ]:
        write(
            f"workstreams/tasks/{task}.md",
            "task",
            f"# {task}\n\nTask description.",
            assignee="guilherme",
            status=status,
            **extra,
        )

    return write


def test_project_context_returns_sources_current_state_and_related_work(service, project_notes):
    context = service.get_project_context("dispatch")

    assert context["project"]["id"] == "dispatch"
    assert context["project"]["path"] == "entities/projects/dispatch.md"
    assert context["workstreams"][0]["id"] == "dispatch-rollout"
    assert context["workstreams"][0]["state"] == {
        "date": "2026-12-03",
        "time": None,
        "text": "Ready for QA.",
        "next": None,
        "open": None,
    }
    assert {task["id"] for task in context["open_tasks"]} == {"qa-check", "rollout-review"}
    assert [decision["id"] for decision in context["decisions"]] == ["final-plan"]
    assert not context["truncated"]
    assert "guide" not in context


def test_project_context_by_workstream_is_bounded(service, project_notes):
    result = service.get_project_context("dispatch-rollout", limit=1)
    assert result["project"]["id"] == "dispatch-rollout"
    assert len(result["open_tasks"]) == 1
    assert result["truncated"]


@pytest.mark.anyio
async def test_project_context_rest_requires_a_token_and_looks_up_exact_id(client, project_notes):
    endpoint = "/v1/projects/dispatch/context"
    assert (await client.get(endpoint, headers={"Authorization": ""})).status_code == 401
    response = await client.get(endpoint, params={"limit": 1})
    assert response.status_code == 200
    assert response.json()["project"]["id"] == "dispatch"
    assert response.json()["truncated"]
    missing = await client.get("/v1/projects/dispat/context")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_shared_workstream_without_repos_does_not_route_scoped_tasks_to_a_project(
    service, project_notes
):
    write = project_notes
    write("entities/projects/fieldwork.md", "project", "# Fieldwork\n\nPlan visits.")
    write(
        "workstreams/active/shared-work.md",
        "workstream",
        "# Shared work\n\nTrack [[fieldwork]] and [[dispatch]].",
        status="active",
    )
    for task, scope, body in [
        ("another-project-task", "/demo/warehouse", "Only belongs to the other project."),
        ("linked-fieldwork-task", "/demo/fieldwork", "For [[fieldwork]]."),
        ("unscoped-task", None, "Work shared in this front."),
    ]:
        fields = {"scope": scope} if scope else {}
        write(
            f"workstreams/tasks/{task}.md",
            "task",
            f"# {task}\n\n{body}",
            status="open",
            workstream="shared-work",
            **fields,
        )

    project = service.get_project_context("fieldwork")
    assert {t["id"] for t in project["open_tasks"]} == {"linked-fieldwork-task", "unscoped-task"}

    workstream = service.get_project_context("shared-work")
    assert {t["id"] for t in workstream["open_tasks"]} == {
        "another-project-task", "linked-fieldwork-task", "unscoped-task",
    }
