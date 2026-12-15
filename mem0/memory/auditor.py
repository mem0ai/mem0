"""Read-only consistency auditing for self-hosted Mem0 deployments.

A memory write touches more than one store: the vector store holds the
memory itself and the history database holds its ADD/UPDATE/DELETE trail.
A partial failure (a crash or restart between the two writes) can leave
the stores disagreeing, and until now the only way to find out was to
inspect each backend by hand.

This module is the pure, I/O-free half of the auditor: callers fetch the
records for one scope plus the history state, and :func:`audit_records`
returns a structured report. Nothing here mutates anything, and memory
content is never copied into the report -- only ids, kinds and counts --
so a report is safe to log or attach to a support ticket.
"""

import hashlib
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

SCOPE_KEYS = ("user_id", "agent_id", "run_id")


@dataclass(frozen=True)
class Inconsistency:
    """One detected disagreement between the vector store and history."""

    kind: str
    memory_id: str
    detail: str
    related_ids: Tuple[str, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "memory_id": self.memory_id,
            "detail": self.detail,
            "related_ids": list(self.related_ids),
        }


@dataclass
class AuditReport:
    """Structured result of one scoped consistency audit."""

    scope: Dict[str, Any]
    scanned_memories: int
    inconsistencies: List[Inconsistency] = field(default_factory=list)
    checks_run: List[str] = field(default_factory=list)
    truncated: bool = False
    id: str = field(default_factory=lambda: str(uuid.uuid4()))

    @property
    def ok(self) -> bool:
        return not self.inconsistencies

    @property
    def summary(self) -> Dict[str, int]:
        counts: Dict[str, int] = {"total": len(self.inconsistencies)}
        for item in self.inconsistencies:
            counts[item.kind] = counts.get(item.kind, 0) + 1
        return counts

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "scope": dict(self.scope),
            "scanned_memories": self.scanned_memories,
            "truncated": self.truncated,
            "checks_run": list(self.checks_run),
            "ok": self.ok,
            "summary": self.summary,
            "inconsistencies": [item.to_dict() for item in self.inconsistencies],
        }


def records_from_vector_rows(rows: Iterable[Any]) -> List[Dict[str, Any]]:
    """Normalize vector-store rows (objects or dicts) to audit records."""
    records = []
    for row in rows or []:
        if isinstance(row, Mapping):
            payload = row.get("payload") or {}
            records.append({"id": row.get("id"), "payload": dict(payload)})
        else:
            payload = getattr(row, "payload", None) or {}
            records.append({"id": getattr(row, "id", None), "payload": dict(payload)})
    return records


def _logical_key(payload: Mapping[str, Any]) -> Optional[Tuple[Any, ...]]:
    """Identity of a logical memory: its scope plus content hash."""
    content_hash = payload.get("hash")
    if not content_hash:
        data = payload.get("data")
        if not data:
            return None
        content_hash = hashlib.md5(str(data).encode("utf-8")).hexdigest()
    return tuple(payload.get(key) for key in SCOPE_KEYS) + (content_hash,)


def audit_records(
    records: Iterable[Mapping[str, Any]],
    *,
    scope: Mapping[str, Any],
    history_state: Optional[Mapping[str, Mapping[str, Any]]] = None,
    orphaned_history_ids: Optional[Iterable[str]] = None,
    truncated: bool = False,
) -> AuditReport:
    """Audit one scope's memory records against the history state.

    Args:
        records: ``{"id": ..., "payload": {...}}`` mappings for the scope.
        scope: The requested entity scope, e.g. ``{"user_id": "u1"}``.
        history_state: Latest history event per memory id, as returned by
            ``SQLiteManager.get_history_state``. When omitted, the history
            checks are skipped (and absent from ``checks_run``).
        orphaned_history_ids: History memory ids the caller verified have
            no vector record. Verified by the caller because the history
            table carries no scope columns, so this cannot be decided from
            the scoped records alone.
        truncated: True when the scan hit its batch cap, so absence from
            ``records`` does not prove absence from the store.
    """
    records = list(records)
    checks_run = ["duplicate_memory_id", "missing_scope", "scope_mismatch", "duplicate_logical_memory"]
    if history_state is not None:
        checks_run += ["orphaned_vector", "deleted_but_present"]
    if orphaned_history_ids is not None:
        checks_run.append("orphaned_history")

    inconsistencies: List[Inconsistency] = []
    seen_ids: Dict[str, int] = {}
    logical_groups: Dict[Tuple[Any, ...], List[str]] = {}

    for record in records:
        memory_id = record.get("id")
        payload = record.get("payload") or {}
        if not memory_id:
            inconsistencies.append(Inconsistency("missing_id", "", "vector record has no memory id"))
            continue
        memory_id = str(memory_id)
        seen_ids[memory_id] = seen_ids.get(memory_id, 0) + 1

        if not any(payload.get(key) for key in SCOPE_KEYS):
            inconsistencies.append(
                Inconsistency(
                    "missing_scope",
                    memory_id,
                    "payload carries none of user_id/agent_id/run_id",
                )
            )
        else:
            mismatched = [key for key, value in scope.items() if payload.get(key) != value]
            if mismatched:
                inconsistencies.append(
                    Inconsistency(
                        "scope_mismatch",
                        memory_id,
                        f"payload scope does not match the audited scope on: {', '.join(sorted(mismatched))}",
                    )
                )

        logical_key = _logical_key(payload)
        if logical_key is not None:
            logical_groups.setdefault(logical_key, []).append(memory_id)

        if history_state is not None:
            state = history_state.get(memory_id)
            if state is None:
                inconsistencies.append(
                    Inconsistency(
                        "orphaned_vector",
                        memory_id,
                        "memory exists in the vector store with no history record",
                    )
                )
            elif state.get("is_deleted") or state.get("event") == "DELETE":
                inconsistencies.append(
                    Inconsistency(
                        "deleted_but_present",
                        memory_id,
                        "latest history event is DELETE but the memory is still in the vector store",
                    )
                )

    for memory_id, count in seen_ids.items():
        if count > 1:
            inconsistencies.append(
                Inconsistency(
                    "duplicate_memory_id",
                    memory_id,
                    f"memory id appears {count} times in the scan",
                )
            )

    for ids in logical_groups.values():
        distinct = sorted(set(ids))
        if len(distinct) > 1:
            inconsistencies.append(
                Inconsistency(
                    "duplicate_logical_memory",
                    distinct[0],
                    "same scope and content hash stored under multiple memory ids",
                    related_ids=tuple(distinct[1:]),
                )
            )

    for memory_id in orphaned_history_ids or []:
        inconsistencies.append(
            Inconsistency(
                "orphaned_history",
                str(memory_id),
                "history record exists with no memory in the vector store",
            )
        )

    inconsistencies.sort(key=lambda item: (item.kind, item.memory_id))
    return AuditReport(
        scope=dict(scope),
        scanned_memories=len(records),
        inconsistencies=inconsistencies,
        checks_run=checks_run,
        truncated=truncated,
    )
