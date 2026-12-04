"""Request retention and deletion (docs: enterprise/data-retention, api-reference/headers)."""

from __future__ import annotations

import httpx
import pytest
import respx

from higgsfield_mcp.auth.api_key import ApiKeyAuth
from higgsfield_mcp.backends.official import BASE_URL, OfficialBackend
from higgsfield_mcp.errors import (
    InsufficientCreditsError,
    ModelUnavailableError,
    RequestConflictError,
    classify_http,
)
from higgsfield_mcp.tools import (
    BackendPool,
    delete_request,
    generate_batch,
    generate_image,
    generate_video,
    get_status,
)


@pytest.fixture
def pool() -> BackendPool:
    p = BackendPool()
    p._official = OfficialBackend(auth=ApiKeyAuth(api_key="k", secret="s"))
    return p


@pytest.mark.asyncio
async def test_expires_after_sent_as_header(pool: BackendPool) -> None:
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post("/higgsfield-ai/soul/v2/standard").mock(
            return_value=httpx.Response(200, json={"request_id": "r", "expires_after": 3600})
        )
        await generate_image(
            pool, model_id="higgsfield-ai/soul/v2/standard", prompt="p", expires_after=3600
        )
    assert route.calls.last.request.headers["Hf-Expires-After"] == "3600"
    await pool.aclose()


@pytest.mark.asyncio
async def test_no_expires_after_means_no_header(pool: BackendPool) -> None:
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post("/higgsfield-ai/soul/v2/standard").mock(
            return_value=httpx.Response(200, json={"request_id": "r"})
        )
        await generate_image(pool, model_id="higgsfield-ai/soul/v2/standard", prompt="p")
    assert "Hf-Expires-After" not in route.calls.last.request.headers
    await pool.aclose()


@pytest.mark.asyncio
async def test_expires_after_retries_keep_header_and_key(pool: BackendPool) -> None:
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post("/bytedance/seedance-2.5/text-to-video").mock(
            side_effect=[
                httpx.Response(500, json={"detail": "boom"}),
                httpx.Response(200, json={"request_id": "r"}),
            ]
        )
        await generate_video(
            pool,
            model_id="bytedance/seedance-2.5/text-to-video",
            prompt="p",
            expires_after=7200,
        )
    first, second = (c.request.headers for c in route.calls)
    assert first["Hf-Expires-After"] == second["Hf-Expires-After"] == "7200"
    assert first["Idempotency-Key"] == second["Idempotency-Key"]
    await pool.aclose()


@pytest.mark.asyncio
async def test_expires_after_below_floor_rejected(pool: BackendPool) -> None:
    with pytest.raises(ValueError, match="3600"):
        await generate_image(
            pool, model_id="higgsfield-ai/soul/v2/standard", prompt="p", expires_after=60
        )


@pytest.mark.asyncio
async def test_expires_after_rejected_for_web_models(pool: BackendPool) -> None:
    with pytest.raises(ValueError, match="official"):
        await generate_video(pool, model_id="sora2-video", prompt="p", expires_after=3600)


@pytest.mark.asyncio
async def test_batch_forwards_expires_after(pool: BackendPool) -> None:
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post("/higgsfield-ai/soul/v2/standard").mock(
            return_value=httpx.Response(200, json={"request_id": "r"})
        )
        out = await generate_batch(
            pool,
            [{"model_id": "higgsfield-ai/soul/v2/standard", "prompt": "p", "expires_after": 3600}],
        )
    assert out["results"][0]["ok"] is True
    assert route.calls.last.request.headers["Hf-Expires-After"] == "3600"
    await pool.aclose()


@pytest.mark.asyncio
async def test_status_surfaces_expires_at(pool: BackendPool) -> None:
    body = {
        "status": "completed",
        "request_id": "r",
        "expires_at": "2026-10-31T12:05:12.481Z",
        "images": [{"url": "https://cdn/1.jpg"}],
    }
    with respx.mock(base_url=BASE_URL) as mock:
        mock.get("/requests/r/status").mock(return_value=httpx.Response(200, json=body))
        out = await get_status(pool, "official:r")
    assert out["expires_at"] == "2026-10-31T12:05:12.481Z"
    await pool.aclose()


@pytest.mark.asyncio
async def test_delete_request(pool: BackendPool) -> None:
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.delete("/requests/r").mock(
            return_value=httpx.Response(200, json={"request_id": "r", "status": "deleted"})
        )
        out = await delete_request(pool, "official:r")
    assert route.called
    assert out["deleted"] is True
    assert out["raw"] == {"request_id": "r", "status": "deleted"}
    await pool.aclose()


@pytest.mark.asyncio
async def test_delete_running_request_is_conflict(pool: BackendPool) -> None:
    with respx.mock(base_url=BASE_URL) as mock:
        mock.delete("/requests/r").mock(
            return_value=httpx.Response(409, json={"detail": "Request is still in progress"})
        )
        with pytest.raises(RequestConflictError):
            await delete_request(pool, "official:r")
    await pool.aclose()


@pytest.mark.asyncio
async def test_delete_request_rejects_web_handle(pool: BackendPool) -> None:
    with pytest.raises(ValueError, match="official"):
        await delete_request(pool, "web:abc")


def test_403_insufficient_balance_is_credits_error() -> None:
    err = classify_http(403, body='{"detail":"Insufficient balance"}')
    assert isinstance(err, InsufficientCreditsError)


@pytest.mark.parametrize("code", [423, 503])
def test_model_unavailable(code: int) -> None:
    assert isinstance(classify_http(code, body="{}"), ModelUnavailableError)


def test_correlation_id_in_error_message() -> None:
    err = classify_http(404, body='{"detail":"Not found"}', headers={"X-Correlation-ID": "c-42"})
    assert "c-42" in str(err)
