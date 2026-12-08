"""Tests for the graph of links: its shape, its measures, REST, MCP and the page."""

from pathlib import Path

import pytest

from hippocampus_memory.domain.errors import BadRequestError, NotFoundError
from hippocampus_memory.domain.graph import Graph, GraphNote

pytestmark = pytest.mark.anyio

NO_TOKEN = {"Authorization": ""}


def note(note_id, links=(), note_type="fact", path=None, tags=()):
    return GraphNote(
        id=note_id,
        type=note_type,
        title=note_id.title(),
        path=path or f"knowledge/facts/{note_id}.md",
        links=tuple(links),
        tags=tuple(tags),
    )


def sample() -> Graph:
    """a -> b -> c, d -> b, e alone, f -> a ghost id, g <-> h apart."""
    return Graph(
        [
            note("a", ["b"]),
            note("b", ["c", "b"]),
            note("c"),
            note("d", ["b"], note_type="org", path="entities/orgs/d.md"),
            note("e"),
            note("f", ["ghost"]),
            note("g", ["h"], tags=["agro"]),
            note("h", ["g"], tags=["agro"]),
        ]
    )


def test_only_links_to_existing_notes_are_edges():
    graph = sample().to_dict()

    edges = {(e["source"], e["target"]) for e in graph["edges"]}
    assert edges == {("a", "b"), ("b", "c"), ("d", "b"), ("g", "h"), ("h", "g")}
    assert graph["count"] == {"nodes": 8, "edges": 5}


def test_a_node_carries_its_degrees_and_group():
    nodes = {n["id"]: n for n in sample().to_dict()["nodes"]}

    assert (nodes["b"]["links_in"], nodes["b"]["links_out"]) == (2, 1)
    assert nodes["b"]["group"] == nodes["a"]["group"] == 0
    assert nodes["g"]["group"] == 1
    assert nodes["e"]["group"] == -1


def test_the_neighbourhood_follows_links_in_both_directions():
    graph = sample()

    assert graph.reach("c", 1) == {"c": 0, "b": 1}
    assert graph.reach("c", 2) == {"c": 0, "b": 1, "a": 2, "d": 2}
    answer = graph.to_dict(graph.reach("c", 1))
    assert {n["id"]: n["distance"] for n in answer["nodes"]} == {"c": 0, "b": 1}
    assert answer["edges"] == [{"source": "b", "target": "c"}]


def test_types_restrict_the_nodes_and_the_edges_between_them():
    answer = sample().to_dict(note_types=["org"])

    assert [n["id"] for n in answer["nodes"]] == ["d"]
    assert answer["edges"] == []


def test_the_metrics_name_orphans_hubs_and_broken_links():
    metrics = sample().metrics()

    assert [n["id"] for n in metrics["orphans"]["notes"]] == ["e", "f"]
    assert metrics["orphans"]["count"] == 2
    assert metrics["hubs"][0] == {
        "id": "b",
        "type": "fact",
        "title": "B",
        "path": "knowledge/facts/b.md",
        "links_in": 2,
        "links_out": 1,
    }
    assert metrics["broken_links"] == {"count": 1, "links": [{"from": "f", "to": "ghost"}]}
    assert metrics["notes"] == 8
    assert metrics["links"] == 5


def test_the_metrics_cluster_by_type_folder_and_tag():
    clusters = sample().metrics()["clusters"]

    facts = next(c for c in clusters["by_type"] if c["label"] == "fact")
    assert facts == {
        "label": "fact",
        "notes": 7,
        "links_inside": 4,
        "links_outside": 0,
        "orphans": 2,
    }
    org = next(c for c in clusters["by_type"] if c["label"] == "org")
    assert (org["links_inside"], org["links_outside"]) == (0, 1)
    assert {c["label"] for c in clusters["by_folder"]} == {"knowledge/facts", "entities/orgs"}
    assert clusters["by_tag"] == [
        {"label": "agro", "notes": 2, "links_inside": 2, "links_outside": 0, "orphans": 0}
    ]


def test_connected_groups_leave_out_orphans_and_sort_by_size():
    groups = sample().metrics()["groups"]

    assert groups["count"] == 2
    assert [g["size"] for g in groups["largest"]] == [4, 2]


def test_an_empty_graph_has_empty_measures():
    metrics = Graph([]).metrics()

    assert metrics["notes"] == 0
    assert metrics["density"] == 0.0
    assert metrics["hubs"] == []


# -- The service ---------------------------------------------------------------


@pytest.fixture
def populated(service, owner):
    service.write_note(owner, "acme", "org", "# Acme\n\nA client.")
    service.write_note(
        owner, "renewal", "workstream", "# Renewal\n\nWith [[acme]].", fields={"status": "active"}
    )
    service.write_note(owner, "lonely", "fact", "# Lonely\n\nNobody links here.")
    return service


def test_the_service_returns_the_whole_graph(populated):
    answer = populated.get_graph()

    ids = {n["id"] for n in answer["nodes"]}
    assert {"acme", "renewal", "lonely"} <= ids
    assert {"source": "renewal", "target": "acme"} in answer["edges"]


def test_the_service_returns_the_neighbourhood_of_a_note(populated):
    answer = populated.get_graph("acme", depth=1)

    assert answer["center"] == "acme"
    assert {n["id"] for n in answer["nodes"]} == {"acme", "renewal"}


def test_the_service_refuses_a_note_that_does_not_exist(populated):
    with pytest.raises(NotFoundError):
        populated.get_graph("nope")


@pytest.mark.parametrize("depth", [0, 7])
def test_the_service_refuses_a_depth_out_of_range(populated, depth):
    with pytest.raises(BadRequestError):
        populated.get_graph("acme", depth=depth)


def test_the_service_refuses_an_unknown_type(populated):
    with pytest.raises(BadRequestError):
        populated.get_graph(types=["spaceship"])


def test_the_service_measures_the_base(populated):
    metrics = populated.graph_metrics()

    assert "lonely" in [n["id"] for n in metrics["orphans"]["notes"]]
    assert metrics["hubs"][0]["id"] == "acme"


def test_the_service_sees_a_link_to_a_missing_note_written_outside_it(populated, base_root: Path):
    (base_root / "knowledge" / "facts").mkdir(parents=True, exist_ok=True)
    (base_root / "knowledge" / "facts" / "dangling.md").write_text(
        "---\nid: dangling\ntype: fact\n---\n# Dangling\n\nSee [[ghost]].\n", encoding="utf-8"
    )

    metrics = populated.graph_metrics()

    assert {"from": "dangling", "to": "ghost"} in metrics["broken_links"]["links"]


def test_tags_and_domain_in_the_frontmatter_become_clusters(populated, base_root: Path):
    (base_root / "knowledge" / "facts").mkdir(parents=True, exist_ok=True)
    (base_root / "knowledge" / "facts" / "soy.md").write_text(
        "---\nid: soy\ntype: fact\ndomain: agro\ntags: [safra, agro]\n---\n# Soy\n\nText.\n",
        encoding="utf-8",
    )

    labels = {c["label"] for c in populated.graph_metrics()["clusters"]["by_tag"]}

    assert labels == {"agro", "safra"}


# -- REST, MCP and the page -----------------------------------------------------


async def test_rest_serves_the_graph_and_its_metrics(client):
    await client.put("/v1/notes/acme", json={"type": "org", "body": "# Acme\n\nA client."})
    await client.put(
        "/v1/notes/renewal",
        json={
            "type": "workstream",
            "body": "# Renewal\n\nWith [[acme]].",
            "fields": {"status": "active"},
        },
    )

    whole = await client.get("/v1/graph")
    near = await client.get("/v1/graph", params={"note": "acme", "depth": 1, "type": "org"})
    metrics = await client.get("/v1/graph/metrics", params={"top": 3})

    assert whole.status_code == 200
    assert {"source": "renewal", "target": "acme"} in whole.json()["edges"]
    assert [n["id"] for n in near.json()["nodes"]] == ["acme"]
    assert metrics.json()["hubs"][0]["id"] == "acme"


async def test_rest_answers_clearly_to_bad_arguments(client):
    assert (await client.get("/v1/graph", params={"note": "nope"})).status_code == 404
    assert (await client.get("/v1/graph", params={"depth": 99})).status_code == 400
    assert (await client.get("/v1/graph/metrics", params={"top": 0})).status_code == 400


async def test_the_graph_data_needs_a_token(client):
    assert (await client.get("/v1/graph", headers=NO_TOKEN)).status_code == 401
    assert (await client.get("/v1/graph/metrics", headers=NO_TOKEN)).status_code == 401


async def test_the_page_opens_without_a_token_and_holds_no_data(client):
    await client.put("/v1/notes/acme", json={"type": "org", "body": "# Acme\n\nA client."})

    response = await client.get("/graph", headers=NO_TOKEN)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "default-src 'none'" in response.headers["content-security-policy"]
    assert "/v1/graph" in response.text
    assert "Acme" not in response.text


async def test_the_mcp_tools_return_the_graph(service, owner):
    from fastmcp import Client

    from hippocampus_memory.api.identity import RequestIdentity
    from hippocampus_memory.api.mcp import build_mcp

    service.write_note(owner, "acme", "org", "# Acme\n\nA client.")
    service.write_note(
        owner, "renewal", "workstream", "# Renewal\n\nWith [[acme]].", fields={"status": "active"}
    )
    async with Client(build_mcp(service, RequestIdentity(None, fallback=owner))) as mcp_client:
        graph = await mcp_client.call_tool("get_graph", {"note_id": "acme", "depth": 1})
        metrics = await mcp_client.call_tool("graph_metrics", {"top": 2})

    assert {n["id"] for n in graph.data["nodes"]} == {"acme", "renewal"}
    assert metrics.data["hubs"][0]["id"] == "acme"


def test_the_service_leaves_out_excluded_types(populated):
    answer = populated.get_graph(exclude_types=["workstream"])

    ids = {n["id"] for n in answer["nodes"]}
    assert "renewal" not in ids
    assert {"acme", "lonely"} <= ids
    assert answer["edges"] == []


def test_the_service_refuses_an_unknown_excluded_type(populated):
    with pytest.raises(BadRequestError):
        populated.get_graph(exclude_types=["nope"])


async def test_rest_excludes_types_separated_by_commas(client):
    await client.put("/v1/notes/acme", json={"type": "org", "body": "# Acme\n\nA client."})
    renewal = await client.put(
        "/v1/notes/renewal",
        json={
            "type": "workstream",
            "body": "# Keep Acme in 2027\n\nWith [[acme]].",
            "fields": {"status": "active"},
        },
    )

    answer = await client.get("/v1/graph", params={"exclude_type": "workstream,fact"})

    assert renewal.status_code == 200
    assert [w["code"] for w in renewal.json()["warnings"]] == ["workstream-title"]
    assert answer.status_code == 200
    assert "renewal" not in {n["id"] for n in answer.json()["nodes"]}
    bad = await client.get("/v1/graph", params={"exclude_type": "nope"})
    assert bad.status_code == 400
