import os
import json
import time
import uuid
import logging
import datetime
import statistics
from typing import Dict, List, Any, Optional
from weaviate_vibe_eval.models.model import ModelNames
from weaviate_vibe_eval.utils.docker_executor import DockerExecutor
from weaviate_vibe_eval.utils.code_execution import (
    generate_and_execute,
    extract_python_code,
)
from weaviate_vibe_eval.models import create_model
from weaviate_vibe_eval.benchmarks.tasks import BENCHMARK_TASKS, task_registry, TaskVariant
from weaviate_vibe_eval.models.judge_model import JudgeModel

logger = logging.getLogger(__name__)

VARIANT_PREFIXES = ["extensive_examples_", "simple_example_", "zero_shot_"]


def _split_variant_id(task_id: str):
    """Split a variant task ID into (variant_prefix, base_task_name).

    E.g. 'zero_shot_basic_semantic_search' -> ('zero_shot', 'basic_semantic_search')
    """
    for prefix in VARIANT_PREFIXES:
        if task_id.startswith(prefix):
            return prefix.rstrip("_"), task_id[len(prefix):]
    return "unknown", task_id


ENV_VAR_NAMES = {
    "openai": "OPENAI_API_KEY",
    "cohere": "COHERE_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
}


class BenchmarkRunner:
    """Orchestrates benchmark runs across models and tasks.

    Handles model selection, task expansion, Docker-based code execution,
    optional LLM judge evaluation, result aggregation, and output to
    JSON/Markdown/Weaviate.

    Args:
        output_dir: Directory for saving JSON and Markdown result files.
        models: List of ModelNames to benchmark. Defaults to all models.
        tasks: List of task names or variant IDs. Base names (e.g. 'connect')
            are expanded to all variants. Defaults to all tasks.
        verbose: If True, print generated code and execution output.
        use_judge: If True, run LLM judge to compare generated code against
            canonical implementations and diagnose failures.
        judge_model: ModelNames enum for the judge LLM. Defaults to Claude Sonnet 4.6.
        repetitions: Number of times to run each model+task combination.
            Results are aggregated with pass rate and duration statistics.
        store_in_weaviate: If True, persist results to a remote Weaviate cluster
            using WCD_RESULTS_URL/WCD_RESULTS_KEY env vars.
    """

    def __init__(
        self,
        output_dir: str = "results",
        models: Optional[List[ModelNames]] = None,
        tasks: Optional[List[str]] = None,
        verbose: bool = False,
        use_judge: bool = False,
        judge_model: Optional[ModelNames] = None,
        repetitions: int = 1,
        store_in_weaviate: bool = False,
    ):
        self.output_dir = output_dir
        self.models = models if models is not None else list(ModelNames)
        self.providers = list(set(model.provider for model in self.models))
        self.task_ids = task_registry.expand_task_names(tasks)
        self.verbose = verbose
        self.docker_executor = None
        self.env_vars = {}
        self.results = {}
        self.use_judge = use_judge
        self.judge_model = judge_model or ModelNames.CLAUDE_SONNET_4_6
        self.judge = None if not use_judge else JudgeModel(model_name=self.judge_model)
        self.repetitions = max(1, repetitions)
        self.store_in_weaviate = store_in_weaviate
        self.run_id = datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + str(uuid.uuid4())[:6]

    def run_benchmarks(self):
        """Run all benchmarks and collect results.

        Iterates over each model and task combination, executes the generated
        code in Docker, optionally runs the LLM judge, saves results to disk,
        prints a summary, and optionally stores results in Weaviate.

        Returns:
            Dict mapping model_id -> task_id -> result dict.
        """
        provider_count = len(self.providers)
        provider_str = f"{provider_count} provider{'s' if provider_count != 1 else ''}"
        logger.info(f"Running benchmarks with {len(self.models)} models from {provider_str}")
        logger.info(f"Run ID: {self.run_id} | Repetitions: {self.repetitions}")
        print(f"Running benchmarks with {len(self.models)} models from {provider_str}...")
        print(f"Run ID: {self.run_id} | Repetitions: {self.repetitions}")

        tasks_to_run = self.task_ids or list(BENCHMARK_TASKS.keys())

        # Group tasks for reporting
        task_groups = {}
        for task_id in tasks_to_run:
            variant_prefix, base_name = _split_variant_id(task_id)
            if base_name not in task_groups:
                task_groups[base_name] = []
            task_groups[base_name].append((variant_prefix, task_id))

        for base_name, variants in task_groups.items():
            variant_names = [v[0] for v in variants]
            print(f"Task '{base_name}': Running {len(variants)} variants ({', '.join(variant_names)})")

        self.setup()

        try:
            if not self.models:
                print("Warning: No models selected to run")
                return {}

            for model in self.models:
                provider = model.provider
                model_name = model.model_name
                print(f"\n=== Running benchmarks for {provider}/{model_name} ===")

                for task_id in tasks_to_run:
                    if task_id in BENCHMARK_TASKS:
                        print(f"\nTask: {task_id} - {BENCHMARK_TASKS[task_id]['description']}")
                        self.run_task_with_model(task_id, BENCHMARK_TASKS[task_id], model)
                    else:
                        print(f"Unknown task: {task_id}")

            self.save_results()
            self.print_summary()

            if self.store_in_weaviate:
                self._store_in_weaviate()

            return self.results
        finally:
            self.cleanup()

    def setup(self):
        """Setup resources for benchmark runs."""
        os.makedirs(self.output_dir, exist_ok=True)
        self.docker_executor = DockerExecutor(network="bridge", timeout=120)

        wcd_url = os.environ.get("WCD_TEST_URL")
        wcd_key = os.environ.get("WCD_TEST_KEY")

        if not wcd_url or not wcd_key:
            print("Warning: WCD_TEST_URL or WCD_TEST_KEY not set. Weaviate operations may fail.")

        for env_name in ENV_VAR_NAMES.values():
            if not os.environ.get(env_name):
                provider_name = env_name.split("_")[0].capitalize()
                print(f"Warning: {env_name} not set. {provider_name} operations may fail.")

        self.env_vars = {
            "WCD_TEST_URL": wcd_url,
            "WCD_TEST_KEY": wcd_key,
            "OPENAI_API_KEY": os.environ.get("OPENAI_API_KEY"),
            "COHERE_API_KEY": os.environ.get("COHERE_API_KEY"),
            "ANTHROPIC_API_KEY": os.environ.get("ANTHROPIC_API_KEY"),
            "GEMINI_API_KEY": os.environ.get("GEMINI_API_KEY"),
        }

    def cleanup(self):
        """Clean up resources."""
        if self.docker_executor:
            self.docker_executor.cleanup()

    def run_task_with_model(
        self, task_id: str, task_data: Dict[str, Any], model_enum: ModelNames
    ) -> Dict[str, Any]:
        """Run a single task with a specific model, including all repetitions.

        Executes preparatory steps (e.g. dataset loading) once, then runs
        the model+task combination for the configured number of repetitions.
        Results are aggregated if repetitions > 1.

        Args:
            task_id: The full variant task ID (e.g. 'zero_shot_connect').
            task_data: Task dict containing 'prompt' and 'description'.
            model_enum: The ModelNames enum for the model to run.

        Returns:
            Aggregated result dict with success, duration, pass_rate, etc.
        """
        provider = model_enum.provider
        model_name = model_enum.model_name
        model_id = f"{provider}/{model_name}"
        print(f"\nRunning with model: {model_id}")

        if model_id not in self.results:
            self.results[model_id] = {}

        prompt = task_data["prompt"]

        # Run preparatory steps once
        try:
            task_variant_data = task_registry.get_task_variant(task_id)
            if task_variant_data:
                task_obj = task_variant_data.get("task")
                if task_obj and task_obj.preparatory_steps:
                    print("  Running preparatory steps...")
                    from weaviate_vibe_eval.benchmarks.tasks import preload_wine_reviews, create_demo_products_collection
                    for step in task_obj.preparatory_steps:
                        if step == "preload_wine_reviews":
                            preload_wine_reviews()
                        elif step == "create_demo_products_collection":
                            create_demo_products_collection()
                        else:
                            print(f"  Warning: Preparatory step '{step}' not found")
        except Exception as e:
            logger.warning(f"Preparatory step failed: {e}")

        # Run repetitions
        repetition_results = []
        for rep in range(1, self.repetitions + 1):
            if self.repetitions > 1:
                print(f"  Repetition {rep}/{self.repetitions}")

            task_result = self._execute_single_run(task_id, task_data, model_enum, prompt, rep)
            repetition_results.append(task_result)

        # Aggregate results
        if self.repetitions == 1:
            aggregated = repetition_results[0]
        else:
            aggregated = self._aggregate_repetitions(repetition_results)

        self.results[model_id][task_id] = aggregated
        return aggregated

    def _execute_single_run(
        self, task_id: str, task_data: Dict[str, Any], model_enum: ModelNames, prompt: str, repetition: int
    ) -> Dict[str, Any]:
        """Execute a single benchmark run (one model, one task, one repetition).

        Creates a fresh model instance, generates code, executes it in Docker,
        and optionally runs the LLM judge for code comparison and failure analysis.

        Args:
            task_id: The full variant task ID.
            task_data: Task dict containing 'prompt' and 'description'.
            model_enum: The ModelNames enum for the model to run.
            prompt: The full prompt string to send to the model.
            repetition: The 1-indexed repetition number.

        Returns:
            Result dict with keys: success, timestamp, duration, prompt,
            generated_text, stdout, stderr, exit_code, repetition,
            and optionally code_comparison (when judge is enabled).
        """
        try:
            model = create_model(model_enum)
            start_time = time.time()

            generated_text, execution_result = generate_and_execute(
                model=model,
                prompt=prompt,
                docker_executor=self.docker_executor,
                env_vars=self.env_vars,
            )

            duration = time.time() - start_time
            timestamp = datetime.datetime.now().isoformat()

            if execution_result:
                stdout, stderr, exit_code = execution_result
                success = exit_code == 0

                task_result = {
                    "success": success,
                    "timestamp": timestamp,
                    "duration": duration,
                    "prompt": prompt,
                    "generated_text": generated_text,
                    "stdout": stdout,
                    "stderr": stderr,
                    "exit_code": exit_code,
                    "repetition": repetition,
                }

                status = "PASSED" if success else "FAILED"
                print(f"  {'  ' if self.repetitions > 1 else ''}{status} in {duration:.2f}s (exit code: {exit_code})")

                if self.verbose:
                    print(f"\nGenerated Code:\n---\n{generated_text}\n---")
                    print(f"\nOutput:\n---\n{stdout}\n---")
                    if stderr:
                        print(f"\nErrors:\n---\n{stderr}\n---")
            else:
                print(f"  FAILED: No code was executed")
                task_result = {
                    "success": False,
                    "timestamp": timestamp,
                    "duration": duration,
                    "prompt": prompt,
                    "generated_text": generated_text,
                    "error": "No code was executed",
                    "repetition": repetition,
                }

            # Judge evaluation
            if self.use_judge:
                canonical_code = None
                task_variant_data = task_registry.get_task_variant(task_id)
                if task_variant_data:
                    task_obj = task_variant_data.get("task")
                    if task_obj and task_obj.canonical_implementation:
                        canonical_code = task_obj.canonical_implementation

                if canonical_code:
                    task_description = task_data.get("description", "")
                    generated_code = extract_python_code(generated_text)
                    print(f"  Running LLM code comparison...")
                    evaluation = self.judge.compare_code_implementations(
                        generated_code=generated_code,
                        canonical_code=canonical_code,
                        task_description=task_description,
                        execution_result=task_result,
                    )
                    task_result["code_comparison"] = evaluation
                    print(f"  Code similarity score: {evaluation.get('similarity_score', 0)}/5")

                    if not task_result.get("success") and evaluation.get("failure_analysis"):
                        print(f"  Failure analysis: {evaluation['failure_analysis']}")
                        if evaluation.get("root_cause"):
                            print(f"  Root cause: {evaluation['root_cause']}")
                        if evaluation.get("suggested_fix"):
                            print(f"  Suggested fix: {evaluation['suggested_fix']}")

            return task_result
        except Exception as e:
            logger.error(f"Error running task {task_id}: {e}")
            print(f"  ERROR: {str(e)}")
            return {
                "success": False,
                "timestamp": datetime.datetime.now().isoformat(),
                "prompt": prompt,
                "error": str(e),
                "repetition": repetition,
            }

    def _aggregate_repetitions(self, results: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Aggregate results from multiple repetitions into a single result dict.

        Args:
            results: List of individual repetition result dicts.

        Returns:
            Aggregated dict with: repetitions, pass_count, pass_rate,
            avg/median/min/max_duration, success (any passed), all_passed,
            individual_results, and the last run's details for reporting.
        """
        successes = sum(1 for r in results if r.get("success", False))
        durations = [r.get("duration", 0) for r in results if "duration" in r]

        aggregated = {
            "repetitions": len(results),
            "pass_count": successes,
            "pass_rate": successes / len(results),
            "avg_duration": statistics.mean(durations) if durations else 0,
            "median_duration": statistics.median(durations) if durations else 0,
            "min_duration": min(durations) if durations else 0,
            "max_duration": max(durations) if durations else 0,
            "success": successes > 0,
            "all_passed": successes == len(results),
            "individual_results": results,
            # Keep the last run's details for the report
            "timestamp": results[-1].get("timestamp"),
            "prompt": results[-1].get("prompt"),
            "generated_text": results[-1].get("generated_text"),
            "stdout": results[-1].get("stdout"),
            "stderr": results[-1].get("stderr"),
            "exit_code": results[-1].get("exit_code"),
        }

        # Aggregate judge scores if present
        judge_scores = [
            r["code_comparison"]["similarity_score"]
            for r in results
            if "code_comparison" in r
        ]
        if judge_scores:
            aggregated["avg_similarity_score"] = statistics.mean(judge_scores)

        return aggregated

    def _store_in_weaviate(self):
        """Store results in a remote Weaviate cluster."""
        try:
            from weaviate_vibe_eval.utils.results_store import store_results
            run_config = {
                "models": [m.model_name for m in self.models],
                "tasks": self.task_ids,
                "repetitions": self.repetitions,
                "use_judge": self.use_judge,
            }
            count = store_results(self.results, self.run_id, run_config)
            print(f"\nStored {count} results in Weaviate (run_id={self.run_id})")
        except Exception as e:
            logger.error(f"Failed to store results in Weaviate: {e}")
            print(f"\nWarning: Failed to store results in Weaviate: {e}")

    def save_results(self):
        """Save results to disk as JSON (with metadata envelope) and Markdown report."""
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

        # Build metadata
        metadata = {
            "run_id": self.run_id,
            "timestamp": datetime.datetime.now().isoformat(),
            "git_commit": self._get_git_commit(),
            "models": [m.model_name for m in self.models],
            "tasks": self.task_ids,
            "repetitions": self.repetitions,
            "use_judge": self.use_judge,
        }

        output = {
            "metadata": metadata,
            "results": self.results,
        }

        filename = f"{self.output_dir}/benchmark_results_{timestamp}.json"
        with open(filename, "w") as f:
            json.dump(output, f, indent=2)
        print(f"\nResults saved to {filename}")

        markdown_filename = f"{self.output_dir}/benchmark_results_{timestamp}.md"
        self.save_markdown_report(markdown_filename)
        print(f"Markdown report saved to {markdown_filename}")

    def _get_git_commit(self) -> str:
        """Get the short git commit hash, or 'unknown' if not in a git repo."""
        try:
            import subprocess
            result = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                capture_output=True, text=True, check=True,
            )
            return result.stdout.strip()
        except Exception:
            return "unknown"

    def save_markdown_report(self, filename: str):
        """Save results as a human-readable Markdown report.

        Includes a summary table, and per-model per-task details with
        generated code, judge comparison, failure analysis, and execution output.

        Args:
            filename: Output file path for the Markdown report.
        """
        with open(filename, "w") as f:
            f.write("# Weaviate Benchmark Results\n\n")
            f.write(f"**Run ID**: {self.run_id}\n\n")
            f.write(f"**Generated on**: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")
            f.write(f"**Git commit**: {self._get_git_commit()}\n\n")
            f.write(f"**Repetitions per task**: {self.repetitions}\n\n")

            # Summary table
            f.write("## Summary\n\n")
            f.write("| Model | Passed | Total | Pass Rate | Avg Duration |\n")
            f.write("|-------|--------|-------|-----------|-------------|\n")

            for model_id, model_results in self.results.items():
                if self.repetitions > 1:
                    passed = sum(r.get("pass_count", 1 if r.get("success") else 0) for r in model_results.values())
                    total = sum(r.get("repetitions", 1) for r in model_results.values())
                else:
                    passed = sum(1 for r in model_results.values() if r.get("success", False))
                    total = len(model_results)
                rate = passed / max(total, 1) * 100
                durations = [r.get("avg_duration", r.get("duration", 0)) for r in model_results.values()]
                avg_dur = statistics.mean(durations) if durations else 0
                f.write(f"| {model_id} | {passed} | {total} | {rate:.0f}% | {avg_dur:.1f}s |\n")

            # Detailed results
            f.write("\n## Detailed Results\n\n")
            for model_id, model_results in self.results.items():
                f.write(f"### {model_id}\n\n")

                for task_id, task_result in model_results.items():
                    f.write(f"#### {task_id}\n\n")

                    if task_id in BENCHMARK_TASKS:
                        f.write(f"*{BENCHMARK_TASKS[task_id]['description']}*\n\n")

                    success = task_result.get("success", False)
                    duration = task_result.get("avg_duration", task_result.get("duration", 0))
                    status = "SUCCESS" if success else "FAILURE"
                    f.write(f"**Status**: {status} (runtime: {duration:.2f}s)\n\n")

                    if self.repetitions > 1:
                        pass_rate = task_result.get("pass_rate", 0)
                        f.write(f"**Pass rate**: {pass_rate * 100:.0f}% ({task_result.get('pass_count', 0)}/{task_result.get('repetitions', 1)})\n\n")

                    generated_code = extract_python_code(task_result.get("generated_text", ""))
                    f.write(f"**Generated Code**:\n```python\n{generated_code}\n```\n\n")

                    if "code_comparison" in task_result:
                        comp_result = task_result["code_comparison"]
                        similarity = comp_result.get("similarity_score", "N/A")
                        f.write(f"**Similarity Score**: {similarity}/5\n\n")
                        if "differences_summary" in comp_result:
                            f.write(f"**Differences Summary**: {comp_result['differences_summary']}\n\n")
                        if "key_differences" in comp_result:
                            f.write("**Key Differences**:\n")
                            for diff in comp_result["key_differences"]:
                                f.write(f"- {diff}\n")
                            f.write("\n")
                        if comp_result.get("failure_analysis"):
                            f.write(f"**Failure Analysis**: {comp_result['failure_analysis']}\n\n")
                        if comp_result.get("root_cause"):
                            f.write(f"**Root Cause**: {comp_result['root_cause']}\n\n")
                        if comp_result.get("suggested_fix"):
                            f.write(f"**Suggested Fix**: {comp_result['suggested_fix']}\n\n")

                    if "stdout" in task_result and task_result["stdout"]:
                        f.write(f"**Output**:\n```\n{task_result['stdout']}\n```\n\n")
                    if "stderr" in task_result and task_result["stderr"]:
                        f.write(f"**Errors**:\n```\n{task_result['stderr']}\n```\n\n")

                    f.write("---\n\n")

    def print_summary(self):
        """Print a summary of benchmark results."""
        print("\n=== BENCHMARK SUMMARY ===")

        if self.use_judge:
            print("\n--- Code Comparison Summary ---")
            for model_id, model_results in self.results.items():
                print(f"\n{model_id}:")
                for task_id, task_result in model_results.items():
                    if "code_comparison" in task_result:
                        comp_result = task_result["code_comparison"]
                        similarity = comp_result.get("similarity_score", "N/A")
                        status = "PASSED" if task_result.get("success") else "FAILED"
                        print(f"  {task_id}: {status} | Similarity score {similarity}/5")
                        if "differences_summary" in comp_result:
                            print(f"    Summary: {comp_result['differences_summary']}")
                        if not task_result.get("success") and comp_result.get("root_cause"):
                            print(f"    Root cause: {comp_result['root_cause']}")
                            if comp_result.get("suggested_fix"):
                                print(f"    Suggested fix: {comp_result['suggested_fix']}")

        print("\n--- Results by Task ---")

        all_task_ids = set()
        for model_results in self.results.values():
            all_task_ids.update(model_results.keys())

        task_groups = {}
        for task_id in sorted(all_task_ids):
            variant_prefix, base_name = _split_variant_id(task_id)

            if base_name not in task_groups:
                task_groups[base_name] = {
                    "Zero-Shot": [],
                    "Simple Example": [],
                    "Extensive Examples": []
                }

            if variant_prefix == "zero_shot":
                task_groups[base_name]["Zero-Shot"].append(task_id)
            elif variant_prefix == "simple_example":
                task_groups[base_name]["Simple Example"].append(task_id)
            elif variant_prefix == "extensive_examples":
                task_groups[base_name]["Extensive Examples"].append(task_id)

        for base_name, example_groups in task_groups.items():
            print(f"\nTask: {base_name}")

            for example_type, task_ids in example_groups.items():
                if task_ids:
                    print(f"\n  {example_type}:")
                    for task_id in sorted(task_ids):
                        for model_id in self.results.keys():
                            if task_id in self.results[model_id]:
                                result = self.results[model_id][task_id]
                                success = result.get("success", False)
                                duration = result.get("avg_duration", result.get("duration", 0))
                                exit_code = result.get("exit_code", "N/A")
                                status = "PASSED" if success else "FAILED"

                                extra = ""
                                if self.repetitions > 1:
                                    pr = result.get("pass_rate", 0)
                                    extra = f" | pass rate: {pr * 100:.0f}%"

                                print(f"    {model_id}: {status} in {duration:.2f}s (exit code: {exit_code}){extra}")

        print("\n--- Overall Results by Model ---")
        for model_id, model_results in self.results.items():
            if self.repetitions > 1:
                passed = sum(r.get("pass_count", 1 if r.get("success") else 0) for r in model_results.values())
                total = sum(r.get("repetitions", 1) for r in model_results.values())
            else:
                passed = sum(1 for r in model_results.values() if r.get("success", False))
                total = len(model_results)
            print(f"{model_id}: {passed}/{total} tasks successful")
