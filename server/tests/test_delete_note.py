"""Deleting a note: the owner, or the curator at the owner's request."""

from __future__ import annotations

import subprocess

import pytest

from hippocampus_memory.domain.errors import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
)

COLLABORATOR_TOKEN = "collaborator-token-0123456789"
AS_COLLABORATOR = {"Authorization": f"Bearer {COLLABORATOR_TOKEN}"}


def test_the_owner_deletes_a_note(service, owner, base_root):
    service.write_note(owner, "zz-teste", "fact", "# Teste\n\nUma nota de teste.")

    result = service.delete_note(owner, "zz-teste", "nota de teste, pedido do dono")

    assert result["deleted"] is True
    assert result["path"] == "knowledge/facts/zz-teste.md"
    assert result["commit"]
    assert not (base_root / "knowledge/facts/zz-teste.md").exists()
    with pytest.raises(NotFoundError):
        service.read_note("zz-teste")
    log = subprocess.run(
        ["git", "-C", str(base_root), "log", "-1", "--format=%an %s"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert log == "guilherme delete_note: zz-teste (nota de teste, pedido do dono)"
    assert "zz-teste" not in service.index.known_ids()


def test_the_curator_deletes_a_note_another_agent_wrote(service, collaborator, curator):
    service.write_note(collaborator, "zz-teste", "fact", "# Teste\n\nUma nota de teste.")

    assert service.delete_note(curator, "zz-teste", "a pedido do dono")["deleted"] is True


def test_a_collaborator_may_not_delete_even_its_own_note(service, collaborator):
    service.write_note(collaborator, "zz-teste", "fact", "# Teste\n\nUma nota de teste.")

    with pytest.raises(PermissionDeniedError):
        service.delete_note(collaborator, "zz-teste", "não quero mais")


def test_a_reason_is_required(service, owner):
    service.write_note(owner, "zz-teste", "fact", "# Teste\n\nUma nota de teste.")

    with pytest.raises(BadRequestError):
        service.delete_note(owner, "zz-teste", "   ")


def test_a_note_other_notes_link_to_is_refused(service, owner):
    service.write_note(owner, "acme", "org", "# Acme\n\nA client.")
    service.write_note(owner, "deal", "fact", "# Deal\n\nSigned with [[acme]].")

    with pytest.raises(ConflictError) as refused:
        service.delete_note(owner, "acme", "duplicada")

    assert refused.value.details == [{"id": "deal"}]
    assert service.read_note("acme")["id"] == "acme"


def test_the_index_and_missing_notes_are_refused(service, owner):
    with pytest.raises(BadRequestError):
        service.delete_note(owner, "index", "limpeza")
    with pytest.raises(NotFoundError):
        service.delete_note(owner, "nope", "limpeza")


def test_the_deletion_goes_on_the_feed(service, owner):
    start = service.list_changes(owner)["next_cursor"]
    service.write_note(owner, "zz-teste", "fact", "# Teste\n\nUma nota de teste.")
    service.delete_note(owner, "zz-teste", "nota de teste")

    titles = [item["title"] for item in service.list_changes(owner, since=start)["changes"]]

    assert titles[-1] == "deleted the fact zz-teste: nota de teste"


@pytest.mark.anyio
async def test_rest_deletes_a_note_for_the_owner_only(client):
    await client.put("/v1/notes/zz-teste", json={"type": "fact", "body": "# Teste\n\nTeste."})

    refused = await client.delete(
        "/v1/notes/zz-teste", params={"reason": "teste"}, headers=AS_COLLABORATOR
    )
    missing_reason = await client.delete("/v1/notes/zz-teste")
    deleted = await client.delete("/v1/notes/zz-teste", params={"reason": "nota de teste"})

    assert refused.status_code == 403
    assert missing_reason.status_code in (400, 422)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert (await client.get("/v1/notes/zz-teste")).status_code == 404


@pytest.mark.anyio
async def test_rest_refuses_a_linked_note_with_409(client):
    await client.put("/v1/notes/acme", json={"type": "org", "body": "# Acme\n\nA client."})
    await client.put("/v1/notes/deal", json={"type": "fact", "body": "# Deal\n\nWith [[acme]]."})

    refused = await client.delete("/v1/notes/acme", params={"reason": "teste"})

    assert refused.status_code == 409
    assert refused.json()["error"]["details"] == [{"id": "deal"}]
