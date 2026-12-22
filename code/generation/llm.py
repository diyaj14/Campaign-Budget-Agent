from __future__ import annotations

import base64
import json
import mimetypes
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Optional

import requests

from code.generation.settings import Settings

VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v", ".webm")
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".gif")


class ModelError(RuntimeError):
    pass


@dataclass
class UsageEvent:
    provider: str
    model: str
    purpose: str = "planner"
    input_tokens: int = 0
    output_tokens: int = 0

    def to_dict(self) -> dict:
        return {
            "provider": self.provider,
            "model": self.model,
            "purpose": self.purpose,
            "input_tokens": int(self.input_tokens),
            "output_tokens": int(self.output_tokens),
        }


@dataclass
class UsageTracker:
    events: list[UsageEvent] = field(default_factory=list)

    def add(self, event: UsageEvent) -> None:
        self.events.append(event)

    def extend(self, rows: list[dict] | None) -> None:
        for row in rows or []:
            self.events.append(
                UsageEvent(
                    provider=str(row.get("provider") or ""),
                    model=str(row.get("model") or ""),
                    purpose=str(row.get("purpose") or "planner"),
                    input_tokens=int(row.get("input_tokens") or 0),
                    output_tokens=int(row.get("output_tokens") or 0),
                )
            )

    def models(self) -> list[dict]:
        grouped: dict[tuple[str, str], dict] = {}
        for event in self.events:
            key = (event.provider, event.model)
            item = grouped.setdefault(
                key,
                {
                    "provider": event.provider,
                    "model": event.model,
                    "calls": 0,
                    "planner_calls": 0,
                    "vision_calls": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "estimated_cost_usd": 0.0,
                    "cost_usd": 0.0,
                },
            )
            item["calls"] += 1
            if event.purpose in {"planner", "vision"}:
                item[f"{event.purpose}_calls"] += 1
            item["input_tokens"] += int(event.input_tokens)
            item["output_tokens"] += int(event.output_tokens)
        return [grouped[key] for key in sorted(grouped)]

    def totals(self) -> dict:
        models = self.models()
        input_tokens = sum(item["input_tokens"] for item in models)
        output_tokens = sum(item["output_tokens"] for item in models)
        return {
            "calls": sum(item["calls"] for item in models),
            "input": input_tokens,
            "output": output_tokens,
            "total": input_tokens + output_tokens,
        }


@dataclass
class LLMResponse:
    data: dict[str, Any]
    usage: UsageEvent


class _RateLimiter:
    def __init__(self, rpm: int):
        self.interval = 60.0 / max(1, rpm)
        self._last = 0.0

    def wait(self) -> None:
        now = time.monotonic()
        delay = self.interval - (now - self._last)
        if delay > 0:
            time.sleep(delay)
        self._last = time.monotonic()


class LLMClient:
    """Provider-neutral structured JSON client with pacing and retries."""

    def __init__(self, settings: Settings, usage: UsageTracker):
        self.settings = settings
        self.usage = usage
        self.session = requests.Session()
        self.limiter = _RateLimiter(settings.rpm)
        self.max_media_bytes = 18 * 1024 * 1024
        self.provider_cooldowns: dict[str, float] = {}

    def generate_json(
        self,
        *,
        prompt: str,
        schema: dict[str, Any],
        schema_name: str,
        system: str,
        purpose: Literal["vision", "planner"] = "planner",
        media_path: Optional[Path] = None,
        media_paths: Optional[list[Path]] = None,
    ) -> LLMResponse:
        input_media = list(media_paths or [])
        if media_path is not None:
            input_media.insert(0, media_path)
        if purpose == "vision":
            provider = self.settings.vision_provider
            model = self.settings.vision_model
            fallback_model = self.settings.fallback_vision_model
        else:
            provider = self.settings.planner_provider
            model = self.settings.planner_model
            fallback_model = self.settings.fallback_planner_model

        primary_error: Exception | None = None
        cooldown_until = self.provider_cooldowns.get(provider, 0.0)
        if cooldown_until > time.monotonic():
            primary_error = ModelError("provider is cooling down after repeated HTTP 429 responses")
        else:
            try:
                result = self._call(
                    provider=provider,
                    model=model,
                    prompt=prompt,
                    schema=schema,
                    schema_name=schema_name,
                    system=system,
                    media_paths=input_media,
                )
                result.usage.purpose = purpose
                return result
            except (ModelError, RuntimeError) as exc:
                primary_error = exc
                if "HTTP 429" in str(exc):
                    # Avoid burning the remaining run on a provider whose quota
                    # stayed exhausted after exponential backoff.
                    self.provider_cooldowns[provider] = time.monotonic() + 3600
        fallback = self.settings.fallback_provider
        if not fallback or fallback == provider:
            assert primary_error is not None
            raise primary_error
        try:
            result = self._call(
                provider=fallback,
                model=fallback_model,
                prompt=prompt,
                schema=schema,
                schema_name=schema_name,
                system=system,
                media_paths=input_media,
            )
            result.usage.purpose = purpose
            return result
        except (ModelError, RuntimeError) as fallback_error:
            raise ModelError(
                "primary provider failed: "
                f"{str(primary_error)[:400]}; fallback provider failed: "
                f"{str(fallback_error)[:400]}"
            ) from fallback_error

    def _call(
        self,
        *,
        provider: str,
        model: str,
        prompt: str,
        schema: dict[str, Any],
        schema_name: str,
        system: str,
        media_paths: list[Path],
    ) -> LLMResponse:
        provider = self.settings.require_provider(provider)
        if provider == "gemini":
            return self._gemini(
                prompt=prompt,
                schema=schema,
                schema_name=schema_name,
                system=system,
                model=model,
                media_paths=media_paths,
            )
        return self._openrouter(
            prompt=prompt,
            schema=schema,
            schema_name=schema_name,
            system=system,
            model=model,
            media_paths=media_paths,
        )

    def _sleep_before(self, attempt: int, retry_after: Optional[str] = None) -> None:
        self.limiter.wait()
        if attempt <= 0:
            return
        delay = min(60.0, (2**attempt) + random.random())
        if retry_after:
            try:
                delay = max(delay, min(90.0, float(retry_after)))
            except ValueError:
                pass
        time.sleep(delay)

    def _post(
        self,
        url: str,
        *,
        headers: dict,
        payload: dict,
    ) -> requests.Response:
        last_error = ""
        for attempt in range(5):
            self._sleep_before(
                attempt,
                retry_after=None,
            )
            response = self.session.post(
                url,
                headers=headers,
                json=payload,
                timeout=self.settings.timeout_seconds,
            )
            if response.status_code < 400:
                return response
            body = response.text[:2000]
            last_error = f"HTTP {response.status_code}: {body}"
            if response.status_code == 429 or response.status_code >= 500:
                delay = response.headers.get("Retry-After")
                if delay:
                    try:
                        time.sleep(max(0.0, min(90.0, float(delay))))
                    except ValueError:
                        pass
                continue
            raise ModelError(last_error)
        raise ModelError(last_error or "model request failed after retries")

    def _gemini(
        self,
        *,
        prompt: str,
        schema: dict[str, Any],
        schema_name: str,
        system: str,
        model: str,
        media_paths: list[Path],
    ) -> LLMResponse:
        key = self.settings.gemini_api_key
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not configured")
        url = f"{self.settings.gemini_base_url}/models/{model}:generateContent"
        parts: list[dict] = [{"text": prompt}]
        parts.extend(self._inline_media(path) for path in media_paths)

        generation_config: dict[str, Any] = {
            "temperature": 0.2,
            "topP": 0.95,
            "maxOutputTokens": self.settings.max_output_tokens,
            "responseMimeType": "application/json",
            "responseJsonSchema": schema,
        }
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": generation_config,
        }
        headers = {
            "x-goog-api-key": key,
            "Content-Type": "application/json",
        }

        try:
            response = self._post(url, headers=headers, payload=body)
        except ModelError as exc:
            if "responseJsonSchema" not in str(exc) and "Unknown field" not in str(exc):
                raise
            generation_config.pop("responseJsonSchema", None)
            body["generationConfig"] = generation_config
            response = self._post(url, headers=headers, payload=body)

        try:
            payload = response.json()
        except ValueError as exc:
            raise ModelError("Gemini returned non-JSON HTTP content") from exc
        candidates = payload.get("candidates") or []
        if not candidates:
            raise ModelError(f"Gemini response has no candidates: {str(payload)[:500]}")
        content = candidates[0].get("content") or {}
        chunks: list[str] = []
        for part in content.get("parts") or []:
            if part.get("thought"):
                continue
            text = part.get("text")
            if isinstance(text, str):
                chunks.append(text)
        text = "".join(chunks).strip()
        if not text:
            raise ModelError(f"Gemini returned no text: {str(payload)[:500]}")

        usage_meta = payload.get("usageMetadata") or {}
        usage = UsageEvent(
            provider="gemini",
            model=model,
            input_tokens=int(usage_meta.get("promptTokenCount") or 0),
            output_tokens=int(usage_meta.get("candidatesTokenCount") or 0),
        )
        self.usage.add(usage)
        return LLMResponse(data=_parse_json(text), usage=usage)

    def _openrouter(
        self,
        *,
        prompt: str,
        schema: dict[str, Any],
        schema_name: str,
        system: str,
        model: str,
        media_paths: list[Path],
    ) -> LLMResponse:
        key = self.settings.openrouter_api_key
        if not key:
            raise RuntimeError("OPENROUTER_API_KEY is not configured")
        url = f"{self.settings.openrouter_base_url}/chat/completions"
        content: list[dict] | str
        if not media_paths:
            content = prompt
        else:
            content = [{"type": "text", "text": prompt}]
            content.extend(self._openrouter_media(path) for path in media_paths)
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
            "temperature": 0.2,
            "max_tokens": self.settings.max_output_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": schema_name,
                    "strict": False,
                    "schema": schema,
                },
            },
        }
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://hackerrank.com/orchestrate",
            "X-Title": "Orchestrate campaign planner",
        }
        try:
            response = self._post(url, headers=headers, payload=body)
        except ModelError as exc:
            if media_paths:
                raise
            body["response_format"] = {"type": "json_object"}
            response = self._post(url, headers=headers, payload=body)

        try:
            payload = response.json()
        except ValueError as exc:
            raise ModelError("OpenRouter returned non-JSON HTTP content") from exc
        choices = payload.get("choices") or []
        if not choices:
            raise ModelError(f"OpenRouter response has no choices: {str(payload)[:500]}")
        text = (choices[0].get("message") or {}).get("content")
        if not isinstance(text, str) or not text.strip():
            raise ModelError(f"OpenRouter returned no text: {str(payload)[:500]}")

        usage_meta = payload.get("usage") or {}
        usage = UsageEvent(
            provider="openrouter",
            model=str(payload.get("model") or model),
            input_tokens=int(usage_meta.get("prompt_tokens") or 0),
            output_tokens=int(usage_meta.get("completion_tokens") or 0),
        )
        self.usage.add(usage)
        return LLMResponse(data=_parse_json(text), usage=usage)

    def _inline_media(self, media_path: Path) -> dict:
        path = Path(media_path)
        mime = _mime_type(path)
        size = path.stat().st_size
        if size > self.max_media_bytes:
            raise ModelError(f"media file is too large for inline Gemini input: {size} bytes")
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        return {"inlineData": {"mimeType": mime, "data": encoded}}

    def _openrouter_media(self, media_path: Path) -> dict:
        path = Path(media_path)
        mime = _mime_type(path)
        size = path.stat().st_size
        if size > self.max_media_bytes:
            raise ModelError(f"media file is too large for inline OpenRouter input: {size} bytes")
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        data_url = f"data:{mime};base64,{encoded}"
        if path.suffix.lower() in VIDEO_SUFFIXES:
            return {"type": "video_url", "video_url": {"url": data_url}}
        return {"type": "image_url", "image_url": {"url": data_url}}


def _mime_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in {".mp4", ".m4v"}:
        return "video/mp4"
    if suffix == ".mov":
        return "video/quicktime"
    if suffix == ".webm":
        return "video/webm"
    if suffix in IMAGE_SUFFIXES:
        guessed, _ = mimetypes.guess_type(path.name)
        return guessed or "image/jpeg"
    raise ModelError(f"unsupported media type: {suffix or 'unknown'}")


def _parse_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
        cleaned = cleaned.strip()
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start < 0 or end <= start:
            raise ModelError(f"model did not return a JSON object: {cleaned[:500]}")
        try:
            value = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ModelError(f"model returned invalid JSON: {cleaned[:500]}") from exc
    if not isinstance(value, dict):
        raise ModelError("model returned JSON that is not an object")
    return value
