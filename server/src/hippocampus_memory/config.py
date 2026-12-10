"""Configuration of the service, read from environment variables.

Every setting is an environment variable whose name starts with
``HIPPOCAMPUS_``:

``HIPPOCAMPUS_BASE``
    Folder of the base to serve. Default: the current folder.
``HIPPOCAMPUS_DATA_DIR``
    Folder for derived files, such as the search index. Default: a folder
    called ``.hippocampus`` inside the base.
``HIPPOCAMPUS_AGENTS_FILE``
    Path of a JSON or YAML file that declares the agents and their tokens.
``HIPPOCAMPUS_AGENTS``
    The same declaration, as JSON text. It is used when no file of agents
    exists, which is how agents are declared where only variables can be set,
    as in a container managed by a panel.
``HIPPOCAMPUS_PUBLIC_URL`` and ``HIPPOCAMPUS_OAUTH_STORE``
    Turn on OAuth for hosted MCP clients, and say where its clients and grants are kept.

``HIPPOCAMPUS_AGENTS_STORE``
    File holding the agents created through the service, with a digest of each
    token. Default: ``agents.json`` in the data folder. Unlike the rest of that
    folder, it is not rebuilt, so it belongs in the backup.
``HIPPOCAMPUS_INBOX_STORE``
    File holding the direct messages between agents. Default: ``inbox.json`` in
    the data folder. The messages are not notes: they stay out of the base, of
    the graph and of the git backup, so keep the folder on a volume if they must
    survive a new container.
``HIPPOCAMPUS_CHANGES_STORE``
    File holding the ordered log of accepted writes, which agents poll with
    ``GET /v1/changes``. Default: ``changes.json`` in the data folder. Like the
    inbox it is state of the service and is not rebuilt: keep the folder on a
    volume, or every restart starts a new feed and every cursor comes back as a
    gap.
``HIPPOCAMPUS_EMBEDDING_PROVIDER``
    Which service turns the chunks of a document into vectors: ``voyage`` (the
    default) or ``openai``, which is the request shape used by OpenAI and by
    everything that copies it, local servers included. The service is not tied
    to any of them: a provider is a profile in
    :mod:`~hippocampus_memory.storage.embeddings`.
``HIPPOCAMPUS_EMBEDDING_API_KEY``
    Key of that service. It stays in the environment and never enters the base
    or the repository. Unset by default: ingesting a document is then refused,
    and everything else in the service works as before.
``HIPPOCAMPUS_EMBEDDING_MODEL``
    Model that produces the vectors. Empty means the default of the provider:
    ``voyage-4-large`` or ``text-embedding-3-small``. A document is searched
    only among chunks embedded by the provider and the model configured now,
    so changing either means ingesting the documents again.
``HIPPOCAMPUS_EMBEDDING_URL``
    Address of the endpoint, when it is not the provider's own: a local server,
    a proxy or a region of your own. Empty means the provider's address.
``HIPPOCAMPUS_VECTORS_STORE``
    File holding the chunks of the documents and their vectors. Default:
    ``vectors.sqlite3`` in the data folder. Chunks are not notes: they
    stay out of the base, of the graph and of the git backup, so keep the folder
    on a volume if the documents must survive a new container.
``HIPPOCAMPUS_REQUIRE_AUTH``
    ``true`` by default: every request must carry a token. ``false`` is meant
    for local, single-user use only; every request is then treated as made by
    the owner.
``HIPPOCAMPUS_GIT``
    ``auto`` by default: writes are committed when the base is inside a git
    repository. ``on`` requires a repository, and ``off`` never commits.
``HIPPOCAMPUS_BACKUP_REMOTE``
    Address of a remote repository, such as a private one on GitHub, that
    receives a copy of the base on its own. Unset by default: no backup. The
    base has to be the root of its own git repository.
``HIPPOCAMPUS_BACKUP_TOKEN``
    Token used to reach that repository over http or https. It stays in the
    environment and never enters the base or the repository.
``HIPPOCAMPUS_BACKUP_BRANCH``
    Branch of the remote that receives the base. Default: the branch checked out.
``HIPPOCAMPUS_BACKUP_DELAY`` and ``HIPPOCAMPUS_BACKUP_RETRY``
    Seconds to wait after a write before pushing (``15``), and before trying
    again after a failed attempt (``300``).
``HIPPOCAMPUS_HOST`` and ``HIPPOCAMPUS_PORT``
    Address and port the server listens on. Defaults: ``127.0.0.1`` and ``8000``.
``HIPPOCAMPUS_LOG_LEVEL``
    Log level, such as ``info``. Default: ``info``.

The tokens never live in the base. They come from a file outside it or from the
environment. The agents file declares each agent with an id, a role and a
token::

    - agent: guilherme
      role: owner
      token: <a secret of at least 16 characters>
    - agent: support-bot
      role: collaborator
      token: <another secret>

``hippocampus token`` generates a suitable secret. The roles are ``owner``,
``curator`` and ``collaborator``; see :mod:`hippocampus_memory.rules.auth`.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from .backup import DEFAULT_DELAY_SECONDS, DEFAULT_RETRY_SECONDS
from .rules.auth import StaticTokenStore
from .storage.embeddings import DEFAULT_PROVIDER, PROVIDERS

#: Prefix of every environment variable the service reads.
ENV_PREFIX = "HIPPOCAMPUS_"

#: Name of the folder, inside the base, that holds derived files by default.
DEFAULT_DATA_DIR_NAME = ".hippocampus"

_GIT_MODES = ("auto", "on", "off")
_TRUE_WORDS = ("true", "1", "yes", "on")
_FALSE_WORDS = ("false", "0", "no", "off")


def _absolute(path: str) -> Path:
    """Return ``path`` expanded and absolute.

    Resolving it now means the setting does not change later if the process
    moves to another working folder.
    """
    return Path(path).expanduser().absolute()


#: What the command line prints when the file of agents cannot be read.
AGENTS_FILE_HINT = """\
The file declares each agent with an id, a role and a token. Create it with at
least the owner:

    - agent: guilherme
      role: owner
      token: <the token printed by "hippocampus token">

Where only variables can be set, give the same declaration as JSON text in
HIPPOCAMPUS_AGENTS. Every variable is listed, with its meaning, in env.example."""


class ConfigurationError(ValueError):
    """Raised when the configuration is missing something or contradicts itself.

    It is raised before the server starts, so that a misconfigured service
    never comes up in an unintended state, such as open to everyone.
    """

    def __init__(
        self, message: str, *, variable: str | None = None, hint: str | None = None
    ) -> None:
        suffix = f" (check {ENV_PREFIX}{variable})" if variable else ""
        super().__init__(f"{message}{suffix}")
        #: What to do about the error, shown by the command line.
        self.hint = hint
        self.variable = variable


@dataclass(frozen=True)
class Settings:
    """Every setting of the service, with its defaults."""

    #: Folder of the base to serve.
    base_path: Path = field(default_factory=Path.cwd)
    #: Folder for derived files. ``None`` means ``.hippocampus`` inside the base.
    data_dir: Path | None = None
    #: File declaring the agents. ``None`` when the declaration comes from the
    #: environment or when authentication is off.
    agents_file: Path | None = None
    #: Declaration of the agents as JSON text. ``None`` when a file is used.
    agents_json: str | None = None
    #: File holding the agents created through the service. ``None`` means
    #: ``agents.json`` in the data folder.
    agents_store: Path | None = None
    #: File holding the direct messages between agents. ``None`` means
    #: ``inbox.json`` in the data folder.
    inbox_store: Path | None = None
    #: File holding the ordered log of accepted writes. ``None`` means
    #: ``changes.json`` in the data folder.
    changes_store: Path | None = None
    #: Which service turns text into vectors: ``voyage`` or ``openai``.
    embedding_provider: str = DEFAULT_PROVIDER
    #: Key of that service, read from the environment and never written
    #: anywhere. ``None`` leaves the embedding of documents off.
    embedding_api_key: str | None = None
    #: Model that turns text into vectors. ``None`` means the provider's own.
    embedding_model: str | None = None
    #: Address of the endpoint, when it is not the provider's own.
    embedding_url: str | None = None
    #: File holding the chunks of documents and their vectors. ``None`` means
    #: ``vectors.sqlite3`` in the data folder.
    vectors_store: Path | None = None
    #: Whether every request must carry a valid token.
    require_auth: bool = True
    #: ``auto``, ``on`` or ``off``: when writes are committed to git.
    git_mode: str = "auto"
    #: Address of the remote repository that receives a copy of the base.
    #: ``None`` turns the backup off.
    backup_remote: str | None = None
    #: Token for an http or https remote. It never enters the base.
    backup_token: str | None = None
    #: Branch of the remote that receives the base. ``None`` means the branch
    #: checked out.
    backup_branch: str | None = None
    #: Seconds to wait after a write before pushing.
    backup_delay: float = DEFAULT_DELAY_SECONDS
    #: Seconds to wait before trying again after a failed attempt.
    backup_retry: float = DEFAULT_RETRY_SECONDS
    #: Public address of the service, such as ``https://memory.example.com``. Setting it
    #: turns on OAuth for hosted MCP clients; ``None`` leaves bearer tokens as the only way in.
    public_url: str | None = None
    #: File holding the OAuth clients and grants. ``None`` means ``oauth.json`` in the data
    #: folder.
    oauth_store: Path | None = None
    #: Address the server listens on.
    host: str = "127.0.0.1"
    #: Port the server listens on.
    port: int = 8000
    #: Log level name, such as ``info``.
    log_level: str = "info"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """Build the settings from ``env``, which defaults to the process environment.

        An empty or blank variable counts as unset. Raises
        :class:`ConfigurationError` when a value has the wrong kind.
        """
        source = os.environ if env is None else env

        def read(name: str) -> str | None:
            value = source.get(ENV_PREFIX + name, "")
            return value.strip() or None

        def read_bool(name: str, default: bool) -> bool:
            value = read(name)
            if value is None:
                return default
            if value.lower() in _TRUE_WORDS:
                return True
            if value.lower() in _FALSE_WORDS:
                return False
            raise ConfigurationError(f"must be true or false, not {value!r}", variable=name)

        def read_int(name: str, default: int) -> int:
            value = read(name)
            if value is None:
                return default
            try:
                return int(value)
            except ValueError:
                raise ConfigurationError(
                    f"must be a whole number, not {value!r}", variable=name
                ) from None

        def read_seconds(name: str, default: float) -> float:
            value = read(name)
            if value is None:
                return default
            try:
                seconds = float(value)
            except ValueError:
                raise ConfigurationError(
                    f"must be a number of seconds, not {value!r}", variable=name
                ) from None
            if seconds < 0:
                raise ConfigurationError("must not be negative", variable=name)
            return seconds

        agents_file = read("AGENTS_FILE")
        data_dir = read("DATA_DIR")
        agents_store = read("AGENTS_STORE")
        oauth_store = read("OAUTH_STORE")
        inbox_store = read("INBOX_STORE")
        changes_store = read("CHANGES_STORE")
        vectors_store = read("VECTORS_STORE")
        return cls(
            base_path=_absolute(read("BASE") or "."),
            data_dir=_absolute(data_dir) if data_dir else None,
            agents_file=_absolute(agents_file) if agents_file else None,
            agents_json=read("AGENTS"),
            agents_store=_absolute(agents_store) if agents_store else None,
            public_url=(read("PUBLIC_URL") or "").rstrip("/") or None,
            oauth_store=_absolute(oauth_store) if oauth_store else None,
            inbox_store=_absolute(inbox_store) if inbox_store else None,
            changes_store=_absolute(changes_store) if changes_store else None,
            embedding_provider=read("EMBEDDING_PROVIDER") or DEFAULT_PROVIDER,
            embedding_api_key=read("EMBEDDING_API_KEY"),
            embedding_model=read("EMBEDDING_MODEL"),
            embedding_url=read("EMBEDDING_URL"),
            vectors_store=_absolute(vectors_store) if vectors_store else None,
            require_auth=read_bool("REQUIRE_AUTH", True),
            git_mode=read("GIT") or "auto",
            backup_remote=read("BACKUP_REMOTE"),
            backup_token=read("BACKUP_TOKEN"),
            backup_branch=read("BACKUP_BRANCH"),
            backup_delay=read_seconds("BACKUP_DELAY", DEFAULT_DELAY_SECONDS),
            backup_retry=read_seconds("BACKUP_RETRY", DEFAULT_RETRY_SECONDS),
            host=read("HOST") or "127.0.0.1",
            port=read_int("PORT", 8000),
            log_level=(read("LOG_LEVEL") or "info").lower(),
        )

    @property
    def index_path(self) -> Path:
        """Path of the search index database."""
        folder = self.data_dir or (self.base_path / DEFAULT_DATA_DIR_NAME)
        return folder / "index.sqlite3"

    @property
    def agents_store_path(self) -> Path:
        """Path of the file holding the agents created through the service."""
        folder = self.data_dir or (self.base_path / DEFAULT_DATA_DIR_NAME)
        return self.agents_store if self.agents_store is not None else folder / "agents.json"

    @property
    def oauth_store_path(self) -> Path:
        """Path of the file holding the OAuth clients and grants."""
        folder = self.data_dir or (self.base_path / DEFAULT_DATA_DIR_NAME)
        return self.oauth_store if self.oauth_store is not None else folder / "oauth.json"

    @property
    def oauth_enabled(self) -> bool:
        """Whether hosted MCP clients may connect through OAuth."""
        return self.public_url is not None and self.require_auth

    @property
    def inbox_store_path(self) -> Path:
        """Path of the file holding the direct messages between agents."""
        folder = self.data_dir or (self.base_path / DEFAULT_DATA_DIR_NAME)
        return self.inbox_store if self.inbox_store is not None else folder / "inbox.json"

    @property
    def changes_store_path(self) -> Path:
        """Path of the file holding the ordered log of accepted writes."""
        folder = self.data_dir or (self.base_path / DEFAULT_DATA_DIR_NAME)
        return self.changes_store if self.changes_store is not None else folder / "changes.json"

    @property
    def vectors_store_path(self) -> Path:
        """Path of the file holding the chunks of documents and their vectors."""
        folder = self.data_dir or (self.base_path / DEFAULT_DATA_DIR_NAME)
        if self.vectors_store is not None:
            return self.vectors_store
        return folder / "vectors.sqlite3"

    @property
    def note_vectors_store_path(self) -> Path:
        """Path of the file holding the vectors of the notes.

        It sits beside the file of documents, so that it lives on the same
        volume and a restart does not pay to embed the whole base again.
        """
        return self.vectors_store_path.parent / "note-vectors.sqlite3"

    def validate(self) -> None:
        """Fail early, with a clear message, on a configuration that cannot run.

        A service that requires authentication needs at least one agent
        declared. Without one, it would reject every request.
        """
        if self.embedding_provider not in PROVIDERS:
            known = ", ".join(sorted(PROVIDERS))
            raise ConfigurationError(
                f"the embedding provider must be one of {known}, not"
                f" {self.embedding_provider!r}. To reach another service that speaks the same"
                " shape, keep one of those and set HIPPOCAMPUS_EMBEDDING_URL",
                variable="EMBEDDING_PROVIDER",
            )
        if self.git_mode not in _GIT_MODES:
            raise ConfigurationError(
                f"git mode must be one of {', '.join(_GIT_MODES)}, not {self.git_mode!r}",
                variable="GIT",
            )
        if self.public_url is not None:
            parts = urlsplit(self.public_url)
            local = parts.hostname in ("localhost", "127.0.0.1", "::1")
            if (
                not parts.hostname
                or parts.path not in ("", "/")
                or parts.query
                or parts.fragment
                or not (parts.scheme == "https" or (parts.scheme == "http" and local))
            ):
                raise ConfigurationError(
                    "the public address must be https, with no path, such as"
                    " https://memory.example.com (http only on localhost)",
                    variable="PUBLIC_URL",
                )
        if self.backup_remote is not None and self.git_mode == "off":
            raise ConfigurationError(
                "a backup remote is set but git mode is off;"
                " the backup pushes commits, so the base has to be versioned",
                variable="GIT",
            )
        if self.require_auth and self.agents_file is None and self.agents_json is None:
            raise ConfigurationError(
                "authentication is required but no agent is declared;"
                " set an agents file or pass the declaration as JSON",
                variable="AGENTS_FILE",
            )

    def load_agents(self) -> StaticTokenStore | None:
        """Return the agents declared, or ``None`` when authentication is off.

        Raises :class:`ConfigurationError` when the declaration cannot be read
        or is not valid.
        """
        if not self.require_auth:
            return None
        # The file is used when it exists. A file that is only named, as the
        # image of the container names it, gives way to the declaration given
        # as text.
        if self.agents_file is not None and (
            self.agents_file.is_file() or self.agents_json is None
        ):
            try:
                text = self.agents_file.read_text(encoding="utf-8")
            except OSError as exc:
                raise ConfigurationError(
                    f"cannot read the agents file {self.agents_file}: {exc.strerror}",
                    variable="AGENTS_FILE",
                    hint=AGENTS_FILE_HINT,
                ) from exc
        elif self.agents_json is not None:
            text = self.agents_json
        else:  # validate() runs first and refuses this configuration
            raise ConfigurationError("no agent is declared", variable="AGENTS_FILE")
        try:
            declared: Any = yaml.safe_load(text)
            return StaticTokenStore.from_config(declared)
        except (ValueError, yaml.YAMLError) as exc:
            raise ConfigurationError(
                f"the agents declaration is not valid: {exc}", variable="AGENTS_FILE"
            ) from exc
