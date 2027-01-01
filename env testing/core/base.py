import functools
import threading
from abc import ABC, abstractmethod
from typing import Any, Callable, Dict
from core.adb_client import ADBClient
from core.event_logger import EventLogger

_injection_depth = threading.local()


def injection(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Marks a stressor method as one injection for latency accounting.

    EventLogger reports the adb time accumulated since it last asked. Without a fresh start, adb
    reads made between injections (telemetry snapshots, read-backs) are added to the next
    injection's latency. The outermost decorated call on a thread therefore drops that backlog.
    """
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        depth = getattr(_injection_depth, "n", 0)
        if depth == 0:
            consume = getattr(self.adb, "consume_latency_ms", None)
            if callable(consume):
                consume()
        _injection_depth.n = depth + 1
        try:
            return fn(self, *args, **kwargs)
        finally:
            _injection_depth.n = depth
    return wrapper


class BaseStressor(ABC):
    """Abstract base class for all environmental perturbation stressors."""

    def __init__(self, adb: ADBClient, logger: EventLogger, category: str):
        self.adb = adb
        self.logger = logger
        self.category = category
        self.is_active: bool = False
        self.current_state: Dict[str, Any] = {}

    @abstractmethod
    def apply(self, **kwargs) -> bool:
        """Applies specific perturbation condition."""
        pass

    @abstractmethod
    def revert(self) -> bool:
        """Reverts perturbation back to nominal baseline."""
        pass

    def get_state(self) -> Dict[str, Any]:
        """Returns the current stress state dictionary."""
        return {
            "category": self.category,
            "is_active": self.is_active,
            "state": self.current_state
        }
