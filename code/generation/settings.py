from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


def _load_dotenv(root: Path) -> None:
    """Load KEY=VALUE pairs without overwriting the process environment."""

    candidates = [
        root / ".env",
        Path.cwd() / ".env",
        root / "code" / ".env",
        Path.cwd() / "code" / ".env",
    ]
    seen: set[Path] = set()
    for path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in seen or not resolved.is_file():
            continue
        seen.add(resolved)
        try:
            lines = resolved.read_text(encoding="utf-8-sig").splitlines()
        except OSError:
            continue
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].lstrip()
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, value)


def _env_int(name: str, default: int, minimum: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def _env_float(name: str, default: float, minimum: float = 0.0) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(minimum, float(raw))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    root: Path
    gemini_api_key: Optional[str]
    openrouter_api_key: Optional[str]
    vision_provider: str
    vision_model: str
    planner_provider: str
    planner_model: str
    fallback_provider: str
    fallback_vision_model: str
    fallback_planner_model: str
    gemini_base_url: str
    openrouter_base_url: str
    rpm: int
    timeout_seconds: int
    max_output_tokens: int
    vision_cache: Path
    checkpoint_dir: Path

    @classmethod
    def load(cls, root: Path) -> "Settings":
        root = Path(root).resolve()
        _load_dotenv(root)
        gemini_key = (os.getenv("GEMINI_API_KEY") or "").strip() or None
        openrouter_key = (os.getenv("OPENROUTER_API_KEY") or "").strip() or None

        default_provider = "gemini" if gemini_key else "openrouter" if openrouter_key else ""
        vision_provider = (os.getenv("VISION_PROVIDER") or default_provider).strip().lower()
        planner_provider = (os.getenv("PLANNER_PROVIDER") or default_provider).strip().lower()
        gemini_vision_model = (
            os.getenv("GEMINI_VLM_MODEL")
            or os.getenv("VISION_MODEL")
            or "gemini-3.5-flash-lite"
        ).strip()
        gemini_planner_model = (
            os.getenv("GEMINI_LLM_MODEL")
            or os.getenv("PLANNER_MODEL")
            or "gemini-2.5-flash-lite"
        ).strip()
        openrouter_planner_model = (
            os.getenv("OPENROUTER_LLM_MODEL")
            or os.getenv("PLANNER_MODEL")
            or "nvidia/nemotron-3-ultra-550b-a55b:free"
        ).strip()
        openrouter_vision_model = (
            os.getenv("OPENROUTER_VLM_MODEL")
            or os.getenv("VISION_MODEL")
            or "nvidia/nemotron-3.5-super-vl:free"
        ).strip()
        # Google retired Gemini 2.5 Flash for this account; OpenRouter also no
        # longer serves its alias. Migrate only the retired default explicitly.
        if gemini_vision_model == "gemini-2.5-flash":
            gemini_vision_model = "gemini-3.5-flash-lite"
        if openrouter_vision_model in {
            "gemini-2.5-flash",
            "google/gemini-2.5-flash",
            "google/gemini-3.5-flash-lite",
        }:
            openrouter_vision_model = "nvidia/nemotron-3.5-super-vl:free"
        if openrouter_planner_model in {
            "gemini-2.5-flash",
            "google/gemini-2.5-flash",
            "google/gemini-3.5-flash-lite",
        }:
            openrouter_planner_model = "nvidia/nemotron-3-ultra-550b-a55b:free"
        vision_model = (
            openrouter_vision_model if vision_provider == "openrouter" else gemini_vision_model
        )
        planner_model = (
            openrouter_planner_model if planner_provider == "openrouter" else gemini_planner_model
        )
        primary_providers = {vision_provider, planner_provider} - {""}
        fallback_provider = ""
        if len(primary_providers) == 1:
            primary = next(iter(primary_providers))
            if primary == "gemini" and openrouter_key:
                fallback_provider = "openrouter"
            elif primary == "openrouter" and gemini_key:
                fallback_provider = "gemini"
        fallback_vision_model = (
            openrouter_vision_model
            if fallback_provider == "openrouter"
            else gemini_vision_model
        )
        fallback_planner_model = (
            openrouter_planner_model
            if fallback_provider == "openrouter"
            else gemini_planner_model
        )

        cache_root = Path(
            os.getenv("OPENCODE_CACHE_DIR")
            or (root / "code" / ".cache" / "opencode")
        )
        if not cache_root.is_absolute():
            cache_root = root / cache_root

        return cls(
            root=root,
            gemini_api_key=gemini_key,
            openrouter_api_key=openrouter_key,
            vision_provider=vision_provider,
            vision_model=vision_model,
            planner_provider=planner_provider,
            planner_model=planner_model,
            fallback_provider=fallback_provider,
            fallback_vision_model=fallback_vision_model,
            fallback_planner_model=fallback_planner_model,
            gemini_base_url=(
                os.getenv("GEMINI_API_BASE")
                or "https://generativelanguage.googleapis.com/v1beta"
            ).rstrip("/"),
            openrouter_base_url=(
                os.getenv("OPENROUTER_API_BASE")
                or "https://openrouter.ai/api/v1"
            ).rstrip("/"),
            rpm=_env_int("OPENCODE_LLM_RPM", 8, minimum=1),
            timeout_seconds=_env_int("OPENCODE_LLM_TIMEOUT_SECONDS", 300, minimum=10),
            max_output_tokens=_env_int(
                "OPENCODE_LLM_MAX_OUTPUT_TOKENS", 8192, minimum=256
            ),
            vision_cache=cache_root / "vision.json",
            checkpoint_dir=cache_root / "checkpoints",
        )

    def require_provider(self, provider: str) -> str:
        if provider == "gemini" and not self.gemini_api_key:
            raise RuntimeError(
                "GEMINI_API_KEY is required for Gemini calls. Add it to a local .env."
            )
        if provider == "openrouter" and not self.openrouter_api_key:
            raise RuntimeError(
                "OPENROUTER_API_KEY is required for OpenRouter calls. Add it to a local .env."
            )
        if provider not in {"gemini", "openrouter"}:
            raise RuntimeError(
                "No model provider configured. Set GEMINI_API_KEY or OPENROUTER_API_KEY."
            )
        return provider
