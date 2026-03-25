"""
Code extraction and execution pipeline.

Extracts Python code blocks from LLM-generated text and executes them
in Docker containers via the DockerExecutor.
"""

import re
from typing import Dict, Optional, Tuple

from weaviate_vibe_eval.models.model import BaseModel
from weaviate_vibe_eval.utils.docker_executor import DockerExecutor


def extract_python_code(text: str) -> str:
    """Extract the first Python code block from LLM-generated text.

    Tries three patterns in order:
    1. ```python ... ``` (explicit Python blocks)
    2. ``` ... ``` (generic code blocks)
    3. ```<any_tag> ... ``` (any language-tagged blocks)

    Args:
        text: Raw text from the LLM response, potentially containing
            markdown code blocks.

    Returns:
        The extracted code string. If no code block is found,
        returns the original text as-is.
    """
    python_blocks = re.findall(r"```python\n(.*?)\n```", text, re.DOTALL)

    if not python_blocks:
        python_blocks = re.findall(r"```\n(.*?)\n```", text, re.DOTALL)

    if not python_blocks:
        python_blocks = re.findall(r"```.*?\n(.*?)\n```", text, re.DOTALL)

    return python_blocks[0] if python_blocks else text


def generate_and_execute(
    model: BaseModel,
    prompt: str,
    docker_executor: DockerExecutor,
    env_vars: Optional[Dict[str, str]] = None,
) -> Tuple[str, Optional[Tuple[str, str, int]]]:
    """Generate code using an LLM and execute it in a Docker container.

    Args:
        model: The LLM model instance to generate code with.
        prompt: The task prompt to send to the model.
        docker_executor: DockerExecutor instance for sandboxed execution.
        env_vars: Environment variables to pass into the Docker container
            (e.g. API keys, Weaviate credentials).

    Returns:
        A tuple of (generated_text, execution_result) where:
        - generated_text: The raw LLM response.
        - execution_result: A (stdout, stderr, exit_code) tuple, or None
          if no code block was found in the response.
    """
    generated_text = model.generate(prompt)

    code_block = extract_python_code(generated_text)
    if not code_block:
        return generated_text, None

    execution_result = docker_executor.execute_code(
        code=code_block, env_vars=env_vars
    )
    return generated_text, execution_result
