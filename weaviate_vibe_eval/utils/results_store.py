"""
Stores and retrieves benchmark results from a remote Weaviate cluster.
Results are stored in a 'BenchmarkRun' collection for historical comparison and leaderboard generation.
"""

import os
import json
import logging
import datetime
import subprocess
from typing import Dict, Any, List, Optional

import weaviate
from weaviate.classes.init import Auth
from weaviate.classes.config import Property, DataType, Configure
from weaviate.classes.query import Filter

logger = logging.getLogger(__name__)

COLLECTION_NAME = "BenchmarkRun"


def _get_git_commit() -> str:
    """Get the short git commit hash, or 'unknown' if not in a git repo."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, check=True
        )
        return result.stdout.strip()
    except Exception:
        return "unknown"


def _get_client() -> weaviate.WeaviateClient:
    """Create a Weaviate client for the results cluster.

    Uses WCD_RESULTS_URL/WCD_RESULTS_KEY env vars, falling back to
    WCD_TEST_URL/WCD_TEST_KEY.

    Returns:
        Connected WeaviateClient instance.

    Raises:
        ValueError: If neither set of env vars is configured.
    """
    url = os.environ.get("WCD_RESULTS_URL") or os.environ.get("WCD_TEST_URL")
    key = os.environ.get("WCD_RESULTS_KEY") or os.environ.get("WCD_TEST_KEY")
    if not url or not key:
        raise ValueError(
            "Set WCD_RESULTS_URL/WCD_RESULTS_KEY (or WCD_TEST_URL/WCD_TEST_KEY) "
            "to store results in a remote Weaviate cluster."
        )
    client = weaviate.connect_to_weaviate_cloud(
        cluster_url=url,
        auth_credentials=Auth.api_key(key),
    )
    return client


def ensure_collection(client: weaviate.WeaviateClient) -> None:
    """Create the BenchmarkRun collection if it doesn't exist."""
    if client.collections.exists(COLLECTION_NAME):
        return

    client.collections.create(
        COLLECTION_NAME,
        properties=[
            Property(name="run_id", data_type=DataType.TEXT),
            Property(name="timestamp", data_type=DataType.TEXT),
            Property(name="git_commit", data_type=DataType.TEXT),
            Property(name="model_id", data_type=DataType.TEXT),
            Property(name="task_id", data_type=DataType.TEXT),
            Property(name="variant", data_type=DataType.TEXT),
            Property(name="provider", data_type=DataType.TEXT),
            Property(name="success", data_type=DataType.BOOL),
            Property(name="duration", data_type=DataType.NUMBER),
            Property(name="exit_code", data_type=DataType.INT),
            Property(name="repetition", data_type=DataType.INT),
            Property(name="similarity_score", data_type=DataType.INT),
            Property(name="generated_code", data_type=DataType.TEXT),
            Property(name="stdout", data_type=DataType.TEXT),
            Property(name="stderr", data_type=DataType.TEXT),
            Property(name="error", data_type=DataType.TEXT),
            Property(name="failure_analysis", data_type=DataType.TEXT),
            Property(name="root_cause", data_type=DataType.TEXT),
            Property(name="suggested_fix", data_type=DataType.TEXT),
            Property(name="run_config", data_type=DataType.TEXT),
        ],
    )
    logger.info(f"Created collection '{COLLECTION_NAME}'")


def store_results(
    results: Dict[str, Any],
    run_id: str,
    run_config: Optional[Dict[str, Any]] = None,
) -> int:
    """Store benchmark results in the remote Weaviate cluster.

    Creates one BenchmarkRun object per model+task+repetition combination.
    Generated code is truncated to 10k chars, stdout/stderr to 5k chars.

    Args:
        results: Nested dict of model_id -> task_id -> result dict,
            as produced by BenchmarkRunner.run_benchmarks().
        run_id: Unique identifier for this benchmark run.
        run_config: Optional metadata dict (models, tasks, repetitions)
            stored as JSON in each object.

    Returns:
        Number of objects successfully stored.
    """
    client = _get_client()
    try:
        ensure_collection(client)
        collection = client.collections.get(COLLECTION_NAME)

        git_commit = _get_git_commit()
        timestamp = datetime.datetime.now().isoformat()
        config_json = json.dumps(run_config or {})
        count = 0

        with collection.batch.dynamic() as batch:
            for model_id, model_results in results.items():
                provider = model_id.split("/")[0] if "/" in model_id else "unknown"
                for task_id, task_result in model_results.items():
                    parts = task_id.rsplit("_", 1)
                    variant = parts[0] if len(parts) > 1 else "unknown"

                    generated_code = ""
                    if "generated_text" in task_result:
                        from weaviate_vibe_eval.utils.code_execution import extract_python_code
                        generated_code = extract_python_code(task_result["generated_text"])

                    obj = {
                        "run_id": run_id,
                        "timestamp": task_result.get("timestamp", timestamp),
                        "git_commit": git_commit,
                        "model_id": model_id,
                        "task_id": task_id,
                        "variant": variant,
                        "provider": provider,
                        "success": task_result.get("success", False),
                        "duration": task_result.get("duration", 0.0),
                        "exit_code": task_result.get("exit_code", -1),
                        "repetition": task_result.get("repetition", 1),
                        "similarity_score": task_result.get("code_comparison", {}).get("similarity_score", 0),
                        "generated_code": generated_code[:10000],
                        "stdout": (task_result.get("stdout", "") or "")[:5000],
                        "stderr": (task_result.get("stderr", "") or "")[:5000],
                        "error": task_result.get("error", ""),
                        "failure_analysis": task_result.get("code_comparison", {}).get("failure_analysis", ""),
                        "root_cause": task_result.get("code_comparison", {}).get("root_cause", ""),
                        "suggested_fix": task_result.get("code_comparison", {}).get("suggested_fix", ""),
                        "run_config": config_json,
                    }
                    batch.add_object(properties=obj)
                    count += 1

        failed = collection.batch.failed_objects
        if failed:
            logger.warning(f"{len(failed)} objects failed to import. First: {failed[0]}")

        logger.info(f"Stored {count} results in Weaviate (run_id={run_id})")
        return count
    finally:
        client.close()


def fetch_results(
    run_id: Optional[str] = None,
    model_id: Optional[str] = None,
    limit: int = 1000,
) -> List[Dict[str, Any]]:
    """Fetch results from the remote Weaviate cluster.

    Args:
        run_id: Filter by specific run ID. None for all runs.
        model_id: Filter by model ID (e.g. 'anthropic/claude-sonnet-4-6').
            None for all models.
        limit: Maximum number of objects to return.

    Returns:
        List of property dicts from matching BenchmarkRun objects.
    """
    client = _get_client()
    try:
        if not client.collections.exists(COLLECTION_NAME):
            return []

        collection = client.collections.get(COLLECTION_NAME)

        filters = []
        if run_id:
            filters.append(Filter.by_property("run_id").equal(run_id))
        if model_id:
            filters.append(Filter.by_property("model_id").equal(model_id))

        combined_filter = None
        if filters:
            combined_filter = filters[0]
            for f in filters[1:]:
                combined_filter = combined_filter & f

        response = collection.query.fetch_objects(
            filters=combined_filter,
            limit=limit,
        )

        return [obj.properties for obj in response.objects]
    finally:
        client.close()


def fetch_latest_run_ids(count: int = 10) -> List[str]:
    """Fetch the most recent distinct run IDs, sorted by timestamp descending.

    Args:
        count: Maximum number of run IDs to return.

    Returns:
        List of run ID strings, most recent first.
    """
    client = _get_client()
    try:
        if not client.collections.exists(COLLECTION_NAME):
            return []

        collection = client.collections.get(COLLECTION_NAME)
        response = collection.query.fetch_objects(limit=500)

        run_ids_with_ts = {}
        for obj in response.objects:
            rid = obj.properties.get("run_id", "")
            ts = obj.properties.get("timestamp", "")
            if rid and (rid not in run_ids_with_ts or ts > run_ids_with_ts[rid]):
                run_ids_with_ts[rid] = ts

        sorted_ids = sorted(run_ids_with_ts.keys(), key=lambda x: run_ids_with_ts[x], reverse=True)
        return sorted_ids[:count]
    finally:
        client.close()


def generate_leaderboard(run_id: Optional[str] = None) -> str:
    """
    Generate a markdown leaderboard table from stored results.
    If run_id is None, uses the latest run.
    """
    if run_id is None:
        latest = fetch_latest_run_ids(1)
        if not latest:
            return "No benchmark results found."
        run_id = latest[0]

    results = fetch_results(run_id=run_id)
    if not results:
        return f"No results found for run_id={run_id}"

    # Aggregate by model
    model_stats: Dict[str, Dict[str, Any]] = {}
    for r in results:
        mid = r.get("model_id", "unknown")
        if mid not in model_stats:
            model_stats[mid] = {"passed": 0, "total": 0, "total_duration": 0.0, "durations": []}
        model_stats[mid]["total"] += 1
        if r.get("success"):
            model_stats[mid]["passed"] += 1
        dur = r.get("duration", 0.0) or 0.0
        model_stats[mid]["total_duration"] += dur
        model_stats[mid]["durations"].append(dur)

    # Sort by pass rate descending
    sorted_models = sorted(
        model_stats.items(),
        key=lambda x: (x[1]["passed"] / max(x[1]["total"], 1), -x[1]["total_duration"]),
        reverse=True,
    )

    lines = [
        f"# Leaderboard (run: {run_id})\n",
        "| Rank | Model | Pass Rate | Passed | Total | Avg Duration |",
        "|------|-------|-----------|--------|-------|-------------|",
    ]

    for i, (mid, stats) in enumerate(sorted_models, 1):
        rate = stats["passed"] / max(stats["total"], 1) * 100
        avg_dur = stats["total_duration"] / max(stats["total"], 1)
        lines.append(
            f"| {i} | {mid} | {rate:.0f}% | {stats['passed']} | {stats['total']} | {avg_dur:.1f}s |"
        )

    return "\n".join(lines)


def compare_runs(run_id_a: str, run_id_b: str) -> str:
    """Compare two benchmark runs and produce a markdown diff table.

    For each (model_id, task_id) pair present in either run, shows the
    pass/fail status in both runs and whether it IMPROVED, REGRESSED,
    or stayed the same.

    Args:
        run_id_a: The first (typically older) run ID.
        run_id_b: The second (typically newer) run ID.

    Returns:
        Markdown-formatted comparison table as a string.
    """
    results_a = fetch_results(run_id=run_id_a)
    results_b = fetch_results(run_id=run_id_b)

    def _key(r):
        return (r.get("model_id", ""), r.get("task_id", ""))

    map_a = {_key(r): r for r in results_a}
    map_b = {_key(r): r for r in results_b}

    all_keys = sorted(set(map_a.keys()) | set(map_b.keys()))

    lines = [
        f"# Run Comparison: {run_id_a} vs {run_id_b}\n",
        "| Model | Task | Run A | Run B | Change |",
        "|-------|------|-------|-------|--------|",
    ]

    for key in all_keys:
        model_id, task_id = key
        a = map_a.get(key)
        b = map_b.get(key)

        a_status = "PASS" if a and a.get("success") else "FAIL" if a else "N/A"
        b_status = "PASS" if b and b.get("success") else "FAIL" if b else "N/A"

        if a_status == b_status:
            change = "-"
        elif b_status == "PASS" and a_status != "PASS":
            change = "IMPROVED"
        elif a_status == "PASS" and b_status != "PASS":
            change = "REGRESSED"
        else:
            change = "CHANGED"

        lines.append(f"| {model_id} | {task_id} | {a_status} | {b_status} | {change} |")

    return "\n".join(lines)


def fetch_model_trends(model_id: Optional[str] = None) -> str:
    """Show pass rate trends over time, per model per run.

    Groups results by (model_id, run_id), computes pass rate and average
    duration per group, and displays a fixed-width table with a UP/DOWN/=
    trend indicator comparing each run to its predecessor.

    Args:
        model_id: Filter to a specific model ID (e.g. 'anthropic/claude-sonnet-4-6').
            None shows all models.

    Returns:
        Formatted text table as a string.
    """
    client = _get_client()
    try:
        if not client.collections.exists(COLLECTION_NAME):
            return "No benchmark results found."

        collection = client.collections.get(COLLECTION_NAME)

        filters = None
        if model_id:
            filters = Filter.by_property("model_id").equal(model_id)

        response = collection.query.fetch_objects(filters=filters, limit=2000)

        if not response.objects:
            msg = f"No results found for model '{model_id}'." if model_id else "No results found."
            return msg

        # Group by (model_id, run_id)
        runs: Dict[str, Dict[str, Any]] = {}
        for obj in response.objects:
            mid = obj.properties.get("model_id", "unknown")
            rid = obj.properties.get("run_id", "unknown")
            key = f"{mid}||{rid}"
            if key not in runs:
                runs[key] = {
                    "model_id": mid,
                    "run_id": rid,
                    "timestamp": "",
                    "passed": 0,
                    "total": 0,
                    "total_duration": 0.0,
                }
            runs[key]["total"] += 1
            if obj.properties.get("success"):
                runs[key]["passed"] += 1
            runs[key]["total_duration"] += obj.properties.get("duration", 0.0) or 0.0
            ts = obj.properties.get("timestamp", "")
            if ts > runs[key]["timestamp"]:
                runs[key]["timestamp"] = ts

        # Sort by model, then by timestamp
        sorted_runs = sorted(runs.values(), key=lambda x: (x["model_id"], x["timestamp"]))

        # Group by model for output
        models: Dict[str, List] = {}
        for r in sorted_runs:
            models.setdefault(r["model_id"], []).append(r)

        lines = ["Pass Rate Trends", ""]

        # Find max run_id length for column sizing
        all_run_ids = [r["run_id"] for rs in models.values() for r in rs]
        rid_width = max((len(rid) for rid in all_run_ids), default=20)

        header = (
            f"  {'Date':<12}"
            f"{'Run ID':<{rid_width + 2}}"
            f"{'Pass Rate':>10}"
            f"{'Passed':>8}"
            f"{'Total':>7}"
            f"{'Avg Dur':>10}"
            f"{'Trend':>7}"
        )
        separator = "  " + "-" * (len(header) - 2)

        for mid, model_runs in sorted(models.items()):
            lines.append(mid)
            lines.append(header)
            lines.append(separator)

            prev_rate = None
            for r in model_runs:
                rate = r["passed"] / max(r["total"], 1)
                avg_dur = r["total_duration"] / max(r["total"], 1)
                date = r["timestamp"][:10] if r["timestamp"] else "-"

                if prev_rate is None:
                    trend = "-"
                elif rate > prev_rate:
                    trend = "UP"
                elif rate < prev_rate:
                    trend = "DOWN"
                else:
                    trend = "="

                lines.append(
                    f"  {date:<12}"
                    f"{r['run_id']:<{rid_width + 2}}"
                    f"{rate * 100:>9.0f}%"
                    f"{r['passed']:>8}"
                    f"{r['total']:>7}"
                    f"{avg_dur:>9.1f}s"
                    f"{trend:>7}"
                )
                prev_rate = rate

            lines.append("")

        return "\n".join(lines)
    finally:
        client.close()
