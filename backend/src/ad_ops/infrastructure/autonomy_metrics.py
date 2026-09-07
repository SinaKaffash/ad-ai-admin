"""Process-local metric primitives suitable for export by the application metrics endpoint."""

from collections import Counter
from threading import Lock

from ad_ops.domains.ai_runtime.autonomy import AutonomyCandidate, AutonomyDecision


class InMemoryAutonomyMetrics:
    """Thread-safe counters; labels are bounded and contain no tenant/customer identifiers."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._counters: Counter[str] = Counter()

    def record_evaluation(self, result: AutonomyDecision, candidate: AutonomyCandidate) -> None:
        with self._lock:
            self._counters["autonomy.evaluations.total"] += 1
            self._counters[f"autonomy.evaluations.{result.disposition.value}"] += 1
            self._counters["autonomy.latency_ms.total"] += candidate.model_latency_ms
            self._counters["autonomy.cost_minor_units.total"] += candidate.model_cost_minor_units

    def record_send(self) -> None:
        with self._lock:
            self._counters["autonomy.sends.total"] += 1

    def record_takeover(self) -> None:
        with self._lock:
            self._counters["autonomy.takeovers.total"] += 1

    def record_correction(self) -> None:
        with self._lock:
            self._counters["autonomy.corrections.total"] += 1

    def record_failure(self) -> None:
        with self._lock:
            self._counters["autonomy.failures.total"] += 1

    def snapshot(self) -> dict[str, int | float]:
        with self._lock:
            values: dict[str, int | float] = dict(self._counters)
        evaluations = int(values.get("autonomy.evaluations.total", 0))
        sent = int(values.get("autonomy.evaluations.auto_send", 0))
        values["autonomy.rate"] = sent / evaluations if evaluations else 0.0
        return values
