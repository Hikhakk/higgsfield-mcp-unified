"""fliq backend driver: ``api.letsfliq.com`` (https://letsfliq.com/docs).

Two request surfaces, picked per model by ``ModelSpec.protocol``:

* ``ark-*`` (Seedance, Seedream): BytePlus ModelArk-compatible ``/api/v3``.
  ``POST /api/v3/contents/generations/tasks`` creates a video task (async);
  ``GET``/``DELETE`` ``/api/v3/contents/generations/tasks/{id}`` polls / cancels or deletes it.
  ``POST /api/v3/images/generations`` answers with the images (sync).
* ``v1-*`` (Veo, Kling, Gemini, GPT Image): ``POST /v1/videos`` + ``GET /v1/videos/{id}``
  (async) and ``POST /v1/images/generations`` (sync).

Image calls finish inside ``submit``; the result is kept in memory so ``status`` on the
returned handle answers immediately. Handles encode the surface: ``ark:<task id>``,
``v1:<video id>`` or ``img:<local id>``.
"""

from __future__ import annotations

import asyncio
import math
import uuid
from typing import Any, cast

import httpx

from genmedia_mcp.auth.fliq import FLIQ_CONSOLE_URL, load_fliq_key
from genmedia_mcp.errors import InsufficientCreditsError, NetworkError, SchemaError, classify_http
from genmedia_mcp.models import Backend as BackendName
from genmedia_mcp.models import ModelSpec
from genmedia_mcp.reliability import (
    RETRYABLE_STATUS,
    CircuitBreaker,
    new_idempotency_key,
    retrying_request,
)

from .base import BackendError, JobHandle, JobState, JobStatus

BASE_URL = "https://api.letsfliq.com"
_ARK_TASKS = "/api/v3/contents/generations/tasks"
_SUBMIT_RETRY_STATUS = RETRYABLE_STATUS | {500}

_STATE_MAP: dict[str, JobState] = {
    "queued": "queued",
    "running": "in_progress",
    "in_progress": "in_progress",
    "succeeded": "completed",
    "completed": "completed",
    "failed": "failed",
    "expired": "failed",
    "cancelled": "cancelled",
    "canceled": "cancelled",
}

_SIDE = {"0.5K": 512, "1K": 1024, "1.5K": 1536, "2K": 2048, "3K": 3072, "4K": 4096}

SEEDREAM_SIZES: dict[str, dict[str, dict[str, str]]] = {
    "dola-seedream-5-0-flash-260915": {
        "1.5K": {
            "16:9": "2048x1152",
            "1:1": "1536x1536",
            "21:9": "2352x1008",
            "2:3": "1248x1872",
            "3:2": "1872x1248",
            "3:4": "1344x1792",
            "4:3": "1792x1344",
            "9:16": "1152x2048",
        },
        "2K": {
            "16:9": "2816x1584",
            "1:1": "2048x2048",
            "21:9": "3136x1344",
            "2:3": "1664x2496",
            "3:2": "2496x1664",
            "3:4": "1776x2368",
            "4:3": "2368x1776",
            "9:16": "1584x2816",
        },
    },
    "dola-seedream-5-0-pro-260628": {
        "1.5K": {
            "16:9": "2048x1152",
            "1:1": "1536x1536",
            "21:9": "2352x1008",
            "2:3": "1248x1872",
            "3:2": "1872x1248",
            "3:4": "1344x1792",
            "4:3": "1792x1344",
            "9:16": "1152x2048",
        },
        "2K": {
            "16:9": "2816x1584",
            "1:1": "2048x2048",
            "21:9": "3136x1344",
            "2:3": "1664x2496",
            "3:2": "2496x1664",
            "3:4": "1776x2368",
            "4:3": "2368x1776",
            "9:16": "1584x2816",
        },
    },
    "dola-seedream-5-5-261028": {
        "1.5K": {
            "16:9": "2048x1152",
            "1:1": "1536x1536",
            "21:9": "2352x1008",
            "2:3": "1248x1872",
            "3:2": "1872x1248",
            "3:4": "1344x1792",
            "4:3": "1792x1344",
            "9:16": "1152x2048",
        },
        "2K": {
            "16:9": "2816x1584",
            "1:1": "2048x2048",
            "21:9": "3136x1344",
            "2:3": "1664x2496",
            "3:2": "2496x1664",
            "3:4": "1776x2368",
            "4:3": "2368x1776",
            "9:16": "1584x2816",
        },
    },
    "seedream-5-0-260128": {
        "2K": {
            "16:9": "2848x1600",
            "1:1": "2048x2048",
            "21:9": "3136x1344",
            "2:3": "1664x2496",
            "3:2": "2496x1664",
            "3:4": "1728x2304",
            "4:3": "2304x1728",
            "9:16": "1600x2848",
        },
        "4K": {
            "16:9": "5504x3040",
            "1:1": "4096x4096",
            "21:9": "6240x2656",
            "2:3": "3328x4992",
            "3:2": "4992x3328",
            "3:4": "3520x4704",
            "4:3": "4704x3520",
            "9:16": "3040x5504",
        },
    },
}


def seedream_size(endpoint: str, size: str, aspect_ratio: str | None) -> str:
    """Resolve a Seedream size preset + ratio to fliq's WIDTHxHEIGHT, as the playground does."""
    if not aspect_ratio or aspect_ratio == "Auto" or "x" in size:
        return size
    exact = SEEDREAM_SIZES.get(endpoint, {}).get(size, {}).get(aspect_ratio)
    if exact:
        return exact
    side = _SIDE.get(size)
    if side is None:
        return size
    w, h = (float(x) for x in aspect_ratio.split(":"))
    d = math.sqrt(side * side / (w * h))
    return f"{16 * round(w * d / 16)}x{16 * round(h * d / 16)}"


def _ark_video_body(model: ModelSpec, params: dict[str, Any]) -> dict[str, Any]:
    content: list[dict[str, Any]] = []
    if params.get("prompt"):
        content.append({"type": "text", "text": params["prompt"]})
    if params.get("image_url"):
        content.append(
            {"type": "image_url", "image_url": {"url": params["image_url"]}, "role": "first_frame"}
        )
    if params.get("end_image_url"):
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": params["end_image_url"]},
                "role": "last_frame",
            }
        )
    for url in params.get("image_urls") or []:
        content.append({"type": "image_url", "image_url": {"url": url}, "role": "reference_image"})
    for url in params.get("video_urls") or []:
        content.append({"type": "video_url", "video_url": {"url": url}, "role": "reference_video"})
    for url in params.get("audio_urls") or []:
        content.append({"type": "audio_url", "audio_url": {"url": url}, "role": "reference_audio"})
    body: dict[str, Any] = {"model": model.endpoint, "content": content}
    frames = bool(params.get("image_url") or params.get("end_image_url"))
    ratio = params.get("aspect_ratio") or ("adaptive" if frames else None)
    for key, value in (
        ("resolution", params.get("resolution")),
        ("ratio", ratio),
        ("duration", params.get("duration")),
        ("generate_audio", params.get("sound")),
        ("output_format", params.get("output_format")),
        ("watermark", params.get("watermark")),
        ("return_last_frame", params.get("return_last_frame")),
    ):
        if value is not None:
            body[key] = value
    return body | dict(model.fixed_params)


def _ark_image_body(model: ModelSpec, params: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {"model": model.endpoint, "prompt": params.get("prompt")}
    size = params.get("size") or params.get("resolution")
    if size or params.get("aspect_ratio"):
        body["size"] = seedream_size(model.endpoint, str(size or "2K"), params.get("aspect_ratio"))
    images = [
        *([params["image_url"]] if params.get("image_url") else []),
        *(params.get("image_urls") or []),
    ]
    if images:
        body["image"] = images[0] if len(images) == 1 else images
    return body | dict(model.fixed_params)


_V1_RENAMES = {
    "image_url": "input_reference",
    "end_image_url": "last_frame",
    "image_urls": "reference_images",
    "video_urls": "reference_videos",
    "duration": "seconds",
    "sound": "audio",
}


def _v1_body(model: ModelSpec, params: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {**dict(model.fixed_params), "model": model.endpoint}
    for key, value in params.items():
        if key == "batch_size" or value is None:
            continue
        body[_V1_RENAMES.get(key, key)] = value
    if model.kind == "image":
        if "batch_size" in model.supports:
            body["n"] = 1
        if body.get("background") == "transparent" and "output_format" not in body:
            body["output_format"] = "png"
    return body


def _image_urls(body: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for item in body.get("data") or []:
        if isinstance(item, dict) and isinstance(item.get("url"), str):
            out.append(item["url"])
    return out


def _error_text(body: dict[str, Any]) -> str | None:
    err = body.get("error")
    if isinstance(err, dict):
        return str(err.get("message") or err.get("code") or err)
    return str(err) if err else None


class FliqBackend:
    name: BackendName = "fliq"

    def __init__(self, *, api_key: str | None = None, base_url: str = BASE_URL) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={
                "Authorization": f"Bearer {api_key or load_fliq_key()}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            timeout=httpx.Timeout(180.0, connect=10.0),  # image calls answer when done
        )
        self._breaker = CircuitBreaker()
        self._images: dict[str, JobStatus] = {}

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _call(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        idempotent_submit: bool = False,
    ) -> httpx.Response:
        self._breaker.check()
        headers = {"Idempotency-Key": new_idempotency_key()} if idempotent_submit else None

        async def _send() -> httpx.Response:
            try:
                return await self._client.request(method, path, json=json, headers=headers)
            except httpx.HTTPError as exc:
                raise NetworkError(str(exc)) from exc

        try:
            resp = cast(
                httpx.Response,
                await retrying_request(
                    _send,
                    max_attempts=4 if idempotent_submit else 3,
                    retry_status=_SUBMIT_RETRY_STATUS if idempotent_submit else RETRYABLE_STATUS,
                ),
            )
        except Exception:
            self._breaker.record_failure()
            raise
        if resp.status_code >= 500:
            self._breaker.record_failure()
        else:
            self._breaker.record_success()
        if resp.status_code >= 400:
            raise self._classify(resp)
        return resp

    @staticmethod
    def _classify(resp: httpx.Response) -> BackendError:
        code = ""
        try:
            err = resp.json().get("error")
            if isinstance(err, dict):
                code = str(err.get("code") or "")
        except ValueError:
            pass
        if resp.status_code == 403 and code == "AccountOverdueError":
            return InsufficientCreditsError(
                f"fliq balance does not cover this request (HTTP 403). "
                f"Top up at {FLIQ_CONSOLE_URL}. {resp.text[:300]}",
                status_code=403,
                body=resp.text[:500],
            )
        return classify_http(resp.status_code, resp.text, dict(resp.headers))

    @staticmethod
    def _json(resp: httpx.Response) -> dict[str, Any]:
        if not resp.content:
            return {}
        try:
            data = resp.json()
        except ValueError as exc:
            raise BackendError(f"Invalid JSON response: {resp.text[:200]}") from exc
        return data if isinstance(data, dict) else {"data": data}

    async def submit(
        self,
        model: ModelSpec,
        params: dict[str, Any],
        *,
        webhook_url: str | None = None,
        expires_after: int | None = None,
    ) -> JobHandle:
        if model.backend != "fliq":
            raise BackendError(f"FliqBackend cannot submit {model.backend} model {model.id!r}")
        if expires_after is not None:
            raise BackendError("expires_after is only supported on Higgsfield official models")
        if webhook_url and model.protocol != "ark-video":
            raise BackendError(f"Webhooks are not supported on {model.id!r}")
        if model.protocol == "ark-video":
            body = _ark_video_body(model, params)
            if webhook_url:
                body["callback_url"] = webhook_url
            return self._handle("ark", await self._create(_ARK_TASKS, body))
        if model.protocol == "v1-video":
            return self._handle("v1", await self._create("/v1/videos", _v1_body(model, params)))
        if model.protocol in ("ark-image", "v1-image"):
            return await self._generate_images(model, params)
        raise BackendError(f"Unknown fliq protocol {model.protocol!r} for {model.id!r}")

    async def _create(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._json(await self._call("POST", path, json=body, idempotent_submit=True))

    @staticmethod
    def _handle(surface: str, created: dict[str, Any]) -> JobHandle:
        task_id = created.get("id") or created.get("task_id")
        if not task_id:
            raise SchemaError(f"fliq create response missing id: {created!r}")
        return JobHandle(backend="fliq", request_id=f"{surface}:{task_id}")

    async def _generate_images(self, model: ModelSpec, params: dict[str, Any]) -> JobHandle:
        if model.protocol == "ark-image":
            path, body = "/api/v3/images/generations", _ark_image_body(model, params)
        else:
            path, body = "/v1/images/generations", _v1_body(model, params)
        count = max(1, int(params.get("batch_size") or 1))  # fliq makes one image per request
        results = await asyncio.gather(
            *[self._create(path, body) for _ in range(count)], return_exceptions=True
        )
        images = [url for r in results if isinstance(r, dict) for url in _image_urls(r)]
        failures = [r for r in results if isinstance(r, BaseException)]
        if failures and not images:
            raise failures[0]
        errors = [str(f) for f in failures] + [
            e for r in results if isinstance(r, dict) and (e := _error_text(r))
        ]
        local_id = uuid.uuid4().hex
        self._images[local_id] = JobStatus(
            state="completed" if images else "failed",
            images=tuple(images),
            error="; ".join(errors) or (None if images else "fliq returned no images"),
            raw={"responses": [r for r in results if isinstance(r, dict)]},
        )
        return JobHandle(backend="fliq", request_id=f"img:{local_id}")

    @staticmethod
    def _split(handle: JobHandle) -> tuple[str, str]:
        surface, _, task_id = handle.request_id.partition(":")
        if surface not in ("ark", "v1", "img") or not task_id:
            raise ValueError(f"Invalid fliq job handle: {handle.serialise()!r}")
        return surface, task_id

    async def status(self, handle: JobHandle) -> JobStatus:
        surface, task_id = self._split(handle)
        if surface == "img":
            try:
                return self._images[task_id]
            except KeyError:
                raise BackendError(
                    "Unknown fliq image result; image results are kept only while the "
                    "server runs. Generate again."
                ) from None
        path = f"{_ARK_TASKS}/{task_id}" if surface == "ark" else f"/v1/videos/{task_id}"
        body = self._json(await self._call("GET", path))
        raw_state = str(body.get("status", "")).lower()
        state = _STATE_MAP.get(raw_state, "in_progress")
        raw_content = body.get("content")
        content: dict[str, Any] = raw_content if isinstance(raw_content, dict) else {}
        video_url = (
            content.get("video_url")
            or body.get("video_url")
            or (body.get("url") if state == "completed" else None)
        )
        artifacts = (
            {"last_frame": [content["last_frame_url"]]} if content.get("last_frame_url") else {}
        )
        error = _error_text(body) or ("expired before it ran" if raw_state == "expired" else None)
        return JobStatus(
            state=state,
            video_url=video_url,
            artifacts=artifacts,
            error=error,
            raw=body,
        )

    async def cancel(self, handle: JobHandle) -> None:
        surface, task_id = self._split(handle)
        if surface != "ark":
            raise BackendError("Only Seedance tasks can be cancelled on fliq.")
        await self._call("DELETE", f"{_ARK_TASKS}/{task_id}")

    async def delete_request(self, handle: JobHandle) -> dict[str, Any]:
        surface, task_id = self._split(handle)
        if surface != "ark":
            raise BackendError("Only Seedance tasks can be deleted on fliq.")
        return self._json(await self._call("DELETE", f"{_ARK_TASKS}/{task_id}"))

    async def upload(self, data: bytes, mime: str) -> str:
        raise BackendError(
            "fliq has no public upload endpoint; pass a public https URL to the model instead."
        )
