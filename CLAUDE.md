# CLAUDE.md - Technical Implementation Guide

## Project Overview

This is a benchmarking framework that evaluates LLMs on generating correct Weaviate v4 Python client code. It tests zero-shot and few-shot code generation, executes the code in Docker containers against a real Weaviate Cloud cluster, and tracks results over time.

## Build & Run

```bash
uv sync && source .venv/bin/activate    # install deps
cd docker && ./build_image.sh && cd ..  # build sandbox image
python check_weaviate_vibes.py          # quick run via script
weaviate-vibe-eval run --help           # CLI usage
```

## Key Architecture Decisions

### Code Execution Sandbox
Generated code runs in Docker containers (`weaviate-vibe-benchmark:latest`) with `--network=bridge` for API access. The Dockerfile uses Python 3.10-slim with a non-root `benchmark` user. Code is written to a temp dir and volume-mounted at `/code`.

### Model Abstraction
All LLM providers implement `BaseModel.generate(prompt, temperature, max_tokens) -> str`. The `ModelNames` enum stores `(model_id, provider)` tuples. Factory function `create_model()` in `models/__init__.py` dispatches by provider.

API calls use `_retry_with_backoff()` (3 retries, exponential backoff) to handle transient failures.

### Task System
Tasks are dataclasses registered with `TaskRegistry`. Each task has:
- `id`, `description`, `prompt` - the core definition
- `examples: Dict[TaskVariant, str]` - variant-specific in-context examples
- `canonical_implementation` - reference code for the LLM judge
- `preparatory_steps` - functions to run before the task (e.g., dataset preloading)

Variants are expanded from base task names: `"connect"` -> `["zero_shot_connect", "simple_example_connect"]`.

### Results — Local Storage

Every benchmark run saves two files to `output_dir/` (default `results/`):

**JSON** (`benchmark_results_YYYYMMDD_HHMMSS.json`):
```json
{
  "metadata": {
    "run_id": "20260320_143022_a1b2c3",
    "timestamp": "2026-03-20T14:30:22.123456",
    "git_commit": "f925823",
    "models": ["claude-sonnet-4-6", "gpt-5-2025-08-07"],
    "tasks": ["zero_shot_connect", "simple_example_connect", ...],
    "repetitions": 3,
    "use_judge": false
  },
  "results": {
    "anthropic/claude-sonnet-4-6": {
      "zero_shot_connect": {
        "success": true,
        "timestamp": "2026-03-20T14:30:25.000000",
        "duration": 4.03,
        "prompt": "...",
        "generated_text": "...",
        "stdout": "...",
        "stderr": "...",
        "exit_code": 0,
        "repetition": 1,
        "code_comparison": {           // only when use_judge=True
          "similarity_score": 4,
          "key_differences": ["..."],
          "differences_summary": "..."
        }
      }
    }
  }
}
```

When `repetitions > 1`, each task result is aggregated:
```json
{
  "repetitions": 3,
  "pass_count": 2,
  "pass_rate": 0.67,
  "avg_duration": 3.85,
  "median_duration": 3.90,
  "min_duration": 3.50,
  "max_duration": 4.15,
  "success": true,
  "all_passed": false,
  "individual_results": [ /* array of per-repetition results */ ],
  "avg_similarity_score": 4.0,  // only when use_judge=True
  // last run's details kept for the markdown report:
  "timestamp": "...", "prompt": "...", "generated_text": "...",
  "stdout": "...", "stderr": "...", "exit_code": 0
}
```

**Markdown** (`benchmark_results_YYYYMMDD_HHMMSS.md`):
- Header with run ID, git commit, timestamp, repetition count
- Summary table: model | passed | total | pass rate | avg duration
- Detailed sections per model per task: status, pass rate (when reps > 1), generated code, judge comparison, stdout/stderr

### Results — Remote Weaviate Storage

Enabled with `--store-in-weaviate` (CLI) or `store_in_weaviate=True` (Python). Connects to a remote Weaviate Cloud cluster using `WCD_RESULTS_URL`/`WCD_RESULTS_KEY` env vars (falls back to `WCD_TEST_*`).

**Collection**: `BenchmarkRun` — auto-created on first store. One object per model + task + repetition with these properties:

| Property | Type | Description |
|----------|------|-------------|
| `run_id` | TEXT | Unique run identifier (`YYYYMMDD_HHMMSS_<uuid6>`) |
| `timestamp` | TEXT | ISO timestamp of this individual result |
| `git_commit` | TEXT | Short git commit hash at time of run |
| `model_id` | TEXT | Full model ID (e.g. `anthropic/claude-sonnet-4-6`) |
| `task_id` | TEXT | Full task variant ID (e.g. `zero_shot_connect`) |
| `variant` | TEXT | Variant prefix (e.g. `zero_shot`, `simple_example`) |
| `provider` | TEXT | Provider name (e.g. `anthropic`, `openai`) |
| `success` | BOOL | Whether the code executed with exit code 0 |
| `duration` | NUMBER | Execution duration in seconds |
| `exit_code` | INT | Process exit code |
| `repetition` | INT | Repetition number (1-indexed) |
| `similarity_score` | INT | Judge similarity score (0 if judge disabled) |
| `generated_code` | TEXT | Extracted Python code (truncated to 10k chars) |
| `stdout` | TEXT | Execution stdout (truncated to 5k chars) |
| `stderr` | TEXT | Execution stderr (truncated to 5k chars) |
| `error` | TEXT | Error message if execution failed |
| `run_config` | TEXT | JSON-serialized run configuration |

### Results — Comparison and Leaderboard

All comparison/leaderboard features query the remote Weaviate `BenchmarkRun` collection.

**Leaderboard** (`results_store.generate_leaderboard(run_id=None)`):
- If `run_id` is None, fetches the latest run automatically via `fetch_latest_run_ids(1)`
- Aggregates by model: pass count, total, pass rate, avg duration
- Sorts by pass rate descending (ties broken by lower total duration)
- Returns a markdown table: Rank | Model | Pass Rate | Passed | Total | Avg Duration
- CLI: `weaviate-vibe-eval leaderboard [--run-id <id>]`

**Run comparison** (`results_store.compare_runs(run_id_a, run_id_b)`):
- Fetches all results for both runs
- Keys each result by `(model_id, task_id)` tuple
- Produces a markdown diff table showing per-model per-task: Run A status | Run B status | Change
- Change column values: `-` (same), `IMPROVED` (fail→pass), `REGRESSED` (pass→fail), `CHANGED` (other)
- CLI: `weaviate-vibe-eval compare <run_a> <run_b>`

**Querying stored results** (`results_store.fetch_results(run_id=None, model_id=None, limit=1000)`):
- Filters by `run_id` and/or `model_id` using Weaviate `Filter.by_property().equal()`
- Returns list of property dicts from matching objects
- CLI: `weaviate-vibe-eval runs` lists the 20 most recent run IDs (sorted by timestamp)

### Statistical Rigor
The `repetitions` parameter runs each model+task combination N times. Results are aggregated with pass rate, mean/median/min/max duration. Individual results are preserved in `individual_results`.

### CLI
Entry point: `weaviate_vibe_eval/cli.py`, registered as `weaviate-vibe-eval` console script. Subcommands: `run`, `list`, `leaderboard`, `compare`, `runs`.

## File Map

| File | Purpose |
|------|---------|
| `check_weaviate_vibes.py` | Quick-start script with hardcoded model/task selection |
| `weaviate_vibe_eval/cli.py` | CLI entry point with argparse |
| `weaviate_vibe_eval/models/model.py` | `ModelNames` enum, `BaseModel` ABC, provider implementations |
| `weaviate_vibe_eval/models/__init__.py` | `create_model()` factory |
| `weaviate_vibe_eval/models/judge_model.py` | LLM-based code comparison judge |
| `weaviate_vibe_eval/benchmarks/tasks.py` | Task definitions, `TaskRegistry`, preparatory step functions |
| `weaviate_vibe_eval/benchmarks/benchmark_runner.py` | `BenchmarkRunner` orchestrator |
| `weaviate_vibe_eval/utils/docker_executor.py` | Docker container execution |
| `weaviate_vibe_eval/utils/code_execution.py` | Code extraction and generate-execute pipeline |
| `weaviate_vibe_eval/utils/results_store.py` | Weaviate-based results storage, leaderboard, comparison |
| `.github/workflows/monthly-benchmark.yml` | Monthly CI benchmark run |

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `ANTHROPIC_API_KEY` | For Anthropic models | Claude API key |
| `OPENAI_API_KEY` | For OpenAI models + WineReview vectorizer | OpenAI API key |
| `COHERE_API_KEY` | For Cohere models | Cohere API key |
| `GEMINI_API_KEY` | For Gemini models | Google AI API key |
| `WCD_TEST_URL` | Yes | Weaviate Cloud cluster URL for benchmarks |
| `WCD_TEST_KEY` | Yes | Weaviate Cloud API key for benchmarks |
| `WCD_RESULTS_URL` | For remote storage | Weaviate cluster URL for results (falls back to `WCD_TEST_URL`) |
| `WCD_RESULTS_KEY` | For remote storage | Weaviate cluster key for results (falls back to `WCD_TEST_KEY`) |

## Adding a New Model

1. Add an entry to `ModelNames` enum in `models/model.py` with `(model_id, provider)`
2. If it's a new provider, create a new `BaseModel` subclass and add a case in `create_model()`
3. Add the model to `check_weaviate_vibes.py` and/or the CI workflow

## Adding a New Task

1. Create a `Task()` in `benchmarks/tasks.py` with prompt, examples, and canonical implementation
2. Register it: `task_registry.register_task(my_task)`
3. If it needs setup (e.g., dataset loading), add a preparatory function and reference it in `preparatory_steps`

## Docs Dashboard (docs.weaviate.io)

Results are visualized on the Weaviate docs site at `/weaviate/benchmarks/vibe-coding-evaluation`. The integration lives in the separate `/dev/docs` repo and works via a static JSON approach:

### How it works

1. **Build script** (`docs/tools/fetch-vibe-eval-results.js`): Runs at docs build time (`npm run build`). Queries the Weaviate results cluster via REST API (`GET /v1/objects?class=BenchmarkRun`) and writes `src/components/VibeEvalDashboard/data.json` with aggregated leaderboard, task breakdown, and run history.
2. **React component** (`docs/src/components/VibeEvalDashboard/index.jsx`): Imports the static JSON and renders three tabs — Leaderboard, Task Breakdown (with expandable failure analysis), and Run History. Uses sortable tables with SCSS modules.
3. **Docs page** (`docs/docs/weaviate/benchmarks/vibe-coding-evaluation.mdx`): MDX page that imports and renders `<VibeEvalDashboard />` with explanatory content about methodology and interpretation.

### Env vars (set in Netlify dashboard for docs site)

| Variable | Description |
|----------|-------------|
| `WEAVIATE_VIBE_EVAL_URL` | Weaviate cluster URL storing benchmark results |
| `WEAVIATE_VIBE_EVAL_KEY` | API key for that cluster |

When env vars aren't set (local dev), the script writes an empty data file and the component shows a placeholder message. The `data.json` file is in `.gitignore` since it's generated at build time.

### Testing locally

```bash
cd /dev/docs
WEAVIATE_VIBE_EVAL_URL=https://your-cluster.weaviate.cloud \
WEAVIATE_VIBE_EVAL_KEY=your_key \
node tools/fetch-vibe-eval-results.js
npm run start
# Navigate to /weaviate/benchmarks/vibe-coding-evaluation
```

## OpenAI Model Compatibility

OpenAI reasoning models (o3, o4-mini, GPT-5) use `max_completion_tokens` instead of `max_tokens` and don't support the `temperature` parameter. The `OpenAIModel._is_legacy_model()` method handles this distinction.

## Tests

```bash
pytest tests/                    # all tests
pytest tests/test_openai_model.py  # single provider
```

Tests use mocks for API calls. Integration tests (marked with real API calls or Docker) are skipped when credentials/Docker aren't available.
