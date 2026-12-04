"""Mocked HTTP tests for the fliq backend (https://letsfliq.com/docs)."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from genmedia_mcp.auth.api_key import MissingCredentialsError
from genmedia_mcp.auth.fliq import load_fliq_key
from genmedia_mcp.backends.base import BackendError
from genmedia_mcp.backends.fliq import BASE_URL, FliqBackend, seedream_size
from genmedia_mcp.errors import InsufficientCreditsError
from genmedia_mcp.models import REGISTRY
from genmedia_mcp.tools import (
    BackendPool,
    cancel_job,
    delete_request,
    generate_image,
    generate_video,
    get_status,
)

TASKS = "/api/v3/contents/generations/tasks"


@pytest.fixture
def pool() -> BackendPool:
    p = BackendPool()
    p._fliq = FliqBackend(api_key="sk-fliq-test")
    return p


def _body(route: respx.Route, i: int = -1) -> dict:
    return json.loads(route.calls[i].request.content)


def test_registry_entries() -> None:
    fliq = REGISTRY.list(backend="fliq")
    assert len(fliq) == 24
    for spec in fliq:
        assert spec.id.startswith("fliq/")
        assert spec.endpoint and "://" not in spec.endpoint
        assert spec.protocol in {"ark-video", "ark-image", "v1-video", "v1-image"}
        assert spec.protocol.endswith(spec.kind)
        assert "docs: https://letsfliq.com/models/" in spec.notes


def test_missing_key_links_signup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FLIQ_API_KEY", raising=False)
    with pytest.raises(MissingCredentialsError, match=r"letsfliq\.com/signup"):
        load_fliq_key()


@pytest.mark.asyncio
async def test_seedance_task_body(pool: BackendPool) -> None:
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post(TASKS).mock(return_value=httpx.Response(200, json={"id": "task_1"}))
        out = await generate_video(
            pool,
            model_id="fliq/seedance-2.5-draft",
            prompt="a match strikes",
            image_url="https://x/first.png",
            end_image_url="https://x/last.png",
            duration=5,
            resolution="480p",
            sound=False,
            webhook_url="https://example.com/hook",
        )
    assert out["job_handle"] == "fliq:ark:task_1"
    req = route.calls.last.request
    assert req.headers["Authorization"] == "Bearer sk-fliq-test"
    assert req.headers["Idempotency-Key"]
    body = _body(route)
    assert body["model"] == "dreamina-seedance-2-5-260628"
    assert body["draft"] is True
    assert body["ratio"] == "adaptive"
    assert body["generate_audio"] is False
    assert body["callback_url"] == "https://example.com/hook"
    assert [c.get("role") for c in body["content"]] == [None, "first_frame", "last_frame"]
    assert body["content"][0] == {"type": "text", "text": "a match strikes"}
    await pool.aclose()


@pytest.mark.asyncio
async def test_seedance_references(pool: BackendPool) -> None:
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post(TASKS).mock(return_value=httpx.Response(200, json={"id": "t"}))
        await generate_video(
            pool,
            model_id="fliq/seedance-2.5",
            prompt="p",
            extra_params={
                "image_urls": ["https://x/a.png"],
                "video_urls": ["https://x/b.mp4"],
                "audio_urls": ["https://x/c.mp3"],
                "aspect_ratio": "9:16",
            },
        )
    body = _body(route)
    assert body["ratio"] == "9:16"
    assert [(c["type"], c.get("role")) for c in body["content"][1:]] == [
        ("image_url", "reference_image"),
        ("video_url", "reference_video"),
        ("audio_url", "reference_audio"),
    ]
    await pool.aclose()


@pytest.mark.asyncio
async def test_seedance_status_completed(pool: BackendPool) -> None:
    task = {
        "id": "task_1",
        "status": "succeeded",
        "error": None,
        "content": {
            "video_url": "https://files.letsfliq.com/task_1.mp4",
            "last_frame_url": "https://files.letsfliq.com/task_1.jpg",
        },
    }
    with respx.mock(base_url=BASE_URL) as mock:
        mock.get(f"{TASKS}/task_1").mock(return_value=httpx.Response(200, json=task))
        out = await get_status(pool, "fliq:ark:task_1")
    assert out["state"] == "completed"
    assert out["video_url"] == "https://files.letsfliq.com/task_1.mp4"
    assert out["artifacts"] == {"last_frame": ["https://files.letsfliq.com/task_1.jpg"]}
    await pool.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw", "state"),
    [
        ("queued", "queued"),
        ("running", "in_progress"),
        ("expired", "failed"),
        ("cancelled", "cancelled"),
    ],
)
async def test_seedance_states(pool: BackendPool, raw: str, state: str) -> None:
    with respx.mock(base_url=BASE_URL) as mock:
        mock.get(f"{TASKS}/t").mock(
            return_value=httpx.Response(200, json={"id": "t", "status": raw})
        )
        out = await get_status(pool, "fliq:ark:t")
    assert out["state"] == state
    await pool.aclose()


@pytest.mark.asyncio
async def test_seedance_cancel_and_delete(pool: BackendPool) -> None:
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.delete(f"{TASKS}/t").mock(return_value=httpx.Response(200))
        await cancel_job(pool, "fliq:ark:t")
        out = await delete_request(pool, "fliq:ark:t")
    assert route.call_count == 2
    assert out["deleted"] is True
    await pool.aclose()


@pytest.mark.asyncio
async def test_veo_v1_body_and_status(pool: BackendPool) -> None:
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post("/v1/videos").mock(
            return_value=httpx.Response(200, json={"id": "vid_1", "status": "queued"})
        )
        out = await generate_video(
            pool,
            model_id="fliq/veo-3.1-generate-001",
            prompt="p",
            image_url="https://x/first.png",
            duration=8,
            sound=True,
            seed=7,
            extra_params={"negative_prompt": "blur"},
        )
        mock.get("/v1/videos/vid_1").mock(
            return_value=httpx.Response(
                200, json={"id": "vid_1", "status": "completed", "url": "https://x/v.mp4"}
            )
        )
        status = await get_status(pool, out["job_handle"])
    assert out["job_handle"] == "fliq:v1:vid_1"
    assert _body(route) == {
        "sampleCount": 1,
        "model": "veo-3.1-generate-001",
        "prompt": "p",
        "input_reference": "https://x/first.png",
        "seconds": 8,
        "audio": True,
        "seed": 7,
        "negative_prompt": "blur",
    }
    assert status["state"] == "completed"
    assert status["video_url"] == "https://x/v.mp4"
    await pool.aclose()


@pytest.mark.asyncio
async def test_v1_video_rejects_webhook_and_cancel(pool: BackendPool) -> None:
    with pytest.raises(ValueError, match="Webhooks"):
        await generate_video(
            pool, model_id="fliq/kling-4.0", prompt="p", webhook_url="https://example.com/h"
        )
    with pytest.raises(BackendError, match="Seedance"):
        await cancel_job(pool, "fliq:v1:vid_1")
    await pool.aclose()


@pytest.mark.asyncio
async def test_seedream_size_from_ratio_and_batch(pool: BackendPool) -> None:
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post("/api/v3/images/generations").mock(
            side_effect=[
                httpx.Response(200, json={"data": [{"url": "https://x/1.jpg"}]}),
                httpx.Response(200, json={"data": [{"url": "https://x/2.jpg"}]}),
            ]
        )
        out = await generate_image(
            pool,
            model_id="fliq/seedream-5.5",
            prompt="silk",
            aspect_ratio="16:9",
            resolution="2K",
            image_url="https://x/ref.png",
            batch_size=2,
        )
        status = await get_status(pool, out["job_handle"])
    assert route.call_count == 2
    assert _body(route) == {
        "model": "dola-seedream-5-5-261028",
        "prompt": "silk",
        "size": "2816x1584",
        "image": "https://x/ref.png",
    }
    assert status["state"] == "completed"
    assert sorted(status["images"]) == ["https://x/1.jpg", "https://x/2.jpg"]
    await pool.aclose()


@pytest.mark.asyncio
async def test_gpt_image_transparent_forces_png(pool: BackendPool) -> None:
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post("/v1/images/generations").mock(
            return_value=httpx.Response(200, json={"data": [{"url": "https://x/1.png"}]})
        )
        await generate_image(
            pool,
            model_id="fliq/gpt-image-2.6-sunburst",
            prompt="logo",
            quality="high",
            extra_params={"background": "transparent", "size": "1024x1024"},
        )
    assert _body(route) == {
        "model": "gpt-image-2.6-sunburst",
        "prompt": "logo",
        "quality": "high",
        "background": "transparent",
        "size": "1024x1024",
        "n": 1,
        "output_format": "png",
    }
    await pool.aclose()


@pytest.mark.asyncio
async def test_overdue_is_insufficient_credits(pool: BackendPool) -> None:
    err = {"error": {"code": "AccountOverdueError", "message": "Top up", "type": "Forbidden"}}
    with respx.mock(base_url=BASE_URL) as mock:
        mock.post("/v1/images/generations").mock(return_value=httpx.Response(403, json=err))
        with pytest.raises(InsufficientCreditsError, match=r"letsfliq\.com"):
            await generate_image(pool, model_id="fliq/gemini-3-pro-image", prompt="p")
    await pool.aclose()


@pytest.mark.asyncio
async def test_fliq_rejects_expires_after(pool: BackendPool) -> None:
    with pytest.raises(ValueError, match="official"):
        await generate_image(pool, model_id="fliq/seedream-5.5", prompt="p", expires_after=3600)


def test_seedream_size_rules() -> None:
    assert seedream_size("dola-seedream-5-5-261028", "2K", "1:1") == "2048x2048"
    assert seedream_size("dola-seedream-5-5-261028", "2K", None) == "2K"
    assert seedream_size("dola-seedream-5-5-261028", "2K", "Auto") == "2K"
    assert seedream_size("dola-seedream-5-5-261028", "1024x768", "16:9") == "1024x768"
    assert seedream_size("unknown", "2K", "16:9") == "2736x1536"
