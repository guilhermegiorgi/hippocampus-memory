"""OAuth clients and grants, kept in a JSON file.

An MCP client hosted by someone else (Gemini, Claude, ChatGPT) cannot be given a
bearer token by hand. It connects through OAuth 2.1 instead: it registers itself,
sends the person to a consent page, and receives an access token for the agent
that person proved to be. This module keeps what that flow needs.

A grant is always for one agent that already exists, and it never outgrows it:
the role is read from the agent every time a token is used, so revoking the agent,
or changing its role in the configuration, takes effect at once. It never outlives
the token that approved it either: an agent whose token was changed is the same
agent, but whoever held the old token must not keep what it opened. The
authorization codes live in memory only and are worth one use in a minute.

Only SHA-256 digests of the tokens and of the client secrets are stored, so the
file grants nothing by itself. Like the file of created agents, it is not part of
the base and is not rebuilt: without it, clients have to connect again.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets as stdlib_secrets
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..domain.errors import StorageError
from ..domain.identity import TOKEN_PREFIX, Agent, digest_token

#: Format version of the file.
STORE_VERSION = 1

#: Seconds an access token is valid.
ACCESS_TTL = 3600
#: Seconds a refresh token is valid. Each use issues a new one.
REFRESH_TTL = 30 * 24 * 3600
#: Seconds an authorization code is valid. It works once.
CODE_TTL = 60
#: Most clients that may be registered. Registration is open, as MCP clients expect.
MAX_CLIENTS = 200
#: Most grants kept per client; the oldest are dropped first.
MAX_GRANTS_PER_CLIENT = 20

#: Why a grant is refused before it expires.
_ENDED = "the agent was revoked or its token was changed: connect again"


class OAuthError(Exception):
    """A refusal that becomes an OAuth error response (RFC 6749, section 5.2)."""

    def __init__(self, error: str, description: str, status: int = 400) -> None:
        super().__init__(description)
        self.error = error
        self.description = description
        self.status = status


@dataclass(frozen=True)
class Client:
    """A registered OAuth client."""

    client_id: str
    name: str
    redirect_uris: tuple[str, ...]
    #: Digest of the secret, or ``None`` for a public client.
    secret_sha256: str | None
    auth_method: str
    created_at: float

    @property
    def is_confidential(self) -> bool:
        return self.secret_sha256 is not None


@dataclass
class Grant:
    """What was granted to a client on behalf of an agent."""

    family: str
    client_id: str
    agent_id: str
    resource: str
    created_at: float
    access_sha256: str
    access_expires: float
    refresh_sha256: str
    refresh_expires: float
    #: Digest of the refresh token replaced by the current one, to spot a replay.
    previous_refresh_sha256: str | None = None
    revoked: bool = False
    #: Mark of the agent token that approved it (see :func:`token_mark`), or
    #: ``None`` in a grant written before marks existed.
    mark: str | None = None


@dataclass(frozen=True)
class TokenHolder:
    """An agent that may act now, and which token it holds."""

    agent: Agent
    #: Mark of its current token (see :func:`token_mark`).
    mark: str
    #: When that token was issued, in seconds, or ``None`` when that is not known,
    #: as for an agent declared in the configuration.
    since: float | None = None


@dataclass(frozen=True)
class _Code:
    client_id: str
    agent_id: str
    mark: str
    redirect_uri: str
    challenge: str
    resource: str
    expires: float


@dataclass(frozen=True)
class Tokens:
    """The tokens returned to the client, in clear, once."""

    access_token: str
    refresh_token: str
    expires_in: int


def new_secret() -> str:
    """Return a random value for a token or a client secret."""
    return TOKEN_PREFIX + "oa_" + stdlib_secrets.token_urlsafe(32)


def token_mark(digest: bytes) -> str:
    """Return a short mark of a token, from its digest, that tells it from the next one.

    It is not the digest that lets the agent in, so this file holds nothing the file of
    agents compares. It is only good to be compared with another mark.
    """
    return hashlib.sha256(b"oauth-grant:" + digest).hexdigest()[:16]


def pkce_challenge(verifier: str) -> str:
    """Return the S256 challenge of a code verifier."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


@dataclass
class OAuthStore:
    """Clients, authorization codes and grants.

    ``resolve_agent`` finds an agent by id among the active ones, with the mark of
    the token it holds. ``now`` is the clock, in seconds, replaceable in tests.
    """

    path: Path
    resolve_agent: Callable[[str], TokenHolder | None]
    now: Callable[[], float] = time.time
    _lock: threading.RLock = field(default_factory=threading.RLock, init=False, repr=False)
    _clients: dict[str, Client] = field(default_factory=dict, init=False, repr=False)
    _grants: list[Grant] = field(default_factory=list, init=False, repr=False)
    _codes: dict[str, _Code] = field(default_factory=dict, init=False, repr=False)
    #: Codes already used, with the family they produced, to revoke it on a replay.
    _used_codes: dict[str, str] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        self.path = Path(self.path)
        self._load()

    # -- File --------------------------------------------------------------

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for item in data["clients"]:
                client = Client(
                    client_id=item["client_id"],
                    name=item["name"],
                    redirect_uris=tuple(item["redirect_uris"]),
                    secret_sha256=item.get("secret_sha256"),
                    auth_method=item["auth_method"],
                    created_at=float(item["created_at"]),
                )
                self._clients[client.client_id] = client
            marks = data.get("marks", {})
            self._grants = [
                Grant(**item, mark=marks.get(item["family"])) for item in data["grants"]
            ]
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise StorageError(f"cannot read the OAuth file {self.path}: {exc}") from exc

    def _save(self) -> None:
        payload = {
            "version": STORE_VERSION,
            "clients": [
                {**asdict(client), "redirect_uris": list(client.redirect_uris)}
                for client in self._clients.values()
            ],
            "grants": [
                {key: value for key, value in asdict(grant).items() if key != "mark"}
                for grant in self._grants
            ],
            # Apart from the grants, so that the version before marks still reads the file.
            "marks": {grant.family: grant.mark for grant in self._grants if grant.mark},
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            dir=self.path.parent, prefix=f".{self.path.name}.", text=True
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                os.fchmod(handle.fileno(), 0o600)
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            os.replace(temporary, self.path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    def _prune(self) -> None:
        """Forget grants that can no longer be used, and codes that expired."""
        now = self.now()
        self._grants = [
            grant for grant in self._grants if not grant.revoked and grant.refresh_expires > now
        ]
        self._codes = {key: code for key, code in self._codes.items() if code.expires > now}
        self._used_codes = dict(list(self._used_codes.items())[-1000:])

    # -- Clients -----------------------------------------------------------

    def register_client(
        self, name: str, redirect_uris: list[str], auth_method: str
    ) -> tuple[Client, str | None]:
        """Register a client. Returns it with its secret in clear, once, when it has one."""
        with self._lock:
            if len(self._clients) >= MAX_CLIENTS:
                raise OAuthError(
                    "invalid_client_metadata", "too many registered clients", status=400
                )
            secret = new_secret() if auth_method != "none" else None
            client = Client(
                client_id="hcc_" + stdlib_secrets.token_urlsafe(18),
                name=name,
                redirect_uris=tuple(redirect_uris),
                secret_sha256=digest_token(secret).hex() if secret else None,
                auth_method=auth_method,
                created_at=self.now(),
            )
            self._clients[client.client_id] = client
            self._save()
            return client, secret

    def get_client(self, client_id: str) -> Client | None:
        with self._lock:
            return self._clients.get(client_id)

    def authenticate_client(self, client_id: str, secret: str | None) -> Client:
        """Return the client when its credentials are right; raise ``invalid_client`` if not."""
        client = self.get_client(client_id)
        if client is None:
            raise OAuthError("invalid_client", "unknown client", status=401)
        if client.secret_sha256 is not None:
            given = digest_token(secret or "").hex()
            if not stdlib_secrets.compare_digest(given, client.secret_sha256):
                raise OAuthError("invalid_client", "wrong client secret", status=401)
        return client

    # -- Codes and tokens --------------------------------------------------

    def issue_code(
        self, client: Client, agent: Agent, redirect_uri: str, challenge: str, resource: str
    ) -> str:
        """Return an authorization code for ``agent``, to be exchanged by ``client``."""
        code = stdlib_secrets.token_urlsafe(32)
        with self._lock:
            self._prune()
            holder = self.resolve_agent(agent.id)
            self._codes[digest_token(code).hex()] = _Code(
                client.client_id,
                agent.id,
                holder.mark if holder is not None else "",
                redirect_uri,
                challenge,
                resource,
                self.now() + CODE_TTL,
            )
        return code

    def exchange_code(
        self, client: Client, code: str, redirect_uri: str, verifier: str, resource: str | None
    ) -> Tokens:
        """Trade a code for tokens. The code works once; a second use revokes what it gave."""
        key = digest_token(code).hex()
        with self._lock:
            used = self._used_codes.get(key)
            if used is not None:
                self._revoke_family(used)
                raise OAuthError("invalid_grant", "the code was already used")
            stored = self._codes.pop(key, None)
            if stored is None or stored.expires <= self.now():
                raise OAuthError("invalid_grant", "the code is unknown or expired")
            if stored.client_id != client.client_id or stored.redirect_uri != redirect_uri:
                raise OAuthError("invalid_grant", "the code was issued to another request")
            if resource is not None and resource != stored.resource:
                raise OAuthError("invalid_target", "the resource differs from the request")
            if not stdlib_secrets.compare_digest(pkce_challenge(verifier), stored.challenge):
                raise OAuthError("invalid_grant", "the code verifier does not match")
            holder = self.resolve_agent(stored.agent_id)
            if holder is None or holder.mark != stored.mark:
                raise OAuthError("invalid_grant", _ENDED)
            grant, tokens = self._new_grant(client, holder, stored.resource)
            self._used_codes[key] = grant.family
            return tokens

    def refresh(self, client: Client, refresh_token: str) -> Tokens:
        """Trade a refresh token for new tokens. The old refresh token stops working."""
        digest = digest_token(refresh_token).hex()
        with self._lock:
            now = self.now()
            for grant in self._grants:
                if grant.client_id != client.client_id:
                    continue
                if grant.previous_refresh_sha256 == digest:
                    # A replayed token: someone holds a copy. End the whole family.
                    self._revoke_family(grant.family)
                    raise OAuthError("invalid_grant", "the refresh token was already used")
                if grant.revoked or not stdlib_secrets.compare_digest(digest, grant.refresh_sha256):
                    continue
                if grant.refresh_expires <= now:
                    raise OAuthError("invalid_grant", "the refresh token expired")
                holder = self._holder_of(grant)
                if holder is None:
                    raise OAuthError("invalid_grant", _ENDED)
                grant.mark = holder.mark
                tokens = self._rotate(grant)
                return tokens
        raise OAuthError("invalid_grant", "the refresh token is unknown")

    def _holder_of(self, grant: Grant) -> TokenHolder | None:
        """Return the agent of ``grant`` while it holds the token that approved it.

        An agent revoked and created again under the same id has another token,
        and so does one whose token was changed in the configuration. A grant
        written before marks existed is judged by its date instead.
        """
        holder = self.resolve_agent(grant.agent_id)
        if holder is None:
            return None
        if grant.mark is None:
            approved = holder.since is None or grant.created_at >= holder.since
        else:
            approved = grant.mark == holder.mark
        return holder if approved else None

    def _new_grant(
        self, client: Client, holder: TokenHolder, resource: str
    ) -> tuple[Grant, Tokens]:
        now = self.now()
        agent_id = holder.agent.id
        access, refresh = new_secret(), new_secret()
        grant = Grant(
            family=stdlib_secrets.token_hex(8),
            client_id=client.client_id,
            agent_id=agent_id,
            resource=resource,
            created_at=now,
            access_sha256=digest_token(access).hex(),
            access_expires=now + ACCESS_TTL,
            refresh_sha256=digest_token(refresh).hex(),
            refresh_expires=now + REFRESH_TTL,
            mark=holder.mark,
        )
        mine = [
            g for g in self._grants if g.client_id == client.client_id and g.agent_id == agent_id
        ]
        for old in mine[: max(0, len(mine) - MAX_GRANTS_PER_CLIENT + 1)]:
            self._grants.remove(old)
        self._grants.append(grant)
        self._prune()
        self._save()
        return grant, Tokens(access, refresh, ACCESS_TTL)

    def _rotate(self, grant: Grant) -> Tokens:
        now = self.now()
        access, refresh = new_secret(), new_secret()
        grant.previous_refresh_sha256 = grant.refresh_sha256
        grant.access_sha256 = digest_token(access).hex()
        grant.access_expires = now + ACCESS_TTL
        grant.refresh_sha256 = digest_token(refresh).hex()
        grant.refresh_expires = now + REFRESH_TTL
        self._save()
        return Tokens(access, refresh, ACCESS_TTL)

    def _revoke_family(self, family: str) -> None:
        for grant in self._grants:
            if grant.family == family:
                grant.revoked = True
        self._save()

    def revoke(self, client: Client, token: str) -> None:
        """Revoke the grant that holds ``token``, as access or refresh token."""
        digest = digest_token(token).hex()
        with self._lock:
            for grant in self._grants:
                if grant.client_id == client.client_id and digest in (
                    grant.access_sha256,
                    grant.refresh_sha256,
                ):
                    self._revoke_family(grant.family)
                    return

    # -- Using an access token ---------------------------------------------

    def authenticate(self, token: str) -> Agent | None:
        """Return the agent behind an access token, or ``None``.

        Satisfies the token store the middleware asks. The agent is looked up
        now, so an agent that is revoked, or gets another token, loses the OAuth
        access that the old token approved.
        """
        if not token.startswith(TOKEN_PREFIX + "oa_"):
            return None
        digest = digest_token(token).hex()
        with self._lock:
            now = self.now()
            for grant in self._grants:
                if (
                    not grant.revoked
                    and grant.access_expires > now
                    and stdlib_secrets.compare_digest(digest, grant.access_sha256)
                ):
                    holder = self._holder_of(grant)
                    return holder.agent if holder is not None else None
        return None

    def grants_of(self, client_id: str) -> list[dict[str, Any]]:
        """Return the live grants of a client, without any token, for the tests and the logs."""
        with self._lock:
            return [
                {"agent": g.agent_id, "family": g.family}
                for g in self._grants
                if g.client_id == client_id and not g.revoked
            ]
