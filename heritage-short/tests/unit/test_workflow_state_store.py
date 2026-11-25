from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from _pytest.monkeypatch import MonkeyPatch

from heritage_short.adapters.filesystem.workflow_state_store import FilesystemWorkflowStateStore
from heritage_short.application.ports.workflow_state import (
    ConcurrentRunLockError,
    CorruptWorkflowStateError,
    WorkflowRunState,
    WorkflowTaskStateRecord,
)


def _sample_state(
    run_id: str = "run_test_1",
    *,
    output_paths: tuple[str, ...] = ("shot.shot_001.generate_keyframe/abc/kf.png",),
) -> WorkflowRunState:
    return WorkflowRunState(
        schema_version="1.0.0",
        run_id=run_id,
        storyboard_sha256="deadbeef",
        status="running",
        pid=1234,
        resume_count=0,
        full_run=False,
        target_stages=("generate_keyframe",),
        target_shots=("shot_001",),
        forced_task_ids=(),
        created_at="2026-11-25T00:00:00+00:00",
        last_resumed_at=None,
        updated_at="2026-11-25T00:01:00+00:00",
        tasks={
            "shot.shot_001.generate_keyframe": WorkflowTaskStateRecord(
                task_id="shot.shot_001.generate_keyframe",
                stage="generate_keyframe",
                shot_id="shot_001",
                status="succeeded",
                fingerprint="abc",
                output_bundle_hash="bundle123",
                output_paths=output_paths,
                attempts=1,
                total_attempts=1,
                cache_hit=False,
                prior_status=None,
                started_at="2026-11-25T00:00:05+00:00",
                updated_at="2026-11-25T00:01:00+00:00",
            )
        },
    )


def test_state_store_save_and_reload_round_trip(tmp_path: Path) -> None:
    store = FilesystemWorkflowStateStore(runtime_dir=tmp_path)
    state = _sample_state()
    store.save_run_state(state)

    loaded = store.load_run_state("run_test_1")
    assert loaded == state
    resolved = store.resolve_validated_output_path(
        loaded.tasks["shot.shot_001.generate_keyframe"].output_paths[0]  # type: ignore[union-attr]
    )
    expected = (store.artifacts_root / "shot.shot_001.generate_keyframe/abc/kf.png").resolve()
    assert resolved == expected


def test_state_store_atomic_write_preserves_prior_state_and_cleans_temps(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    store = FilesystemWorkflowStateStore(runtime_dir=tmp_path)
    initial = _sample_state()
    store.save_run_state(initial)
    state_path = store.run_state_path("run_test_1")
    original_text = state_path.read_text(encoding="utf-8")

    # Simulate an abandoned temp file from a prior crash.
    abandoned = store.run_state_dir("run_test_1") / "state.abandoned.json.tmp"
    abandoned.write_text("{partial", encoding="utf-8")

    def _failing_replace(self: Path, target: Path) -> Path:
        if self.name.startswith("state.") and target.name == "state.json":
            raise OSError("simulated disk error")
        return Path.replace(self, target)

    monkeypatch.setattr(Path, "replace", _failing_replace)

    updated = _sample_state()
    updated = WorkflowRunState(**{**updated.__dict__, "status": "completed"})
    with pytest.raises(OSError, match="simulated disk error"):
        store.save_run_state(updated)

    assert state_path.read_text(encoding="utf-8") == original_text
    assert not abandoned.exists()
    assert not list(store.run_state_dir("run_test_1").glob("state.*.json.tmp"))


@pytest.mark.parametrize(
    "bad_payload",
    [
        "{not-json",
        json.dumps(["not-a-dict"]),
        json.dumps(
            {"schema_version": "99.0.0", "run_id": "run_bad", "status": "running", "tasks": {}}
        ),
        json.dumps(
            {"schema_version": "1.0.0", "run_id": "other_run", "status": "running", "tasks": {}}
        ),
        json.dumps(
            {"schema_version": "1.0.0", "run_id": "run_bad", "status": "unknown", "tasks": {}}
        ),
    ],
)
def test_state_store_rejects_corrupt_or_outdated_state(tmp_path: Path, bad_payload: str) -> None:
    store = FilesystemWorkflowStateStore(runtime_dir=tmp_path)
    run_dir = store.run_state_dir("run_bad")
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "state.json").write_text(bad_payload, encoding="utf-8")

    with pytest.raises(CorruptWorkflowStateError):
        store.load_run_state("run_bad")


@pytest.mark.parametrize(
    "unsafe_path",
    [
        "/etc/passwd",
        "../outside.png",
        "shot/../../outside.png",
        "",
    ],
)
def test_state_store_rejects_unsafe_output_paths_on_save_and_load(
    tmp_path: Path,
    unsafe_path: str,
) -> None:
    store = FilesystemWorkflowStateStore(runtime_dir=tmp_path)
    bad_state = _sample_state("run_unsafe", output_paths=(unsafe_path,))
    with pytest.raises(CorruptWorkflowStateError):
        store.save_run_state(bad_state)

    # Also test loading a manually tampered state.json with unsafe path.
    good_state = _sample_state("run_unsafe")
    store.save_run_state(good_state)
    state_path = store.run_state_path("run_unsafe")
    raw = json.loads(state_path.read_text(encoding="utf-8"))
    raw["tasks"]["shot.shot_001.generate_keyframe"]["output_paths"] = [unsafe_path]
    state_path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(CorruptWorkflowStateError):
        store.load_run_state("run_unsafe")


def test_state_store_rejects_duplicate_run_lock_in_process_and_cross_process(
    tmp_path: Path,
) -> None:
    store = FilesystemWorkflowStateStore(runtime_dir=tmp_path)

    with store.acquire_run_lock("run_locked"):
        with pytest.raises(ConcurrentRunLockError):
            with store.acquire_run_lock("run_locked"):
                pass

        # Cross-process check using existing .venv python
        script = (
            "from pathlib import Path\n"
            "from heritage_short.adapters.filesystem.workflow_state_store import (\n"
            "    ConcurrentRunLockError,\n"
            "    FilesystemWorkflowStateStore,\n"
            ")\n"
            f"s = FilesystemWorkflowStateStore(Path({str(tmp_path)!r}))\n"
            "try:\n"
            "    with s.acquire_run_lock('run_locked'):\n"
            "        raise SystemExit(2)\n"
            "except ConcurrentRunLockError:\n"
            "    raise SystemExit(0)\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", script],
            check=False,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, proc.stderr
