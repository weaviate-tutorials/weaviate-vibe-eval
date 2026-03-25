# check_weaviate_vibes.py
from weaviate_vibe_eval.models.model import ModelNames
from weaviate_vibe_eval.benchmarks.benchmark_runner import BenchmarkRunner

# Only run with specific models
custom_benchmark = BenchmarkRunner(
    output_dir="results/custom",
    models=[
        # Anthropic models
        ModelNames.CLAUDE_OPUS_4_6,
        ModelNames.CLAUDE_SONNET_4_6,
        ModelNames.CLAUDE_HAIKU_4_5,
        # OpenAI models
        ModelNames.OPENAI_GPT5_20250807,
        ModelNames.OPENAI_GPT5_MINI_20250807,
        ModelNames.OPENAI_GPT5_NANO_20250807,
        # ModelNames.OPENAI_O3_20250612,
        # ModelNames.OPENAI_O4_MINI_20250416,
        # Gemini models
        ModelNames.GEMINI_2_5_PRO,
        ModelNames.GEMINI_2_5_FLASH,
        ModelNames.GEMINI_2_5_FLASH_LITE,
        # Cohere models
        ModelNames.COHERE_COMMAND_A_03_2025,
        # ========================================================================================================================
        # Older models (uncomment to include)
        # ========================================================================================================================
        # ModelNames.CLAUDE_4_OPUS_20250514,
        # ModelNames.CLAUDE_4_SONNET_20250514,
        # ModelNames.CLAUDE_3_7_SONNET_20250219,
        # ModelNames.CLAUDE_3_5_SONNET_20241022,
        # ModelNames.CLAUDE_3_5_HAIKU_20241022,
        # ModelNames.COHERE_COMMAND_R_PLUS_08_2024,
        # ModelNames.GEMINI_2_5_PRO_EXP_03_25,
        # ModelNames.GEMINI_2_0_FLASH_LITE,
        # ModelNames.OPENAI_GPT4O_20241120,
        # ModelNames.OPENAI_GPT4O_MINI_20240718,
        # ModelNames.OPENAI_GPT4_5_PREVIEW_20250227,
        # ModelNames.OPENAI_O3_MINI_20250131,
        # ModelNames.OPENAI_CHATGPT_4O_LATEST,
        # ModelNames.OPENAI_GPT4_1_20250414,
        # ModelNames.OPENAI_GPT4_1_MINI_20250414,
    ],
    tasks=[
        # ========================================================================================================================
        # These tests check the model's ability to generate working v4 Weaviate Python client code
        # ========================================================================================================================
        "connect",
        "create_collection",
        "batch_import",
        "basic_semantic_search",
        "complex_hybrid_query",
        # ========================================================================================================================
        # The 'made_up_syntax' task is a test of non-existing syntax, to test instruction following
        # ========================================================================================================================
        # "made_up_syntax",
        # "slightlyl_similar_made_up_syntax",
    ],
    use_judge=False,
    verbose=False,
    repetitions=1,  # Set >1 for statistical rigor (e.g., 3 or 5)
    store_in_weaviate=False,  # Set True to persist results to a remote Weaviate cluster
)

custom_results = custom_benchmark.run_benchmarks()
