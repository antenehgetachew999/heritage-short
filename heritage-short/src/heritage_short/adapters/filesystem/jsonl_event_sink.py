from __future__ import annotations

from heritage_short.application.ports.workflow_engine import WorkflowTaskStateEvent
from heritage_short.application.ports.workflow_state import (
    WorkflowEventSinkPort,
    WorkflowRunEvent,
)
from heritage_short.infrastructure.logging_jsonl import JsonlLogger


class JsonlWorkflowEventSink(WorkflowEventSinkPort):
    """Bridges workflow lifecycle events into the append-only JSONL logger."""

    def __init__(self, logger: JsonlLogger) -> None:
        self.logger = logger

    def emit_record(self, record: dict[str, object]) -> None:
        """Append a free-form record (used for per-call `model_call` lines)."""
        self.logger.append(dict(record))

    def emit(self, event: WorkflowRunEvent | WorkflowTaskStateEvent) -> None:
        if isinstance(event, WorkflowRunEvent):
            self.logger.append(
                {
                    "event": event.event,
                    "run_id": event.run_id,
                    "status": event.status,
                    "resumed": event.resumed,
                    "resume_count": event.resume_count,
                    "target_stages": (
                        list(event.target_stages) if event.target_stages is not None else None
                    ),
                    "target_shots": (
                        list(event.target_shots) if event.target_shots is not None else None
                    ),
                    "details": event.details,
                }
            )
            return

        self.logger.append(
            {
                "event": f"workflow_task_{event.status}",
                "run_id": event.run_id,
                "task_id": event.task_id,
                "stage": event.stage,
                "shot_id": event.shot_id,
                "status": event.status,
                "attempt": event.attempt,
                "fingerprint": event.fingerprint,
                "cache_hit": event.cache_hit,
                "reason": event.reason,
                "error": event.error,
                "error_category": event.error_category,
            }
        )
