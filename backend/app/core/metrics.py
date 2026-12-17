"""Low-cardinality Prometheus exposition metrics registry (stdlib-only, zero PII)."""

from __future__ import annotations

import threading
from collections import defaultdict

_FORBIDDEN_LABELS = frozenset(
    {
        "tenant_id",
        "project_id",
        "user_id",
        "actor_id",
        "request_id",
        "document_id",
        "conversation_id",
    }
)

_HTTP_BUCKETS: tuple[float, ...] = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 12.0, 25.0)
_QA_BUCKETS: tuple[float, ...] = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 8.0, 12.0, 25.0)


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def _format_labels(labels: tuple[tuple[str, str], ...]) -> str:
    if not labels:
        return ""
    for k, _ in labels:
        if k in _FORBIDDEN_LABELS:
            raise ValueError(f"High-cardinality/sensitive metric label '{k}' is forbidden")
    inner = ",".join(f'{k}="{_escape_label(v)}"' for k, v in labels)
    return f"{{{inner}}}"


class _MetricsRegistry:
    """Thread-safe in-process Prometheus counter, gauge, and histogram store."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, dict[tuple[tuple[str, str], ...], float]] = defaultdict(
            lambda: defaultdict(float)
        )
        self._gauges: dict[str, dict[tuple[tuple[str, str], ...], float]] = defaultdict(
            dict
        )
        self._hist_buckets: dict[
            str, dict[tuple[tuple[str, str], ...], dict[float, int]]
        ] = defaultdict(dict)
        self._hist_sums: dict[str, dict[tuple[tuple[str, str], ...], float]] = defaultdict(
            lambda: defaultdict(float)
        )
        self._hist_counts: dict[str, dict[tuple[tuple[str, str], ...], int]] = defaultdict(
            lambda: defaultdict(int)
        )

    def inc_counter(
        self, name: str, labels: tuple[tuple[str, str], ...], amount: float = 1.0
    ) -> None:
        _format_labels(labels)
        with self._lock:
            self._counters[name][labels] += amount

    def set_gauge(self, name: str, labels: tuple[tuple[str, str], ...], value: float) -> None:
        _format_labels(labels)
        with self._lock:
            self._gauges[name][labels] = float(value)

    def observe_histogram(
        self,
        name: str,
        labels: tuple[tuple[str, str], ...],
        value: float,
        buckets: tuple[float, ...],
    ) -> None:
        _format_labels(labels)
        with self._lock:
            bucket_map = self._hist_buckets[name].get(labels)
            if bucket_map is None:
                bucket_map = dict.fromkeys(buckets, 0)
                self._hist_buckets[name][labels] = bucket_map
            for bound in buckets:
                if value <= bound:
                    bucket_map[bound] += 1
            self._hist_sums[name][labels] += float(value)
            self._hist_counts[name][labels] += 1

    def reset_for_tests(self) -> None:
        """Reset all in-memory metrics for deterministic isolated tests."""
        with self._lock:
            self._counters.clear()
            self._gauges.clear()
            self._hist_buckets.clear()
            self._hist_sums.clear()
            self._hist_counts.clear()

    def render_prometheus_text(self) -> str:
        """Render current counters, gauges, and histograms in Prometheus 0.0.4 text format."""
        lines: list[str] = []
        with self._lock:
            lines.append(
                "# HELP automind_http_requests_total Total HTTP requests by route template."
            )
            lines.append("# TYPE automind_http_requests_total counter")
            for labels, val in sorted(self._counters["automind_http_requests_total"].items()):
                lines.append(f"automind_http_requests_total{_format_labels(labels)} {val:g}")

            lines.append(
                "# HELP automind_http_request_duration_seconds HTTP latency histogram seconds."
            )
            lines.append("# TYPE automind_http_request_duration_seconds histogram")
            for labels, bmap in sorted(
                self._hist_buckets["automind_http_request_duration_seconds"].items()
            ):
                base_str = _format_labels(labels)
                inner = base_str[1:-1] + "," if base_str else ""
                for bound in sorted(bmap):
                    lines.append(
                        f'automind_http_request_duration_seconds_bucket{{{inner}le="{bound:g}"}} '
                        f"{bmap[bound]}"
                    )
                cnt = self._hist_counts["automind_http_request_duration_seconds"][labels]
                total_sum = self._hist_sums["automind_http_request_duration_seconds"][labels]
                lines.append(
                    f'automind_http_request_duration_seconds_bucket{{{inner}le="+Inf"}} {cnt}'
                )
                lines.append(
                    f"automind_http_request_duration_seconds_sum{base_str} {total_sum:.6f}"
                )
                lines.append(f"automind_http_request_duration_seconds_count{base_str} {cnt}")

            lines.append("# HELP automind_qa_requests_total Total QA requests by outcome status.")
            lines.append("# TYPE automind_qa_requests_total counter")
            for labels, val in sorted(self._counters["automind_qa_requests_total"].items()):
                lines.append(f"automind_qa_requests_total{_format_labels(labels)} {val:g}")

            lines.append(
                "# HELP automind_qa_stage_duration_seconds QA pipeline stage latency seconds."
            )
            lines.append("# TYPE automind_qa_stage_duration_seconds histogram")
            for labels, bmap in sorted(
                self._hist_buckets["automind_qa_stage_duration_seconds"].items()
            ):
                base_str = _format_labels(labels)
                inner = base_str[1:-1] + "," if base_str else ""
                for bound in sorted(bmap):
                    lines.append(
                        f'automind_qa_stage_duration_seconds_bucket{{{inner}le="{bound:g}"}} '
                        f"{bmap[bound]}"
                    )
                cnt = self._hist_counts["automind_qa_stage_duration_seconds"][labels]
                total_sum = self._hist_sums["automind_qa_stage_duration_seconds"][labels]
                lines.append(
                    f'automind_qa_stage_duration_seconds_bucket{{{inner}le="+Inf"}} {cnt}'
                )
                lines.append(f"automind_qa_stage_duration_seconds_sum{base_str} {total_sum:.6f}")
                lines.append(f"automind_qa_stage_duration_seconds_count{base_str} {cnt}")

            lines.append(
                "# HELP automind_security_events_total Low-cardinality security and freeze blocks."
            )
            lines.append("# TYPE automind_security_events_total counter")
            for labels, val in sorted(self._counters["automind_security_events_total"].items()):
                lines.append(f"automind_security_events_total{_format_labels(labels)} {val:g}")

            for gauge_name, help_text in (
                (
                    "automind_ingestion_oldest_queued_seconds",
                    "Age in seconds of oldest queued ingestion job.",
                ),
                (
                    "automind_ingestion_jobs_total",
                    "Current ingestion job count by lifecycle status.",
                ),
                (
                    "automind_budget_unknown_calls_ratio",
                    "Ratio of unknown-state model calls awaiting budget reconciliation.",
                ),
            ):
                lines.append(f"# HELP {gauge_name} {help_text}")
                lines.append(f"# TYPE {gauge_name} gauge")
                for labels, val in sorted(self._gauges[gauge_name].items()):
                    lines.append(f"{gauge_name}{_format_labels(labels)} {val:g}")

        return "\n".join(lines) + "\n"


metrics_registry = _MetricsRegistry()


def record_http_observation(
    *,
    route_template: str,
    method: str,
    status_code: int,
    duration_seconds: float,
) -> None:
    """Record low-cardinality HTTP counter and duration histogram."""
    status_class = f"{status_code // 100}xx"
    metrics_registry.inc_counter(
        "automind_http_requests_total",
        (
            ("route_template", route_template),
            ("method", method.upper()),
            ("status_class", status_class),
        ),
    )
    metrics_registry.observe_histogram(
        "automind_http_request_duration_seconds",
        (("route_template", route_template), ("method", method.upper())),
        duration_seconds,
        _HTTP_BUCKETS,
    )


def record_qa_outcome(status: str) -> None:
    """Increment QA completion outcome counter."""
    metrics_registry.inc_counter("automind_qa_requests_total", (("status", status),))


def record_qa_stage(stage: str, duration_seconds: float) -> None:
    """Observe QA pipeline stage latency."""
    metrics_registry.observe_histogram(
        "automind_qa_stage_duration_seconds",
        (("stage", stage),),
        duration_seconds,
        _QA_BUCKETS,
    )


def record_security_event(category: str) -> None:
    """Increment low-cardinality security denial / freeze / outbound-block metric."""
    metrics_registry.inc_counter("automind_security_events_total", (("category", category),))


def update_operational_gauges(
    *,
    oldest_queued_seconds: float,
    queued_jobs: int,
    running_jobs: int,
    failed_jobs: int,
    unknown_calls_ratio: float,
) -> None:
    """Update DB-scraped operational gauges without per-tenant labels."""
    metrics_registry.set_gauge(
        "automind_ingestion_oldest_queued_seconds", (), oldest_queued_seconds
    )
    metrics_registry.set_gauge(
        "automind_ingestion_jobs_total", (("status", "queued"),), queued_jobs
    )
    metrics_registry.set_gauge(
        "automind_ingestion_jobs_total", (("status", "running"),), running_jobs
    )
    metrics_registry.set_gauge(
        "automind_ingestion_jobs_total", (("status", "failed"),), failed_jobs
    )
    metrics_registry.set_gauge("automind_budget_unknown_calls_ratio", (), unknown_calls_ratio)
