"""Data contracts for audit trail records, summary metrics, and atomic JSON exports."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class QueryTrailEntry:
    """Single audited membrane filter query execution record."""

    event_id: int
    query_hash: str
    raw_query: str
    dict_version: str
    config_hash: str
    blocked_count: int
    is_ood: bool
    top_sku_id: str | None
    created_at: str
    top_k: int | None = None
    explicit_solvents: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        """Serialize audit trail entry."""
        return {
            "event_id": self.event_id,
            "query_hash": self.query_hash,
            "raw_query": self.raw_query,
            "dict_version": self.dict_version,
            "config_hash": self.config_hash,
            "blocked_count": self.blocked_count,
            "is_ood": self.is_ood,
            "top_sku_id": self.top_sku_id,
            "created_at": self.created_at,
            "top_k": self.top_k,
            "explicit_solvents": list(self.explicit_solvents),
        }


@dataclass(frozen=True)
class TrailVersionCount:
    """Event count bucketed by one (dict_version, config_hash) pair."""

    dict_version: str
    config_hash: str
    events: int

    def to_dict(self) -> dict[str, object]:
        """Serialize per-version event count."""
        return {
            "dict_version": self.dict_version,
            "config_hash": self.config_hash,
            "events": self.events,
        }


@dataclass(frozen=True)
class TrailSummaryStats:
    """Aggregated statistics across audited query events.

    汇总严格区分: 词典版本(按 version+hash 分桶并单列激活版本事件数)、
    截断条数(window_limit 截断窗口)与显式溶剂(显式溶剂事件数)。
    """

    dict_version: str
    config_hash: str
    total_events: int
    ood_rejected_events: int
    swell_blocked_events: int
    cached_query_results: int
    window_limit: int = 0
    active_version_events: int = 0
    explicit_solvent_events: int = 0
    version_counts: tuple[TrailVersionCount, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        """Serialize trail summary statistics."""
        return {
            "dict_version": self.dict_version,
            "config_hash": self.config_hash,
            "total_events": self.total_events,
            "ood_rejected_events": self.ood_rejected_events,
            "swell_blocked_events": self.swell_blocked_events,
            "cached_query_results": self.cached_query_results,
            "window_limit": self.window_limit,
            "active_version_events": self.active_version_events,
            "explicit_solvent_events": self.explicit_solvent_events,
            "version_counts": [vc.to_dict() for vc in self.version_counts],
        }


@dataclass(frozen=True)
class TrailSnapshotExport:
    """Metadata describing an atomically written audit snapshot file."""

    export_path: str
    dict_version: str
    config_hash: str
    exported_count: int
    entries: tuple[QueryTrailEntry, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        """Serialize export summary."""
        return {
            "export_path": self.export_path,
            "dict_version": self.dict_version,
            "config_hash": self.config_hash,
            "exported_count": self.exported_count,
            "entries": [e.to_dict() for e in self.entries],
        }
