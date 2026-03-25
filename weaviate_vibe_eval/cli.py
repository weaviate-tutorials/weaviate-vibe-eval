"""CLI entry point for running Weaviate vibe eval benchmarks."""

import argparse
import logging
import sys

from weaviate_vibe_eval.models.model import ModelNames
from weaviate_vibe_eval.benchmarks.benchmark_runner import BenchmarkRunner


def get_models_by_provider(provider: str):
    """Get all model enums for a given provider."""
    return [m for m in ModelNames if m.provider == provider]


def list_models():
    """Print all available models grouped by provider."""
    providers = {}
    for m in ModelNames:
        providers.setdefault(m.provider, []).append(m)

    for provider, models in sorted(providers.items()):
        print(f"\n{provider}:")
        for m in models:
            print(f"  {m.name} -> {m.model_name}")


def list_tasks():
    """Print all available tasks."""
    from weaviate_vibe_eval.benchmarks.tasks import task_registry
    for task_id, task in task_registry.get_all_tasks().items():
        print(f"  {task_id}: {task.description}")


def main():
    parser = argparse.ArgumentParser(
        description="Weaviate Vibe Eval - Benchmark LLMs on Weaviate code generation"
    )
    subparsers = parser.add_subparsers(dest="command", help="Command to run")

    # --- run command ---
    run_parser = subparsers.add_parser("run", help="Run benchmarks")
    run_parser.add_argument(
        "--models", nargs="+", help="Model enum names (e.g. CLAUDE_SONNET_4_6 OPENAI_GPT5_20250807)"
    )
    run_parser.add_argument(
        "--providers", nargs="+", help="Run all models from these providers (anthropic, openai, gemini, cohere)"
    )
    run_parser.add_argument(
        "--tasks", nargs="+", help="Task names to run (e.g. connect create_collection)"
    )
    run_parser.add_argument("--output-dir", default="results", help="Output directory")
    run_parser.add_argument("--repetitions", type=int, default=1, help="Number of repetitions per task")
    run_parser.add_argument("--use-judge", action="store_true", help="Enable LLM judge for code comparison")
    run_parser.add_argument("--verbose", action="store_true", help="Verbose output")
    run_parser.add_argument("--store-in-weaviate", action="store_true", help="Store results in remote Weaviate cluster")

    # --- list command ---
    list_parser = subparsers.add_parser("list", help="List available models and tasks")
    list_parser.add_argument("what", choices=["models", "tasks"], help="What to list")

    # --- leaderboard command ---
    lb_parser = subparsers.add_parser("leaderboard", help="Generate leaderboard from stored results")
    lb_parser.add_argument("--run-id", help="Specific run ID (default: latest)")

    # --- compare command ---
    cmp_parser = subparsers.add_parser("compare", help="Compare two benchmark runs")
    cmp_parser.add_argument("run_a", help="First run ID")
    cmp_parser.add_argument("run_b", help="Second run ID")

    # --- trends command ---
    trends_parser = subparsers.add_parser("trends", help="Show pass rate trends over time per model")
    trends_parser.add_argument("--model", help="Filter by model ID (e.g. anthropic/claude-sonnet-4-6)")

    # --- runs command ---
    subparsers.add_parser("runs", help="List recent run IDs")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    verbose = getattr(args, "verbose", False)
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # Suppress weaviate-client deprecation warnings
    import warnings
    warnings.filterwarnings("ignore", message="Dep005")

    if args.command == "list":
        if args.what == "models":
            list_models()
        else:
            list_tasks()

    elif args.command == "run":
        models = []
        if args.models:
            for name in args.models:
                try:
                    models.append(ModelNames[name])
                except KeyError:
                    print(f"Unknown model: {name}. Use 'list models' to see available models.")
                    sys.exit(1)
        if args.providers:
            for provider in args.providers:
                models.extend(get_models_by_provider(provider))

        if not models:
            print("No models specified. Use --models or --providers.")
            sys.exit(1)

        runner = BenchmarkRunner(
            output_dir=args.output_dir,
            models=models,
            tasks=args.tasks,
            verbose=args.verbose,
            use_judge=args.use_judge,
            repetitions=args.repetitions,
            store_in_weaviate=args.store_in_weaviate,
        )
        runner.run_benchmarks()

    elif args.command == "leaderboard":
        from weaviate_vibe_eval.utils.results_store import generate_leaderboard
        print(generate_leaderboard(args.run_id))

    elif args.command == "compare":
        from weaviate_vibe_eval.utils.results_store import compare_runs
        print(compare_runs(args.run_a, args.run_b))

    elif args.command == "trends":
        from weaviate_vibe_eval.utils.results_store import fetch_model_trends
        print(fetch_model_trends(args.model))

    elif args.command == "runs":
        from weaviate_vibe_eval.utils.results_store import fetch_latest_run_ids
        run_ids = fetch_latest_run_ids(20)
        if run_ids:
            print("Recent runs:")
            for rid in run_ids:
                print(f"  {rid}")
        else:
            print("No runs found.")


if __name__ == "__main__":
    main()
