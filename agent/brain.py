"""
DATA RESEARCH AND ANALYSIS AGENT
Core Reasoning Engine (agent/brain.py)

Responsibilities:
1. Manage authenticated connection to the Google Gemini API.
2. Enforce HTTP timeouts so network calls never hang indefinitely.
3. Automatically fall back to secondary Gemini Flash models during 503/504 traffic spikes.
4. Provide both natural-language (`think`) and Pydantic-validated (`think_structured`) reasoning.
"""

import os
import time
from pathlib import Path
from typing import Type, TypeVar

from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.genai.errors import ServerError
from pydantic import BaseModel

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(dotenv_path=PROJECT_ROOT / ".env")

T = TypeVar("T", bound=BaseModel)


class AgentBrain:
    """Central AI reasoning engine powered by Google Gemini with automatic fallback."""

    def __init__(
        self,
        model_name: str | None = None,
        fallback_models: list[str] | None = None,
        timeout_ms: int = 60000,
    ):
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key or api_key.strip().startswith("your_"):
            raise ValueError("GEMINI_API_KEY is missing or invalid in .env")

        primary = (model_name or os.getenv("GEMINI_MODEL", "gemini-3.6-flash")).strip()
        if not primary or primary.startswith("your_"):
            raise ValueError("GEMINI_MODEL is missing or invalid in .env")

        # Build deduplicated ordered list of primary + proven fast fallback models
        defaults = ["gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite"]
        candidates = [primary] + (fallback_models if fallback_models is not None else defaults)
        self.models = list(dict.fromkeys(candidates))
        self.active_model = primary

        self.client = genai.Client(
            api_key=api_key.strip(),
            http_options=types.HttpOptions(timeout=timeout_ms),
        )

    def _call_with_fallback(self, contents: str, config: types.GenerateContentConfig) -> str:
        """Try primary model first; fail over automatically on any 5xx ServerError, 429, or timeout."""
        last_error = None

        for model_id in self.models:
            try:
                response = self.client.models.generate_content(
                    model=model_id,
                    contents=contents,
                    config=config,
                )
                if not response.text:
                    raise RuntimeError(f"Model '{model_id}' returned an empty response.")

                self.active_model = model_id
                return response.text

            except ServerError as err:
                # Automatically catches ALL 500, 503 UNAVAILABLE, and 504 DEADLINE_EXCEEDED errors
                last_error = err
                print(f"[AgentBrain] '{model_id}' server error ({err}). Trying next model...")
                time.sleep(1)
                continue

            except Exception as err:
                last_error = err
                err_str = str(err)
                if any(code in err_str for code in ("429", "RESOURCE_EXHAUSTED", "timed out", "Timeout", "404")):
                    print(f"[AgentBrain] '{model_id}' unavailable ({type(err).__name__}). Trying next model...")
                    time.sleep(1)
                    continue
                raise err

        raise RuntimeError(f"All configured Gemini models failed. Last error: {last_error}")

    def think(
        self,
        prompt: str,
        system_instruction: str = "",
        temperature: float = 0.2,
    ) -> str:
        """Generate a standard natural-language reasoning response."""
        config = types.GenerateContentConfig(
            system_instruction=system_instruction if system_instruction else None,
            temperature=temperature,
        )
        return self._call_with_fallback(contents=prompt, config=config)

    def think_structured(
        self,
        prompt: str,
        response_schema: Type[T],
        system_instruction: str = "",
        temperature: float = 0.1,
    ) -> T:
        """Generate a response strictly conforming to a Pydantic BaseModel schema."""
        config = types.GenerateContentConfig(
            system_instruction=system_instruction if system_instruction else None,
            response_mime_type="application/json",
            response_schema=response_schema,
            temperature=temperature,
        )
        raw_json = self._call_with_fallback(contents=prompt, config=config)
        return response_schema.model_validate_json(raw_json)