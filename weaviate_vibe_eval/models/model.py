"""
LLM provider implementations for benchmark code generation.

Defines the BaseModel abstract class and concrete implementations for
Anthropic, Cohere, OpenAI, and Google Gemini APIs. All providers share
a common generate() interface and include retry logic for transient failures.
"""

import time
import logging
import anthropic
import cohere
from openai import OpenAI
from abc import ABC, abstractmethod
from enum import Enum
from typing import Dict, Optional, Union, Any
from google import genai

logger = logging.getLogger(__name__)


class ModelNames(Enum):
    """
    Enum for supported model names with provider information.
    Each enum value is a tuple of (model_name, provider_name).
    """

    # Anthropic models
    CLAUDE_OPUS_4_6 = ("claude-opus-4-6", "anthropic")
    CLAUDE_SONNET_4_6 = ("claude-sonnet-4-6", "anthropic")
    CLAUDE_4_OPUS_20250514 = ("claude-opus-4-20250514", "anthropic")
    CLAUDE_4_SONNET_20250514 = ("claude-sonnet-4-20250514", "anthropic")
    CLAUDE_HAIKU_4_5 = ("claude-haiku-4-5-20251001", "anthropic")
    CLAUDE_3_7_SONNET_20250219 = ("claude-3-7-sonnet-20250219", "anthropic")
    CLAUDE_3_5_SONNET_20241022 = ("claude-3-5-sonnet-20241022", "anthropic")
    CLAUDE_3_5_HAIKU_20241022 = ("claude-3-5-haiku-20241022", "anthropic")
    # Cohere models
    COHERE_COMMAND_A_03_2025 = ("command-a-03-2025", "cohere")
    COHERE_COMMAND_R_PLUS_08_2024 = ("command-r-plus-08-2024", "cohere")
    # OpenAI models
    OPENAI_GPT5_20250807 = ("gpt-5-2025-08-07", "openai")
    OPENAI_GPT5_MINI_20250807 = ("gpt-5-mini-2025-08-07", "openai")
    OPENAI_GPT5_NANO_20250807 = ("gpt-5-nano-2025-08-07", "openai")
    OPENAI_O3_20250612 = ("o3-2025-06-12", "openai")
    OPENAI_O4_MINI_20250416 = ("o4-mini-2025-04-16", "openai")
    OPENAI_O3_MINI_20250131 = ("o3-mini-2025-01-31", "openai")
    OPENAI_GPT4O_20241120 = ("gpt-4o-2024-11-20", "openai")
    OPENAI_GPT4O_MINI_20240718 = ("gpt-4o-mini-2024-07-18", "openai")
    OPENAI_GPT4_5_PREVIEW_20250227 = ("gpt-4.5-preview-2025-02-27", "openai")
    OPENAI_CHATGPT_4O_LATEST = ("chatgpt-4o-latest", "openai")
    OPENAI_GPT4_1_20250414 = ("gpt-4.1-2025-04-14", "openai")
    OPENAI_GPT4_1_MINI_20250414 = ("gpt-4.1-mini-2025-04-14", "openai")
    # Gemini models
    GEMINI_2_5_PRO = ("gemini-2.5-pro", "gemini")
    GEMINI_2_5_FLASH = ("gemini-2.5-flash", "gemini")
    GEMINI_2_5_FLASH_LITE = ("gemini-2.5-flash-lite", "gemini")
    GEMINI_2_5_PRO_EXP_03_25 = ("gemini-2.5-pro-exp-03-25", "gemini")
    GEMINI_2_0_FLASH_LITE = ("gemini-2.0-flash-lite", "gemini")

    @property
    def model_name(self):
        """Get the model name string (e.g. 'claude-sonnet-4-6')."""
        return self.value[0]

    @property
    def provider(self):
        """Get the provider name (e.g. 'anthropic')."""
        return self.value[1]


def _retry_with_backoff(func, max_retries=3, base_delay=2.0):
    """Execute a function with exponential backoff on failure.

    Args:
        func: Zero-argument callable to execute.
        max_retries: Maximum number of attempts before re-raising.
        base_delay: Base delay in seconds, doubled on each retry (2s, 4s, 8s).

    Returns:
        The return value of func() on success.

    Raises:
        Exception: The last exception if all retries are exhausted.
    """
    for attempt in range(max_retries):
        try:
            return func()
        except Exception as e:
            if attempt == max_retries - 1:
                raise
            delay = base_delay * (2 ** attempt)
            logger.warning(
                f"API call failed (attempt {attempt + 1}/{max_retries}): {e}. "
                f"Retrying in {delay:.1f}s..."
            )
            time.sleep(delay)


class BaseModel(ABC):
    """Abstract base class for LLM implementations.

    All provider-specific models inherit from this class and implement
    the generate() method. The model_name and provider attributes are
    set from the ModelNames enum or from raw strings.

    Args:
        model_name: The model identifier, either a ModelNames enum or a string.
        model_params: Optional dictionary of additional model configuration.
    """

    def __init__(
        self,
        model_name: Union[str, ModelNames],
        model_params: Optional[Dict[str, Any]] = None,
    ):
        if isinstance(model_name, ModelNames):
            self.model_name = model_name.model_name
            self.provider = model_name.provider
        else:
            self.model_name = model_name

        self.model_params = model_params or {}

    @abstractmethod
    def generate(
        self, prompt: str, temperature: Optional[float] = 0.1, max_tokens: int = 2000
    ) -> str:
        """Generate text from the model based on the prompt.

        Args:
            prompt: The input prompt for the model.
            temperature: Controls randomness (lower = more deterministic).
                Set to None to use the provider's default.
            max_tokens: Maximum number of tokens to generate.

        Returns:
            Generated text as a string, or empty string if no content.
        """
        pass


class AnthropicModel(BaseModel):
    """Anthropic Claude API implementation.

    Args:
        model_name: Claude model to use. Defaults to Claude Sonnet 4.6.
        api_key: Anthropic API key. If None, uses ANTHROPIC_API_KEY env var.
        model_params: Optional additional configuration.
    """

    def __init__(
        self,
        model_name: Union[str, ModelNames] = ModelNames.CLAUDE_SONNET_4_6,
        api_key: Optional[str] = None,
        model_params: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(model_name, model_params)
        self.client = anthropic.Anthropic(api_key=api_key)
        self.provider = "anthropic"

    def generate(
        self, prompt: str, temperature: Optional[float] = 0.1, max_tokens: int = 2000
    ) -> str:
        """Generate text using the Anthropic Messages API with retry logic."""
        params = {
            "model": self.model_name,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        if temperature is not None:
            params["temperature"] = temperature

        def _call():
            return self.client.messages.create(**params)

        response = _retry_with_backoff(_call)

        if response.content and len(response.content) > 0:
            return response.content[0].text
        return ""


class CohereModel(BaseModel):
    """Cohere API implementation.

    Args:
        model_name: Cohere model to use. Defaults to Command A.
        api_key: Cohere API key. If None, uses COHERE_API_KEY env var.
        model_params: Optional additional configuration.
    """

    def __init__(
        self,
        model_name: Union[str, ModelNames] = ModelNames.COHERE_COMMAND_A_03_2025,
        api_key: Optional[str] = None,
        model_params: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(model_name, model_params)
        self.client = cohere.ClientV2(api_key=api_key)
        self.provider = "cohere"

    def generate(
        self, prompt: str, temperature: Optional[float] = 0.1, max_tokens: int = 2000
    ) -> str:
        """Generate text using the Cohere Chat API with retry logic."""
        params = {
            "model": self.model_name,
            "messages": [{"role": "user", "content": prompt}],
        }
        if temperature is not None:
            params["temperature"] = temperature
        params["max_tokens"] = max_tokens

        def _call():
            return self.client.chat(**params)

        response = _retry_with_backoff(_call)

        if response.message and response.message.content:
            return response.message.content[0].text
        return ""


class OpenAIModel(BaseModel):
    """OpenAI API implementation.

    Handles both legacy models (GPT-4o, GPT-4.5, GPT-4.1) that use max_tokens
    and temperature, and reasoning models (o3, o4-mini, GPT-5) that use
    max_completion_tokens and don't support temperature.

    Args:
        model_name: OpenAI model to use. Defaults to GPT-4o.
        api_key: OpenAI API key. If None, uses OPENAI_API_KEY env var.
        model_params: Optional additional configuration.
    """

    def __init__(
        self,
        model_name: Union[str, ModelNames] = ModelNames.OPENAI_GPT4O_20241120,
        api_key: Optional[str] = None,
        model_params: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(model_name, model_params)
        self.client = OpenAI(api_key=api_key)
        self.provider = "openai"

    def _is_legacy_model(self) -> bool:
        """Check if the model uses legacy max_tokens/temperature params.

        Returns:
            True for GPT-4o, GPT-4.5, GPT-4.1, and ChatGPT models.
            False for reasoning models (o3, o4-mini, GPT-5).
        """
        return "gpt-4o" in self.model_name or "gpt-4.5" in self.model_name or "gpt-4.1" in self.model_name or "chatgpt" in self.model_name

    def generate(
        self, prompt: str, temperature: Optional[float] = 0.1, max_tokens: int = 2000
    ) -> str:
        """Generate text using the OpenAI Chat Completions API with retry logic."""
        params = {
            "model": self.model_name,
            "messages": [{"role": "user", "content": prompt}],
        }

        if self._is_legacy_model():
            params["max_tokens"] = max_tokens
        else:
            params["max_completion_tokens"] = max_tokens

        if temperature is not None:
            if self._is_legacy_model():
                params["temperature"] = temperature
            else:
                logger.info(f"Skipping temperature for reasoning model {self.model_name}")

        def _call():
            return self.client.chat.completions.create(**params)

        response = _retry_with_backoff(_call)

        if response.choices and len(response.choices) > 0:
            return response.choices[0].message.content or ""
        return ""


class GeminiModel(BaseModel):
    """Google Gemini API implementation.

    Args:
        model_name: Gemini model to use. Defaults to Gemini 2.5 Flash Lite.
        api_key: Google AI API key. If None, uses GEMINI_API_KEY env var.
        model_params: Optional additional configuration.
    """

    def __init__(
        self,
        model_name: Union[str, ModelNames] = ModelNames.GEMINI_2_5_FLASH_LITE,
        api_key: Optional[str] = None,
        model_params: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(model_name, model_params)
        self.client = genai.Client(api_key=api_key)
        self.provider = "gemini"

    def generate(
        self, prompt: str, temperature: Optional[float] = 0.1, max_tokens: int = 2000
    ) -> str:
        """Generate text using the Gemini Content Generation API with retry logic."""
        config = {}
        if temperature is not None:
            config["temperature"] = temperature
        if max_tokens:
            config["max_output_tokens"] = max_tokens

        def _call():
            return self.client.models.generate_content(
                model=self.model_name,
                contents=prompt,
                config=config if config else None,
            )

        response = _retry_with_backoff(_call)

        if response and hasattr(response, "text"):
            return response.text
        return ""
