from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from pydantic import ValidationError

from code.generation.llm import LLMClient, ModelError
from code.generation.schemas import VisionAnalysis, json_schema
from code.models import Ad

VISION_PROMPT_VERSION = "vision-v3"
VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v", ".webm")
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".gif")

SYSTEM = """You inspect advertising media for a campaign-planning agent.
Report only what is visible or audible in the supplied file. Never infer performance,
audience response, or facts that are not present in the media. Keep measured data out
of the description. On-screen text must be quoted exactly. Timestamps count from the
start of the video and use mm:ss. If the file is an image, return an empty moments list.
Do not mention local file paths, API details, or the analysis process. Return JSON only.
"""


@dataclass
class VisionResult:
    analysis: Optional[dict]
    error: Optional[str] = None
    cached: bool = False
    provider: Optional[str] = None
    model: Optional[str] = None


class VisionAnalyzer:
    def __init__(self, client: LLMClient, dataset_root: Path, cache_path: Path):
        self.client = client
        self.dataset_root = Path(dataset_root)
        self.cache_path = Path(cache_path)
        self.cache = self._read_cache()

    def _read_cache(self) -> dict[str, dict]:
        if not self.cache_path.is_file():
            return {}
        try:
            payload = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def _write_cache(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.cache_path.with_suffix(".tmp")
        temp.write_text(
            json.dumps(self.cache, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temp.replace(self.cache_path)

    def analyze(self, ad: Ad) -> VisionResult:
        raw_paths = (ad.media_path or "").strip()
        if not raw_paths:
            return VisionResult(None)
        relatives = [part.strip() for part in raw_paths.replace("|", "\n").splitlines() if part.strip()]
        paths: list[Path] = []
        for relative in relatives:
            path = (self.dataset_root / relative).resolve()
            try:
                path.relative_to(self.dataset_root.resolve())
            except ValueError:
                return VisionResult(None, f"media path escapes dataset for {ad.ad_id}")
            if not path.is_file():
                return VisionResult(None, f"media file missing for {ad.ad_id}: {relative}")
            if path.suffix.lower() not in VIDEO_SUFFIXES and path.suffix.lower() not in IMAGE_SUFFIXES:
                return VisionResult(None, f"unsupported media type for {ad.ad_id}: {path.suffix.lower()}")
            paths.append(path)

        digests = [_sha256(path) for path in paths]
        cache_keys = [f"{ad.ad_id}:{digest}" for digest in digests]
        entries = [self.cache.get(key) for key in cache_keys]
        legacy_single_asset = (
            len(paths) == 1
            and isinstance(entries[0], dict)
            and entries[0].get("prompt_version") in {"vision-v1", "vision-v2"}
            and entries[0].get("model") in {"gemini-3.5-flash-lite", "google/gemini-3.5-flash-lite"}
        )
        if entries and all(
            isinstance(entry, dict)
            and (
                (
                    entry.get("prompt_version") in {VISION_PROMPT_VERSION, "vision-v2"}
                    and entry.get("asset_hashes") == digests
                )
                or legacy_single_asset
            )
            and isinstance(entry.get("analysis"), dict)
            for entry in entries
        ):
            try:
                validated = VisionAnalysis.model_validate(entries[0]["analysis"])
                return VisionResult(
                    validated.model_dump(exclude_none=True),
                    cached=True,
                    provider=entries[0].get("provider"),
                    model=entries[0].get("model"),
                )
            except ValidationError:
                pass

        kinds = {
            "video" if path.suffix.lower() in VIDEO_SUFFIXES else "image"
            for path in paths
        }
        media_kind = next(iter(kinds)) if len(kinds) == 1 else "mixed image/video"
        input_paths: list[Path] = []
        asset_descriptions: list[str] = []
        temp_dir = None
        try:
            for path in paths:
                if path.suffix.lower() in VIDEO_SUFFIXES:
                    if temp_dir is None:
                        temp_dir = tempfile.TemporaryDirectory(prefix="orchestrate-vlm-")
                    frames, timestamps = _extract_video_frames(
                        path,
                        Path(temp_dir.name),
                        f"{ad.ad_id}-{len(input_paths)}",
                    )
                    input_paths.extend(frames)
                    asset_descriptions.append(
                        f"video {path.name}: sampled frames at {', '.join(timestamps)}"
                    )
                else:
                    input_paths.append(path)
                    asset_descriptions.append(
                        f"image {path.name} ({path.stat().st_size} bytes)"
                    )
            prompt = self._prompt(ad, media_kind, asset_descriptions)
            response = self.client.generate_json(
                prompt=prompt,
                schema=json_schema(VisionAnalysis),
                schema_name="ad_media_analysis",
                system=SYSTEM,
                purpose="vision",
                media_paths=input_paths,
            )
            validated = VisionAnalysis.model_validate(response.data)
        except (ModelError, ValidationError, OSError, subprocess.SubprocessError) as exc:
            return VisionResult(None, f"vision failed for {ad.ad_id}: {exc}")
        finally:
            if temp_dir is not None:
                temp_dir.cleanup()

        analysis = validated.model_dump(exclude_none=True)
        if str(self.dataset_root).lower() in json.dumps(analysis).lower():
            return VisionResult(None, f"vision output leaked a local path for {ad.ad_id}")
        for relative, digest, cache_key in zip(relatives, digests, cache_keys):
            self.cache[cache_key] = {
                "ad_id": ad.ad_id,
                "media_path": relative,
                "sha256": digest,
                "asset_hashes": digests,
                "prompt_version": VISION_PROMPT_VERSION,
                "provider": response.usage.provider,
                "model": response.usage.model,
                "analysis": analysis,
            }
        self._write_cache()
        return VisionResult(
            analysis,
            provider=response.usage.provider,
            model=response.usage.model,
        )

    def _prompt(self, ad: Ad, media_kind: str, assets: list[str]) -> str:
        copy = (ad.ad_copy or "").strip()
        cta = (ad.cta or "").strip()
        asset_list = "\n".join(f"- asset {index}: {description}" for index, description in enumerate(assets, start=1))
        return f"""Inspect all supplied {media_kind} asset(s) as the creative set for this ad.
Assets in this request:
{asset_list}

Ad ID: {ad.ad_id}
Ad copy supplied in the catalog: {copy or "[none]"}
Catalog CTA: {cta or "[none]"}

Return one JSON object matching the schema:
- summary: one factual sentence.
- opening: what a viewer sees and hears in the first seconds.
- visuals: concrete people, products, objects, setting, and actions.
- on_screen_text: every distinct line of visible text, quoted exactly; use [] if none.
- audio: describe speech, music, or sound only if supplied in the media input; for sampled
  video frames, state that audio was not inspected.
- cta: how the call to action is presented, including the exact wording when visible.
- moments: for video, 2-6 timestamped windows (mm:ss start/end) that matter for an opening
  or edit decision. For sampled videos, use only timestamps shown above. Use [] for images.
- test_opportunity: one concrete element an editor could move, replace, or foreground.

Do not describe anything that is not in the file. Do not claim performance effects.
"""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_video_frames(path: Path, target_dir: Path, stem: str) -> tuple[list[Path], list[str]]:
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise ModelError("ffmpeg and ffprobe are required to sample video frames for free VLM input")
    probe = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    try:
        duration = float(probe.stdout.strip())
    except ValueError as exc:
        raise ModelError(f"could not read video duration for {path.name}") from exc
    if duration <= 0:
        raise ModelError(f"video has no positive duration: {path.name}")
    seconds = sorted({round(duration * fraction, 2) for fraction in (0.0, 0.25, 0.5, 0.75, 0.95)})
    frames: list[Path] = []
    timestamps: list[str] = []
    for index, second in enumerate(seconds):
        output = target_dir / f"{stem}-{index}.jpg"
        subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                str(second),
                "-i",
                str(path),
                "-frames:v",
                "1",
                "-vf",
                "scale=1280:-2",
                "-q:v",
                "4",
                "-y",
                str(output),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
        if not output.is_file() or output.stat().st_size == 0:
            continue
        frames.append(output)
        whole = int(second)
        timestamps.append(f"{whole // 60:02d}:{whole % 60:02d}")
    if not frames:
        raise ModelError(f"no sample frames could be extracted from {path.name}")
    return frames, timestamps
