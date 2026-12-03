"""The operations of a base, independent of transport.

:mod:`~hippocampus_memory.service.service` assembles them from three groups:
:mod:`~hippocampus_memory.service.memory`, :mod:`~hippocampus_memory.service.tasks`
and :mod:`~hippocampus_memory.service.agents`, all built on the shared parts in
:mod:`~hippocampus_memory.service.base`.
"""

from .base import Limits
from .service import BrainService

__all__ = ["BrainService", "Limits"]
