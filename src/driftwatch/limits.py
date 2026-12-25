from dataclasses import dataclass

from driftwatch.errors import LimitError


@dataclass(frozen=True, slots=True)
class Limits:
    max_bytes: int = 64 * 1024 * 1024
    max_depth: int = 128
    max_nodes: int = 4_000_000
    max_work: int = 40_000_000
    max_validation_depth: int = 140
    max_pattern_seconds: float = 5.0


DEFAULT_LIMITS = Limits()


class Budget:
    __slots__ = ("_remaining", "_total")

    def __init__(self, total: int) -> None:
        self._total = total
        self._remaining = total

    @property
    def spent(self) -> int:
        return self._total - self._remaining

    def spend(self, amount: int = 1) -> None:
        self._remaining -= amount
        if self._remaining < 0:
            raise LimitError(f"document is too complex: more than {self._total} steps are needed")
