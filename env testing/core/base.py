import functools
import threading
from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, Optional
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

    def _is_physical(self) -> bool:
        """True for a real phone (not an emulator, not the simulator)."""
        return (not self.adb.is_simulated and bool(self.adb.device_id)
                and not ADBClient.is_emulator_serial(self.adb.device_id))

    @staticmethod
    def rejection(output: Any) -> Optional[str]:
        """Why Android refused a shell command, or None if it did not.

        Xiaomi/MIUI and some other phones deny input events and global settings to adb until
        'USB debugging (Security settings)' is on. The command then prints a SecurityException,
        and recording it as APPLIED would let attribution blame a stressor that never happened.
        """
        text = str(output or "")
        if "SecurityException" in text or "Permission denial" in text or "Permission Denial" in text:
            return ("Android denied the command to adb; on Xiaomi/MIUI enable Developer options > "
                    "'USB debugging (Security settings)'")
        return None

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
