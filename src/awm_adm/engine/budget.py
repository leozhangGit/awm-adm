"""Cooperative work/time limits shared by enumeration and interpretation."""

from dataclasses import dataclass, field
from time import monotonic

from .errors import ResourceLimit


@dataclass
class Budget:
    max_work: int = 1_000_000
    max_seconds: float = 10.0
    used: int = field(default=0, init=False)
    _started: float = field(default_factory=monotonic, init=False, repr=False)

    def __post_init__(self):
        if type(self.max_work) is not int or self.max_work < 1:
            raise ValueError("max_work must be a positive integer")
        if not 0 < self.max_seconds < float("inf"):
            raise ValueError("max_seconds must be finite and positive")

    def tick(self, amount=1):
        self.used += amount
        elapsed = monotonic() - self._started
        if self.used > self.max_work or elapsed > self.max_seconds:
            exhausted = []
            if self.used > self.max_work:
                exhausted.append("work")
            if elapsed > self.max_seconds:
                exhausted.append("time")
            raise ResourceLimit(
                "Computation budget exhausted",
                work=self.used,
                work_limit=self.max_work,
                elapsed_ms=int(elapsed * 1000),
                time_limit_ms=int(self.max_seconds * 1000),
                exhausted=exhausted,
            )

    @property
    def remaining_seconds(self):
        """Remaining cooperative time, suitable for clamping provider I/O waits."""
        return max(0.0, self.max_seconds - (monotonic() - self._started))

    def integer(self, value):
        self.tick()
        if value.bit_length() > 1024:
            raise ResourceLimit("Intermediate integer exceeds 1024 bits")
        return value
