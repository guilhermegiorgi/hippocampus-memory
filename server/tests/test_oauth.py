"""Tests for OAuth: how a hosted MCP client connects, and what it is allowed to do."""

import base64
import dataclasses
import hashlib
import json
from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from conftest import COLLABORATOR_TOKEN, NOW, OWNER_TOKEN, running_lifespan
from hippocampus_memory.api.app import create_app
from hippocampus_memory.config import ConfigurationError, Settings
from hippocampus_memory.domain.identity import Agent, Role
from hippocampus_memory.domain.timeutil import FixedClock
from hippocampus_memory.storage.oauth import (
    ACCESS_TTL,
    OAuthError,
    OAuthStore,
    TokenHolder,
    pkce_challenge,
)
from test_api import MCP_HEADERS, MCP_INITIALIZE

pytestmark = pytest.mark.anyio

PUBLIC = "https://memory.example.com"
REDIRECT = "https://client.example.com/callback"
VERIFIER = "v" * 50
NO_TOKEN = {"Authorization": ""}


def challenge_of(verifier: str = VERIFIER) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


@pytest.fixture
async def web(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """A client of an application with OAuth on, sending no token unless a test adds one."""
    app = create_app(dataclasses.replace(settings, public_url=PUBLIC))
    app.state.service.clock = FixedClock(NOW)
    async with running_lifespan(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            yield http


async def register(web, **extra) -> dict:
    body = {"client_name": "Gemini", "redirect_uris": [REDIRECT], **extra}
    response = await web.post("/oauth/register", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def authorize_form(client_id: str, **extra) -> dict:
    return {
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "code_challenge": challenge_of(),
        "code_challenge_method": "S256",
        "state": "xyz",
        "resource": PUBLIC + "/mcp",
        **extra,
    }


async def approve(web, client_id: str, token: str = OWNER_TOKEN, **extra) -> str:
    """Go through the consent page as a person and return the code."""
    response = await web.post(
        "/oauth/authorize",
        data={**authorize_form(client_id, **extra), "token": token, "decision": "approve"},
    )
    assert response.status_code == 303, response.text
    query = parse_qs(urlsplit(response.headers["location"]).query)
    assert query["state"] == ["xyz"]
    assert query["iss"] == [PUBLIC]
    return query["code"][0]


async def exchange(web, client: dict, code: str, **extra) -> httpx.Response:
    return await web.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "code_verifier": VERIFIER,
            "client_id": client["client_id"],
            "resource": PUBLIC + "/mcp",
            **extra,
        },
    )


async def connect(web, token: str = OWNER_TOKEN) -> tuple[dict, dict]:
    client = await register(web)
    response = await exchange(web, client, await approve(web, client["client_id"], token))
    assert response.status_code == 200, response.text
    return client, response.json()


def bearer(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


# -- Discovery ---------------------------------------------------------------


async def test_a_refused_request_points_to_the_resource_metadata(web):
    response = await web.post("/mcp", json=MCP_INITIALIZE, headers=MCP_HEADERS)

    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    assert challenge.startswith("Bearer")
    assert f'resource_metadata="{PUBLIC}/.well-known/oauth-protected-resource"' in challenge


async def test_the_metadata_describes_the_server_without_a_token(web):
    resource = (await web.get("/.well-known/oauth-protected-resource")).json()
    same = (await web.get("/.well-known/oauth-protected-resource/mcp")).json()
    server = (await web.get("/.well-known/oauth-authorization-server")).json()

    assert resource == same
    assert resource["resource"] == PUBLIC + "/mcp"
    assert resource["authorization_servers"] == [PUBLIC]
    assert server["issuer"] == PUBLIC
    assert server["authorization_endpoint"] == PUBLIC + "/oauth/authorize"
    assert server["token_endpoint"] == PUBLIC + "/oauth/token"
    assert server["registration_endpoint"] == PUBLIC + "/oauth/register"
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert "authorization_code" in server["grant_types_supported"]
    assert server["authorization_response_iss_parameter_supported"] is True


async def test_a_browser_client_may_read_the_metadata_across_origins(web):
    response = await web.options("/oauth/token")

    assert response.status_code == 204
    assert response.headers["access-control-allow-origin"] == "*"


async def test_without_a_public_address_there_is_no_oauth(client):
    response = await client.get("/.well-known/oauth-protected-resource", headers=NO_TOKEN)

    assert response.status_code == 401
    assert "resource_metadata" not in response.headers["www-authenticate"]
    assert (await client.post("/oauth/register", json={}, headers=NO_TOKEN)).status_code == 401


# -- Registration ------------------------------------------------------------


async def test_a_client_registers_itself(web):
    client = await register(web)

    assert client["client_id"].startswith("hcc_")
    assert "client_secret" not in client
    assert client["redirect_uris"] == [REDIRECT]
    assert client["token_endpoint_auth_method"] == "none"


async def test_a_confidential_client_gets_a_secret_once(web):
    client = await register(web, token_endpoint_auth_method="client_secret_post")

    assert client["client_secret"].startswith("hc_")
    stored = web._transport.app.state.oauth_path.read_text()  # type: ignore[attr-defined]
    assert client["client_secret"] not in stored


@pytest.mark.parametrize(
    "uris",
    [
        [],
        ["http://client.example.com/cb"],
        ["https://c.example.com/cb#frag"],
        ["javascript:x"],
        "x",
    ],
)
async def test_a_redirect_address_must_be_https_or_loopback(web, uris):
    response = await web.post("/oauth/register", json={"redirect_uris": uris})

    assert response.status_code == 400
    assert response.json()["error"] == "invalid_redirect_uri"


async def test_a_loopback_redirect_is_accepted_on_any_port(web):
    client = await register(web, redirect_uris=["http://localhost:8123/oauth/callback"])
    form = authorize_form(client["client_id"], redirect_uri="http://localhost:55001/oauth/callback")

    response = await web.get("/oauth/authorize", params=form)

    assert response.status_code == 200
    assert "Approve" in response.text


# -- Consent -----------------------------------------------------------------


async def test_the_consent_page_names_the_client_and_asks_for_a_token(web):
    client = await register(web, client_name="<b>Gemini</b>")

    response = await web.get("/oauth/authorize", params=authorize_form(client["client_id"]))

    assert response.status_code == 200
    assert "&lt;b&gt;Gemini&lt;/b&gt;" in response.text
    assert "client.example.com" in response.text
    assert "type=password" in response.text
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["cache-control"] == "no-store"


async def test_an_unregistered_redirect_address_is_never_followed(web):
    client = await register(web)
    form = authorize_form(client["client_id"], redirect_uri="https://evil.example.com/cb")

    page = await web.get("/oauth/authorize", params=form)
    posted = await web.post(
        "/oauth/authorize", data={**form, "token": OWNER_TOKEN, "decision": "approve"}
    )

    for response in (page, posted):
        assert response.status_code == 400
        assert "location" not in response.headers
    assert (await web.get("/oauth/authorize", params={"client_id": "nope"})).status_code == 400


@pytest.mark.parametrize(
    "change",
    [
        {"code_challenge_method": "plain"},
        {"code_challenge": "short"},
        {"response_type": "token"},
        {"resource": "https://other.example.com/mcp"},
    ],
)
async def test_a_request_without_pkce_or_for_another_resource_is_sent_back_with_an_error(
    web, change
):
    client = await register(web)

    response = await web.get(
        "/oauth/authorize", params=authorize_form(client["client_id"], **change)
    )

    assert response.status_code == 303
    assert response.headers["location"].startswith(REDIRECT + "?")
    assert "error=" in response.headers["location"]
    assert "code=" not in response.headers["location"]


async def test_a_wrong_token_gets_no_code_and_too_many_are_stopped(web):
    client = await register(web)
    form = {**authorize_form(client["client_id"]), "decision": "approve"}

    first = await web.post("/oauth/authorize", data={**form, "token": "not-a-token-at-all-123"})
    assert first.status_code == 200
    assert "not accepted" in first.text
    assert "code=" not in first.text
    for _ in range(12):
        last = await web.post("/oauth/authorize", data={**form, "token": "not-a-token-at-all-123"})
    assert "Too many" in last.text
    # Even the right token waits while the address is held back.
    held = await web.post("/oauth/authorize", data={**form, "token": OWNER_TOKEN})
    assert held.status_code == 200
    assert "Too many" in held.text


async def test_denying_sends_the_client_back_with_access_denied(web):
    client = await register(web)

    response = await web.post(
        "/oauth/authorize",
        data={**authorize_form(client["client_id"]), "token": OWNER_TOKEN, "decision": "deny"},
    )

    assert response.status_code == 303
    assert parse_qs(urlsplit(response.headers["location"]).query)["error"] == ["access_denied"]


async def test_an_oauth_token_cannot_be_used_on_the_consent_page(web):
    client, tokens = await connect(web)
    other = await register(web)

    response = await web.post(
        "/oauth/authorize",
        data={
            **authorize_form(other["client_id"]),
            "token": tokens["access_token"],
            "decision": "approve",
        },
    )

    assert response.status_code == 200
    assert "not accepted" in response.text


# -- Tokens ------------------------------------------------------------------


async def test_the_full_flow_gives_the_client_the_agent_that_approved(web):
    client, tokens = await connect(web)

    assert tokens["token_type"] == "Bearer"
    assert tokens["expires_in"] == ACCESS_TTL
    context = await web.get("/v1/context", headers=bearer(tokens))
    assert context.status_code == 200
    initialize = await web.post(
        "/mcp", json=MCP_INITIALIZE, headers={**MCP_HEADERS, **bearer(tokens)}
    )
    assert initialize.status_code == 200
    # The owner's access is the owner's: it can admit a curator.
    created = await web.post(
        "/v1/agents", json={"id": "helper", "role": "curator"}, headers=bearer(tokens)
    )
    assert created.status_code == 201


async def test_a_client_never_gets_more_than_the_agent_that_approved(web):
    _, tokens = await connect(web, COLLABORATOR_TOKEN)

    assert (await web.get("/v1/context", headers=bearer(tokens))).status_code == 200
    refused = await web.post(
        "/v1/agents", json={"id": "helper", "role": "collaborator"}, headers=bearer(tokens)
    )
    assert refused.status_code == 403
    written = await web.put(
        "/v1/notes/acme",
        json={"type": "org", "body": "# Acme\n\nA client."},
        headers=bearer(tokens),
    )
    assert written.status_code == 200
    note = (await web.get("/v1/notes/acme", headers=bearer(tokens))).json()
    assert note["frontmatter"]["author"] == "support-bot"


async def test_the_bearer_token_keeps_working(web):
    response = await web.get("/v1/context", headers={"Authorization": f"Bearer {OWNER_TOKEN}"})

    assert response.status_code == 200


async def test_a_code_works_once_and_a_replay_revokes_what_it_gave(web):
    client = await register(web)
    code = await approve(web, client["client_id"])
    first = (await exchange(web, client, code)).json()

    replay = await exchange(web, client, code)

    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_grant"
    assert (await web.get("/v1/context", headers=bearer(first))).status_code == 401


async def test_the_code_verifier_must_match(web):
    client = await register(web)
    code = await approve(web, client["client_id"])

    wrong = await exchange(web, client, code, code_verifier="w" * 50)

    assert wrong.status_code == 400
    assert wrong.json()["error"] == "invalid_grant"
    # The code was spent by the failed try.
    assert (await exchange(web, client, code)).status_code == 400


async def test_a_code_is_for_the_client_and_the_redirect_it_was_issued_to(web):
    client = await register(web)
    other = await register(web)
    code = await approve(web, client["client_id"])

    assert (await exchange(web, other, code)).json()["error"] == "invalid_grant"
    code = await approve(web, client["client_id"])
    moved = await exchange(web, client, code, redirect_uri="https://client.example.com/other")
    assert moved.json()["error"] == "invalid_grant"
    code = await approve(web, client["client_id"])
    target = await exchange(web, client, code, resource="https://other.example.com")
    assert target.json()["error"] == "invalid_target"


async def test_a_confidential_client_must_prove_its_secret(web):
    client = await register(web, token_endpoint_auth_method="client_secret_basic")
    code = await approve(web, client["client_id"])

    refused = await exchange(web, client, code)
    assert refused.status_code == 401
    assert refused.json()["error"] == "invalid_client"
    code = await approve(web, client["client_id"])
    basic = base64.b64encode(f"{client['client_id']}:{client['client_secret']}".encode()).decode()
    accepted = await web.post(
        "/oauth/token",
        headers={"Authorization": f"Basic {basic}"},
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT,
            "code_verifier": VERIFIER,
        },
    )
    assert accepted.status_code == 200


async def test_a_refresh_token_is_rotated_and_a_replay_ends_the_grant(web):
    client, tokens = await connect(web)

    def refresh(token: str):
        return web.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": token,
                "client_id": client["client_id"],
            },
        )

    renewed = (await refresh(tokens["refresh_token"])).json()
    assert renewed["access_token"] != tokens["access_token"]
    assert renewed["refresh_token"] != tokens["refresh_token"]
    assert (await web.get("/v1/context", headers=bearer(renewed))).status_code == 200
    # The old token is a copy someone kept: the whole grant ends.
    replay = await refresh(tokens["refresh_token"])
    assert replay.json()["error"] == "invalid_grant"
    assert (await web.get("/v1/context", headers=bearer(renewed))).status_code == 401
    assert (await refresh(renewed["refresh_token"])).status_code == 400


async def test_revoking_a_token_ends_the_grant(web):
    client, tokens = await connect(web)

    response = await web.post(
        "/oauth/revoke", data={"token": tokens["refresh_token"], "client_id": client["client_id"]}
    )

    assert response.status_code == 200
    assert (await web.get("/v1/context", headers=bearer(tokens))).status_code == 401


async def test_revoking_the_agent_ends_its_oauth_access(web):
    owner = {"Authorization": f"Bearer {OWNER_TOKEN}"}
    created = (
        await web.post("/v1/agents", json={"id": "helper", "role": "collaborator"}, headers=owner)
    ).json()
    _, tokens = await connect(web, created["token"])
    assert (await web.get("/v1/context", headers=bearer(tokens))).status_code == 200

    await web.delete("/v1/agents/helper", headers=owner)

    assert (await web.get("/v1/context", headers=bearer(tokens))).status_code == 401


async def test_an_agent_created_again_does_not_bring_back_the_oauth_access_it_had(web):
    """Revoking and creating again is how a leaked token is changed.

    What the old token opened has to end with it, the refresh token included.
    """
    owner = {"Authorization": f"Bearer {OWNER_TOKEN}"}
    helper = {"id": "helper", "role": "collaborator"}

    async def refresh(client: dict, tokens: dict) -> httpx.Response:
        form = {
            "grant_type": "refresh_token",
            "client_id": client["client_id"],
            "refresh_token": tokens["refresh_token"],
        }
        return await web.post("/oauth/token", data=form)

    first = (await web.post("/v1/agents", json=helper, headers=owner)).json()["token"]
    client, tokens = await connect(web, first)
    pending = await approve(web, client["client_id"], first)

    await web.delete("/v1/agents/helper", headers=owner)
    second = (await web.post("/v1/agents", json=helper, headers=owner)).json()["token"]

    assert (await web.get("/v1/context", headers=bearer(tokens))).status_code == 401
    refused = await refresh(client, tokens)
    assert (refused.status_code, refused.json()["error"]) == (400, "invalid_grant")
    assert "connect again" in refused.json()["error_description"]
    assert (await exchange(web, client, pending)).json()["error"] == "invalid_grant"

    client, tokens = await connect(web, second)
    assert (await web.get("/v1/context", headers=bearer(tokens))).status_code == 200
    assert (await refresh(client, tokens)).status_code == 200


async def test_a_token_changed_in_the_configuration_ends_the_access_it_approved(settings):
    """The owner is declared in the configuration, so its token is changed there."""
    first = dataclasses.replace(settings, public_url=PUBLIC)
    agents = json.loads(first.agents_json)
    agents[0]["token"] = "another-owner-token-0123456789"
    changed = dataclasses.replace(first, agents_json=json.dumps(agents))

    async def status(using: Settings, tokens: dict) -> int:
        app = create_app(using)
        transport = httpx.ASGITransport(app=app)
        async with (
            running_lifespan(app),
            httpx.AsyncClient(transport=transport, base_url=PUBLIC) as client,
        ):
            if not tokens:
                tokens.update((await connect(client))[1])
            return (await client.get("/v1/context", headers=bearer(tokens))).status_code

    tokens: dict = {}
    assert await status(first, tokens) == 200
    assert await status(first, tokens) == 200, "a restart changes nothing"
    assert await status(changed, tokens) == 401


async def test_an_unknown_or_malformed_token_request_is_refused(web):
    client = await register(web)

    unknown = await web.post(
        "/oauth/token", data={"grant_type": "password", "client_id": client["client_id"]}
    )
    no_verifier = await web.post(
        "/oauth/token",
        data={"grant_type": "authorization_code", "code": "x", "client_id": client["client_id"]},
    )
    stranger = await web.post(
        "/oauth/token", data={"grant_type": "refresh_token", "client_id": "hcc_nobody"}
    )

    assert unknown.json()["error"] == "unsupported_grant_type"
    assert no_verifier.json()["error"] == "invalid_request"
    assert stranger.status_code == 401


# -- The store ---------------------------------------------------------------


def make_store(tmp_path, clock, mark="first", since=None):
    agents = {"guilherme": TokenHolder(Agent("guilherme", Role.OWNER), mark, since)}
    return OAuthStore(tmp_path / "oauth.json", agents.get, now=lambda: clock[0])


def grant_from_before_marks(tmp_path, clock):
    """Write the file as the version before marks did, with a grant made at ``clock``."""
    store = make_store(tmp_path, clock)
    client, _ = store.register_client("Gemini", [REDIRECT], "none")
    owner = Agent("guilherme", Role.OWNER)
    code = store.issue_code(client, owner, REDIRECT, challenge_of(), PUBLIC + "/mcp")
    tokens = store.exchange_code(client, code, REDIRECT, VERIFIER, None)
    path = tmp_path / "oauth.json"
    data = json.loads(path.read_text())
    assert "mark" not in data["grants"][0], "the version before marks reads this file too"
    del data["marks"]
    path.write_text(json.dumps(data))
    return client, tokens


def test_a_grant_from_before_marks_ends_when_its_agent_was_created_again_since(tmp_path):
    """The change of token may have happened before the service learned to notice it."""
    clock = [1000.0]
    client, tokens = grant_from_before_marks(tmp_path, clock)

    changed = make_store(tmp_path, clock, "second", since=2000.0)

    assert changed.authenticate(tokens.access_token) is None
    with pytest.raises(OAuthError, match="connect again"):
        changed.refresh(client, tokens.refresh_token)


@pytest.mark.parametrize("since", [None, 500.0])
def test_a_grant_from_before_marks_goes_on_when_nothing_changed(tmp_path, since):
    clock = [1000.0]
    client, tokens = grant_from_before_marks(tmp_path, clock)

    same = make_store(tmp_path, clock, "first", since)
    assert same.authenticate(tokens.access_token) is not None
    renewed = same.refresh(client, tokens.refresh_token)

    # Renewing it writes the mark down, so the next change of token ends it.
    assert make_store(tmp_path, clock, "first", since).authenticate(renewed.access_token)
    assert make_store(tmp_path, clock, "second", since).authenticate(renewed.access_token) is None


def test_an_access_token_expires_and_the_state_survives_a_restart(tmp_path):
    clock = [1000.0]
    store = make_store(tmp_path, clock)
    client, _ = store.register_client("Gemini", [REDIRECT], "none")
    code = store.issue_code(
        client, Agent("guilherme", Role.OWNER), REDIRECT, challenge_of(), PUBLIC + "/mcp"
    )
    tokens = store.exchange_code(client, code, REDIRECT, VERIFIER, None)

    assert store.authenticate(tokens.access_token) == Agent("guilherme", Role.OWNER)
    reopened = make_store(tmp_path, clock)
    assert reopened.authenticate(tokens.access_token) == Agent("guilherme", Role.OWNER)
    clock[0] += ACCESS_TTL + 1
    assert reopened.authenticate(tokens.access_token) is None
    assert reopened.refresh(client, tokens.refresh_token).access_token


def test_a_code_expires_in_a_minute(tmp_path):
    clock = [1000.0]
    store = make_store(tmp_path, clock)
    client, _ = store.register_client("Gemini", [REDIRECT], "none")
    code = store.issue_code(
        client, Agent("guilherme", Role.OWNER), REDIRECT, challenge_of(), PUBLIC + "/mcp"
    )
    clock[0] += 61

    with pytest.raises(OAuthError):
        store.exchange_code(client, code, REDIRECT, VERIFIER, None)


def test_the_file_holds_no_token_and_no_secret(tmp_path):
    clock = [1000.0]
    store = make_store(tmp_path, clock)
    client, secret = store.register_client("Gemini", [REDIRECT], "client_secret_post")
    code = store.issue_code(
        client, Agent("guilherme", Role.OWNER), REDIRECT, challenge_of(), PUBLIC + "/mcp"
    )
    tokens = store.exchange_code(client, code, REDIRECT, VERIFIER, None)

    text = (tmp_path / "oauth.json").read_text()

    for clear in (secret, tokens.access_token, tokens.refresh_token, code):
        assert clear and clear not in text
    assert (tmp_path / "oauth.json").stat().st_mode & 0o077 == 0


def test_the_challenge_of_a_verifier_is_s256():
    assert pkce_challenge(VERIFIER) == challenge_of()


# -- Configuration -----------------------------------------------------------


def test_the_public_address_is_read_from_the_environment():
    settings = Settings.from_env({"HIPPOCAMPUS_PUBLIC_URL": "https://memory.example.com/"})

    assert settings.public_url == "https://memory.example.com"
    assert settings.oauth_enabled


@pytest.mark.parametrize(
    "address",
    ["memory.example.com", "http://memory.example.com", "https://m.example.com/mcp", "ftp://x"],
)
def test_a_public_address_must_be_https_without_a_path(settings, address):
    with pytest.raises(ConfigurationError):
        dataclasses.replace(settings, public_url=address).validate()


def test_http_is_allowed_on_localhost(settings):
    dataclasses.replace(settings, public_url="http://localhost:8000").validate()
