from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from heritage_short.benchmark.models import HumanReviewEntry


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp")
    tmp_path.write_text(text, encoding="utf-8")
    tmp_path.replace(path)


def record_human_review(
    benchmark_dir: Path,
    *,
    reviewer_id: str,
    scenario_id: str,
    preferred_option: str,
    comment: str,
) -> HumanReviewEntry:
    """Validate and append a blinded human reviewer preference + comment."""
    review_pack_path = benchmark_dir / "blind_review" / "review_pack.json"
    if not review_pack_path.exists():
        raise FileNotFoundError(f"Blind review pack not found: {review_pack_path}")

    pack = json.loads(review_pack_path.read_text(encoding="utf-8"))
    scenario = next(
        (s for s in pack.get("scenarios", []) if s.get("scenario_id") == scenario_id),
        None,
    )
    if scenario is None:
        raise ValueError(f"Unknown scenario_id '{scenario_id}' in review pack.")

    valid_options = {opt["option_label"] for opt in scenario.get("options", [])}
    valid_options.add("tie")
    if preferred_option not in valid_options:
        raise ValueError(
            f"Invalid preferred_option '{preferred_option}'; "
            f"expected one of {sorted(valid_options)}."
        )
    if not reviewer_id.strip():
        raise ValueError("reviewer_id must not be empty.")
    if not comment.strip():
        raise ValueError("comment must not be empty.")

    entry = HumanReviewEntry(
        reviewer_id=reviewer_id.strip(),
        scenario_id=scenario_id,
        preferred_option=preferred_option,
        comment=comment.strip(),
        recorded_at=datetime.now(UTC).isoformat(),
    )
    reviews_path = benchmark_dir / "reviews.jsonl"
    existing = reviews_path.read_text(encoding="utf-8") if reviews_path.exists() else ""
    _atomic_write_text(reviews_path, existing + json.dumps(entry.to_dict()) + "\n")
    return entry


def generate_benchmark_report(
    benchmark_dir: Path,
    *,
    min_reviewers: int = 5,
) -> tuple[Path, Path, dict[str, Any]]:
    """Unblind human preferences and report operational metrics separately (ADR-010)."""
    metrics_path = benchmark_dir / "operational_metrics.json"
    blind_key_path = benchmark_dir / "blind_key.json"
    reviews_path = benchmark_dir / "reviews.jsonl"
    if not metrics_path.exists() or not blind_key_path.exists():
        raise FileNotFoundError(
            f"Benchmark directory '{benchmark_dir}' is missing "
            "operational_metrics.json or blind_key.json."
        )

    metrics_data = json.loads(metrics_path.read_text(encoding="utf-8"))
    blind_key = json.loads(blind_key_path.read_text(encoding="utf-8")).get("mapping", {})
    reviews: list[dict[str, str]] = []
    if reviews_path.exists():
        for line in reviews_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                reviews.append(json.loads(line))

    unique_reviewers = sorted({r["reviewer_id"] for r in reviews})
    meets_reviewer_gate = len(unique_reviewers) >= min_reviewers

    scenario_preferences: dict[str, dict[str, Any]] = {}
    for scenario_id, option_map in blind_key.items():
        counts: dict[str, int] = {"tie": 0}
        for _opt_label, info in option_map.items():
            counts[str(info["case_id"])] = 0
        comments: list[dict[str, str]] = []
        for rev in reviews:
            if rev["scenario_id"] != scenario_id:
                continue
            pref = rev["preferred_option"]
            if pref == "tie":
                counts["tie"] += 1
                resolved_target = "tie"
            else:
                target_info = option_map.get(pref, {})
                resolved_target = str(target_info.get("case_id", pref))
                counts[resolved_target] = counts.get(resolved_target, 0) + 1
            comments.append(
                {
                    "reviewer_id": rev["reviewer_id"],
                    "preferred_case": resolved_target,
                    "comment": rev["comment"],
                }
            )
        scenario_preferences[scenario_id] = {
            "preference_counts": counts,
            "reviewer_comments": comments,
        }

    records = list(metrics_data.get("records", []))
    total_cases = len(records)
    failed_cases = sum(1 for r in records if r.get("status") == "failed")
    cache_hits = sum(1 for r in records if r.get("cache_status") == "hit")

    report_payload: dict[str, Any] = {
        "schema_version": "1.0.0",
        "benchmark_id": metrics_data.get("benchmark_id"),
        "project_id": metrics_data.get("project_id"),
        "generated_at": datetime.now(UTC).isoformat(),
        "scoring_policy": "human_only_blinded_adr010",
        "reviewer_summary": {
            "unique_reviewer_count": len(unique_reviewers),
            "min_required_reviewers": min_reviewers,
            "meets_reviewer_gate": meets_reviewer_gate,
            "total_votes": len(reviews),
        },
        "human_preferences": scenario_preferences,
        "operational_metrics": {
            "total_cases": total_cases,
            "failed_cases": failed_cases,
            "failure_rate": round(failed_cases / total_cases, 4) if total_cases else 0.0,
            "cache_hits": cache_hits,
            "records": records,
        },
        "comparability_notes": metrics_data.get("comparability_notes", []),
        "environment": metrics_data.get("environment", {}),
    }

    report_json_path = benchmark_dir / "benchmark_report.json"
    report_md_path = benchmark_dir / "benchmark_report.md"
    _atomic_write_text(
        report_json_path,
        json.dumps(report_payload, indent=2, sort_keys=True),
    )

    md_lines = [
        f"# Heritage Short Benchmark Report — `{report_payload['benchmark_id']}`",
        "",
        "- **Scoring Policy:** Human-only blinded evaluation (`ADR-010`)",
        f"- **Unique Reviewers:** {len(unique_reviewers)} / {min_reviewers} required "
        f"({'PASS' if meets_reviewer_gate else 'PENDING'})",
        f"- **Operational Summary:** {total_cases} cases, {failed_cases} failed, "
        f"{cache_hits} cache hits",
        "",
        "## Human Preference Results (Subjective Quality)",
        "",
    ]
    for scenario_id, pref_data in scenario_preferences.items():
        md_lines.append(f"### Scenario `{scenario_id}`")
        for target, count in pref_data["preference_counts"].items():
            md_lines.append(f"- `{target}`: {count} vote(s)")
        for cmt in pref_data["reviewer_comments"]:
            md_lines.append(
                f"  - **{cmt['reviewer_id']}** ({cmt['preferred_case']}): {cmt['comment']}"
            )
        md_lines.append("")

    md_lines.extend(
        [
            "## Operational Metrics (Reported Separately)",
            "",
            "| Scenario | Case | Provider | Model | Status | Cache | Latency (ms) | Cost Basis |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    for rec in records:
        md_lines.append(
            f"| `{rec['scenario_id']}` | `{rec['case_id']}` | `{rec['provider']}` | "
            f"`{rec['model']}` | `{rec['status']}` | `{rec['cache_status']}` | "
            f"{rec['latency_ms']} | `{rec['cost_basis']}` |"
        )
    _atomic_write_text(report_md_path, "\n".join(md_lines) + "\n")
    return report_json_path, report_md_path, report_payload
