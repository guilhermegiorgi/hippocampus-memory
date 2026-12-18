"""Building a service from its configuration.

This is the one place where the storage, the git backend, the search index, the
agents and the backup are put together, so that the server and the command line
build them the same way.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from .backup import BackupSync
from .config import Settings
from .domain.errors import StorageError
from .domain.identity import Agent
from .domain.layout import TYPES_FILENAME
from .rules.scope import HANDOFFS_FOLDER
from .service import BrainService
from .storage.agents import AgentRegistry
from .storage.base import BrainBase
from .storage.changes import ChangeLog
from .storage.embeddings import Embedder, HttpEmbedder, provider_named
from .storage.git import CliGit, GitBackend
from .storage.inbox import InboxStore
from .storage.note_vectors import NoteVectorStore
from .storage.remote import (
    OUTSIDE_AUTHOR_ID,
    OUTSIDE_MESSAGE,
    RemoteGit,
    clone_into,
    is_empty_folder,
)
from .storage.search import SearchIndex
from .storage.vectors import VectorStore

logger = logging.getLogger(__name__)

#: Files at the root of a base that are part of its content.
_ROOT_FILES = ("handoff.md", HANDOFFS_FOLDER, "AGENTS.md", "CLAUDE.md", TYPES_FILENAME)


def build_embedder(settings: Settings) -> Embedder | None:
    """Build what turns text into vectors, or ``None`` when none is configured.

    Neither a key nor an address means the service runs without searching
    documents: notes, tasks and everything else work as before, and ingesting a
    document is refused with a message saying which setting to fill in. An
    address on its own is enough, because a local server often asks for no
    credential. The key is read from the environment and never written to the
    base, to a note or to a log.
    """
    if not settings.embedding_api_key and not settings.embedding_url:
        return None
    provider = provider_named(settings.embedding_provider)
    return HttpEmbedder(
        provider,
        settings.embedding_api_key or "",
        settings.embedding_model,
        url=settings.embedding_url,
    )


def build_service(
    settings: Settings, *, declared_agents: Sequence[Agent] = ()
) -> tuple[BrainService, SearchIndex]:
    """Build the service for the base configured in ``settings``.

    ``declared_agents`` are the agents admitted by the configuration. Returns
    the service and its search index, so that the caller can close the index
    when the application stops; the service closes the rest with
    :meth:`~hippocampus_memory.service.base.ServiceCore.close`. Raises
    :class:`StorageError` when the base folder does not exist, when the file of
    created agents cannot be read, or when git is required but missing.
    """
    registry = AgentRegistry(settings.agents_store_path)
    inbox = InboxStore(settings.inbox_store_path)
    changes = ChangeLog(settings.changes_store_path)
    base = BrainBase(settings.base_path)
    if not base.root.is_dir():
        raise StorageError(f"the base folder does not exist: {base.root}")
    index = SearchIndex(settings.index_path)
    # The file of chunks is opened only now: it creates the folder it lives in,
    # and doing that earlier would hide a base folder that does not exist.
    try:
        git: GitBackend = CliGit.open(base.root, mode=settings.git_mode)
        vectors = VectorStore(settings.vectors_store_path)
        note_vectors = NoteVectorStore(settings.note_vectors_store_path)
    except StorageError:
        index.close()
        raise
    service = BrainService(
        base,
        index,
        git,
        registry=registry,
        inbox=inbox,
        changes=changes,
        vectors=vectors,
        note_vectors=note_vectors,
        embedder=build_embedder(settings),
        declared_agents=declared_agents,
    )
    return service, index


def content_paths(base: BrainBase) -> list[str]:
    """Return the paths of a base that hold its content.

    Everything else in the folder is left alone by the backup. A change made by
    hand in one of these paths is committed before the base is pushed.
    """
    return [*base.layout.scan_folders, *base.layout.fixed_files, *_ROOT_FILES]


def restore_from_backup(settings: Settings) -> bool:
    """Bring the base back from its remote when the base folder is empty.

    A container whose disk was wiped, or a new machine, starts with an empty
    folder and a backup remote in its configuration. Without this, a new base
    would be created there, and its history would have nothing in common with
    the one on the remote. Returns ``True`` when the base was cloned, and
    ``False`` when there is no remote, when the folder already holds something,
    or when the remote has nothing yet. Raises :class:`StorageError` when the
    remote cannot be reached, so that the service does not start on a base
    that is not the one its owner keeps.
    """
    if settings.backup_remote is None or not is_empty_folder(settings.base_path):
        return False
    restored = clone_into(
        settings.base_path,
        settings.backup_remote,
        branch=settings.backup_branch,
        token=settings.backup_token,
    )
    if restored:
        logger.info("Brought the base back from its backup into %s.", settings.base_path)
    return restored


def build_backup(settings: Settings, service: BrainService) -> BackupSync | None:
    """Attach the base to its remote repository, when one is configured.

    Returns ``None`` when no remote is set. Raises :class:`StorageError` when
    the base is not the root of its own git repository or when the remote
    address carries a credential.
    """
    if settings.backup_remote is None:
        return None
    base = service.base
    remote = RemoteGit.open(
        base.root,
        settings.backup_remote,
        branch=settings.backup_branch,
        token=settings.backup_token,
    )

    def sweep() -> None:
        """Commit the changes made in the files by hand since the last sync."""
        remote.commit_paths(content_paths(base), OUTSIDE_AUTHOR_ID, OUTSIDE_MESSAGE)

    sync = BackupSync(
        remote,
        lock=service.lock,
        sweep=sweep,
        rescan=service.rescan,
        delay=settings.backup_delay,
        retry=settings.backup_retry,
    )
    service.on_commit(lambda commit: sync.request())
    return sync
