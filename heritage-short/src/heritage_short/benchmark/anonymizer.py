from __future__ import annotations

import json
import random
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from heritage_short.benchmark.models import (
    BenchmarkOperationalRecord,
    BenchmarkScenarioSpec,
)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    tmp_path.replace(path)


def verify_blind_anonymization(
    review_pack_path: Path,
    forbidden_terms: Sequence[str],
) -> None:
    """Assert that provider/model identifiers do not leak into the blinded review pack."""
    raw = review_pack_path.read_text(encoding="utf-8").lower()
    for term in forbidden_terms:
        cleaned = term.strip().lower()
        if len(cleaned) >= 3 and cleaned in raw:
            raise ValueError(
                f"Blind review pack '{review_pack_path}' leaked forbidden identifier '{term}'."
            )
    pack_dir = review_pack_path.parent
    for file_path in pack_dir.rglob("*"):
        if file_path.is_file() and file_path.name != "review_pack.json":
            fname = file_path.name.lower()
            for term in forbidden_terms:
                cleaned = term.strip().lower()
                if len(cleaned) >= 3 and cleaned in fname:
                    raise ValueError(
                        f"Blinded artifact filename '{file_path.name}' leaked '{term}'."
                    )


def build_blind_review_pack(
    benchmark_dir: Path,
    scenarios: Sequence[BenchmarkScenarioSpec],
    records: Sequence[BenchmarkOperationalRecord],
    *,
    seed: int = 42,
) -> tuple[Path, Path]:
    """Create an anonymized blind-review pack and a separate unblinding key."""
    review_dir = benchmark_dir / "blind_review"
    review_dir.mkdir(parents=True, exist_ok=True)

    rec_by_key = {(r.scenario_id, r.case_id): r for r in records}
    review_scenarios: list[dict[str, Any]] = []
    blind_key: dict[str, dict[str, dict[str, str | None]]] = {}
    forbidden_terms: set[str] = set()

    for scenario in scenarios:
        eligible: list[tuple[str, BenchmarkOperationalRecord]] = []
        for case in scenario.cases:
            rec = rec_by_key.get((scenario.scenario_id, case.case_id))
            if rec is None:
                continue
            forbidden_terms.update(
                val for val in (rec.provider_key, rec.provider, rec.model) if val
            )
            if rec.status == "succeeded" and rec.artifact_filename is not None:
                src_path = benchmark_dir / rec.artifact_filename
                if src_path.exists():
                    eligible.append((case.label, rec))

        rng = random.Random(f"{seed}:{scenario.scenario_id}")
        shuffled = list(eligible)
        rng.shuffle(shuffled)

        options_payload: list[dict[str, str]] = []
        scenario_key: dict[str, dict[str, str | None]] = {}
        scen_dir = review_dir / scenario.scenario_id
        scen_dir.mkdir(parents=True, exist_ok=True)

        for idx, (label, rec) in enumerate(shuffled):
            option_label = f"option_{chr(ord('A') + idx)}"
            assert rec.artifact_filename is not None
            src_path = benchmark_dir / rec.artifact_filename
            dest_name = f"{option_label}{src_path.suffix}"
            shutil.copy2(src_path, scen_dir / dest_name)
            options_payload.append(
                {
                    "option_label": option_label,
                    "artifact_filename": f"{scenario.scenario_id}/{dest_name}",
                    "stage": scenario.stage,
                }
            )
            scenario_key[option_label] = {
                "case_id": rec.case_id,
                "label": label,
                "provider_key": rec.provider_key,
                "provider": rec.provider,
                "model": rec.model,
                "revision": rec.revision,
            }

        review_scenarios.append(
            {
                "scenario_id": scenario.scenario_id,
                "title": scenario.title,
                "stage": scenario.stage,
                "options": options_payload,
            }
        )
        blind_key[scenario.scenario_id] = scenario_key

    review_pack_path = review_dir / "review_pack.json"
    blind_key_path = benchmark_dir / "blind_key.json"
    _atomic_write_json(
        review_pack_path,
        {"schema_version": "1.0.0", "scenarios": review_scenarios},
    )
    _atomic_write_json(
        blind_key_path,
        {"schema_version": "1.0.0", "seed": seed, "mapping": blind_key},
    )
    verify_blind_anonymization(review_pack_path, sorted(forbidden_terms))
    return review_pack_path, blind_key_path
