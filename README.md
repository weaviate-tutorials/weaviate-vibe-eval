# Weaviate Vibe Check

Evaluate LLMs on their ability to generate correct Weaviate v4 Python client code in zero-shot and few-shot scenarios.

## How It Works

1. A benchmark task describes a Weaviate operation (connect, create collection, query, etc.)
2. An LLM generates Python code to complete the task
3. The generated code runs inside a Docker container against a real Weaviate Cloud cluster
4. Pass/fail is determined by the exit code; an optional LLM judge scores API-usage similarity
5. Results are saved locally (JSON + Markdown) and optionally to a remote Weaviate cluster for historical comparison

Each task has three variants:
- **Zero-shot** - no examples provided
- **Simple example** - one concise code example
- **Extensive examples** - full API documentation as context

## Supported Models

| Provider | Models |
|----------|--------|
| Anthropic | Claude Opus 4.6, Claude Sonnet 4.6, Claude Haiku 4.5, Claude 4 Opus, Claude 4 Sonnet, Claude 3.7 Sonnet, Claude 3.5 Sonnet, Claude 3.5 Haiku |
| OpenAI | GPT-5, GPT-5 Mini, GPT-5 Nano, o3, o4-mini, o3-mini, GPT-4o, GPT-4o Mini, GPT-4.5 Preview, GPT-4.1, GPT-4.1 Mini |
| Google | Gemini 2.5 Pro, Gemini 2.5 Flash, Gemini 2.5 Flash Lite |
| Cohere | Command A, Command R+ |

## Benchmark Tasks

| Task | Description |
|------|-------------|
| `connect` | Basic Weaviate Cloud connection |
| `create_collection` | Create a collection with typed properties |
| `batch_import` | Batch import 50 objects |
| `basic_semantic_search` | Semantic search with `near_text` |
| `complex_hybrid_query` | Hybrid search with filters and metadata |
| `made_up_syntax` | Instruction following with fake v8 API |

## Setup

```bash
git clone git@github.com:weaviate-tutorials/weaviate-vibe-eval.git
cd weaviate-vibe-eval

# Install dependencies (requires uv: https://docs.astral.sh/uv/getting-started/installation/)
uv sync
source .venv/bin/activate

# Build the Docker sandbox image
cd docker && chmod +x build_image.sh && ./build_image.sh && cd ..
```

Create a `.env` file:

```
ANTHROPIC_API_KEY=your_key
OPENAI_API_KEY=your_key
COHERE_API_KEY=your_key
GEMINI_API_KEY=your_key
WCD_TEST_URL=your_weaviate_cloud_url
WCD_TEST_KEY=your_weaviate_api_key

# Optional: separate cluster for storing results (falls back to WCD_TEST_*)
WCD_RESULTS_URL=your_results_cluster_url
WCD_RESULTS_KEY=your_results_cluster_key
```

## Usage

### Quick start (script)

Edit `check_weaviate_vibes.py` to select models/tasks, then:

```bash
python check_weaviate_vibes.py
```

### CLI

```bash
# List available models and tasks
weaviate-vibe-eval list models
weaviate-vibe-eval list tasks

# Run benchmarks
weaviate-vibe-eval run \
  --models CLAUDE_SONNET_4_6 OPENAI_GPT5_20250807 GEMINI_2_5_PRO \
  --tasks connect create_collection basic_semantic_search \
  --repetitions 3 \
  --store-in-weaviate

# Or run all models from a provider
weaviate-vibe-eval run --providers anthropic openai --tasks connect

# View leaderboard from stored results
weaviate-vibe-eval leaderboard

# Compare two runs
weaviate-vibe-eval runs                          # list recent run IDs
weaviate-vibe-eval compare <run_id_a> <run_id_b>
```

### Results storage and comparison

Results are always saved locally as JSON and Markdown in the output directory. With `--store-in-weaviate`, they are also persisted to a remote Weaviate cluster (`BenchmarkRun` collection) for:

- **Leaderboard generation** across models
- **Run-to-run comparison** showing regressions and improvements
- **Historical tracking** of model performance over time

## CI/CD

A GitHub Actions workflow (`.github/workflows/monthly-benchmark.yml`) runs the full benchmark suite on the 1st of every month. It can also be triggered manually via `workflow_dispatch`. Results are committed back to the repo and stored in Weaviate.

## Project Structure

```
weaviate_vibe_eval/
  benchmarks/          Benchmark definitions, task registry, runner
  models/              LLM provider implementations (Anthropic, OpenAI, Gemini, Cohere)
  utils/               Docker executor, code extraction, results storage
  cli.py               CLI entry point
tests/                 Test suite
docker/                Docker sandbox for safe code execution
.github/workflows/     Monthly benchmark CI
```

## Architecture

```mermaid
flowchart LR
    C[Prompt LLM to <br/>Generate Code<br/>For Each Model + Task] --> |LLM<br/>generates<br/>code|G[Get Python Code &<br/>Execute in <br/>Docker Container]
    G --> H{Successful<br/>Run?}
    H -->|Yes| I[PASS]
    H -->|No| J[FAIL]
    I --> K{More Tasks <br/>or Models?}
    J --> K
    K -->|Yes| C
    K -->|No| N[Save Results<br/>JSON + MD + Weaviate]

    style C fill:#fff,stroke:#333,stroke-width:2px,color:#8e44ad
    style G fill:#fff,stroke:#333,stroke-width:2px,color:#2980b9
    style H fill:#fff,stroke:#333,stroke-width:2px,color:#e67e22
    style I fill:#fff,stroke:#333,stroke-width:2px,color:#27ae60
    style J fill:#fff,stroke:#333,stroke-width:2px,color:#e74c3c
    style K fill:#fff,stroke:#333,stroke-width:2px,color:#34495e
    style N fill:#fff,stroke:#333,stroke-width:2px,color:#2c3e50
```

## License

MIT License
