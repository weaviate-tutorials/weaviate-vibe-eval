from typing import Dict, Any, List, Optional
import re

from weaviate_vibe_eval.models.model import BaseModel, ModelNames, AnthropicModel


class JudgeModel:
    """
    LLM-based judge for comparing generated Weaviate code against canonical implementations
    and diagnosing failures.
    """

    def __init__(
        self,
        model: Optional[BaseModel] = None,
        model_name: ModelNames = ModelNames.CLAUDE_SONNET_4_6,
    ):
        self.model = model or AnthropicModel(model_name=model_name)

    def compare_code_implementations(
        self,
        generated_code: str,
        canonical_code: str,
        task_description: str,
        execution_result: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        prompt = self._create_comparison_prompt(
            generated_code, canonical_code, task_description, execution_result
        )

        comparison_text = self.model.generate(prompt, temperature=0.1)
        parsed_results = self._parse_comparison(comparison_text)

        return {
            "raw_comparison": comparison_text,
            "similarity_score": parsed_results.get("similarity_score", 0),
            "key_differences": parsed_results.get("key_differences", []),
            "differences_summary": parsed_results.get("differences_summary", ""),
            "failure_analysis": parsed_results.get("failure_analysis", ""),
            "root_cause": parsed_results.get("root_cause", ""),
            "suggested_fix": parsed_results.get("suggested_fix", ""),
        }

    def _create_comparison_prompt(
        self,
        generated_code: str,
        canonical_code: str,
        task_description: str,
        execution_result: Optional[Dict[str, Any]] = None,
    ) -> str:
        execution_context = ""
        if execution_result:
            success = execution_result.get("success", False)
            exit_code = execution_result.get("exit_code", "N/A")
            stdout = (execution_result.get("stdout", "") or "")[:3000]
            stderr = (execution_result.get("stderr", "") or "")[:3000]

            execution_context = f"""
### Execution Result
- **Success**: {success}
- **Exit Code**: {exit_code}

**stdout**:
```
{stdout}
```

**stderr**:
```
{stderr}
```
"""

        failure_instructions = ""
        if execution_result and not execution_result.get("success", True):
            failure_instructions = """
6. **Failure Analysis**: The generated code FAILED to execute. Based on the stderr output, the generated code, and the canonical implementation:
   - Diagnose what went wrong and why
   - Identify the root cause (e.g., wrong API method, missing import, incorrect parameter, deprecated syntax, logic error)
   - Suggest a specific fix that would make the generated code work

Please include these additional sections in your response (do NOT wrap these sections in code fences):

Failure Analysis: <detailed explanation of what went wrong and why>
Root Cause: <one-line summary of the root cause>
Suggested Fix: <describe the fix in plain text, e.g. "Change client.connect(...) to weaviate.connect_to_weaviate_cloud(...) and pass auth_credentials=Auth.api_key(key)">
"""

        return f"""
You are an expert code reviewer.
Your task is to compare generated Python code for a Weaviate task against
a canonical implementation.

In particular, you are looking to see if the generated code is using the
Weaviate API in the correct way. They may be using the API incorrectly, or
recalling an older version of the API than the canonical implementation.


### Task Description
{task_description}

### Generated Code
```python
{generated_code}
```

### Canonical Implementation
```python
{canonical_code}
```
{execution_context}
### Focus Areas for Weaviate API Evaluation
When analyzing the code, pay special attention to these aspects of Weaviate client library usage, such as:

1. **Client Configuration**: Check initialization parameters, authentication methods, and connection settings.

2. **Collection Definitions**: Examine how collection definitions are created, including:
   - Collection names and properties
   - Data types and cross-references
   - Vectorizer and vector index configuration settings
   - Inverted indices and tokenization

3. **Query Construction**: Assess the query building approach, including:
   - Filter syntax and structure
   - Property selection and projection
   - Near vector parameters (distance, certainty)
   - Query operators (And, Or, Not)

4. **Data Operations**: Review object creation, retrieval, updates and deletions, focusing on:
   - Batch vs. single operations
   - UUID handling
   - Vector embedding assignment
   - References between objects

5. **API Version Compatibility**: Note any usage of deprecated methods or parameters compared to the canonical implementation.

Keep in mind that not all tasks require all of these operations.

### Instructions
1. Analyze how similar the generated code is to the canonical implementation.
2. Identify key differences in the API usage. Focus on the differences in how it uses the Weaviate client library, not any other differences.
3. Explicitly state the differences in usage, such as classes, functions, or parameters.
4. Evaluate a similarity score from 1-5 (where 5 means nearly identical in approach and functionality).
5. Provide a concise summary of the differences (1-2 sentences).
{failure_instructions}
Focus ONLY on comparing the implementations, not on evaluating general code quality.

Please format your response as follows:
```
Similarity Score: X/5
Key Differences:
- difference 1
- difference 2
Differences Summary: <summary>
```
"""

    def _parse_comparison(self, comparison_text: str) -> Dict[str, Any]:
        result = {
            "similarity_score": 0,
            "key_differences": [],
            "differences_summary": "",
            "failure_analysis": "",
            "root_cause": "",
            "suggested_fix": "",
        }

        score_match = re.search(r"Similarity Score:\s*(\d+)/5", comparison_text)
        if score_match:
            result["similarity_score"] = int(score_match.group(1))

        if "Key Differences:" in comparison_text:
            differences_section = comparison_text.split("Key Differences:", 1)[1]
            if "Differences Summary:" in differences_section:
                differences_section = differences_section.split(
                    "Differences Summary:", 1
                )[0]

            differences = re.findall(
                r"- (.*?)(?=$|\n- )", differences_section, re.DOTALL
            )
            result["key_differences"] = [d.strip() for d in differences]

        # Use section headers as boundaries — order matters (each section ends where the next begins)
        sections = [
            ("differences_summary", r"Differences Summary:"),
            ("failure_analysis", r"Failure Analysis:"),
            ("root_cause", r"Root Cause:"),
            ("suggested_fix", r"Suggested Fix:"),
        ]
        section_headers = [s[1] for s in sections]

        for i, (key, header) in enumerate(sections):
            # Build a pattern that captures everything from this header to the next section header (or end)
            remaining_headers = section_headers[i + 1:]
            if remaining_headers:
                end_pattern = "|".join(re.escape(h) for h in remaining_headers)
                pattern = header + r"\s*(.*?)(?=" + end_pattern + r"|\Z)"
            else:
                pattern = header + r"\s*(.*?)(?=\Z)"

            match = re.search(pattern, comparison_text, re.DOTALL)
            if match:
                result[key] = match.group(1).strip()

        return result
