# genmedia-mcp

A local-first [Model Context Protocol](https://modelcontextprotocol.io) server for generative image and video APIs, behind one typed tool surface that any MCP client (Claude Desktop, Claude Code, Cursor, …) can use.
Configure one provider or several; each model lists which one serves it.

- **[Higgsfield](https://higgsfield.ai?fpr=kypros-819e4f) (85 models).** The official API: Seedance 2.5, Kling 3.0 / O3 / Omni, Wan 3, Genjutsu, Cinema Studio 4, Soul, Marketing Studio, Recraft, Ideogram and more, plus Soul character training, cost estimates and preset catalogs.
- **[fliq](https://letsfliq.com) (24 models).** Seedance 2.5 / 2.0, Seedream 5.x, Veo 3.1, Kling 4.0, Gemini image and video, and GPT Image, with one API key.
- **Higgsfield web backend (34 models, opt-in, experimental).** Consumer-app models such as Sora 2, Veo 3 and Nano Banana.

> **Status: alpha.**
> The Higgsfield path follows [docs.higgsfield.ai](https://docs.higgsfield.ai/docs) and has been cross-checked against the [open.higgsfield.ai](https://open.higgsfield.ai/explore) console.
> The fliq path follows [letsfliq.com/docs](https://letsfliq.com/docs) and each model's API tab.
> Neither has been exercised against the live APIs by this project.

## Why this over a hosted MCP

Hosted MCPs such as Higgsfield's `mcp.higgsfield.ai` run on the vendor's servers behind OAuth and cover one vendor.
This one runs **on your machine** with your API keys, and adds:

- **One tool surface across providers.** The same `generate_image` / `generate_video` / `subscribe` calls work for every model; the registry says which provider serves it.
- **The full API catalog, typed.** Every model has its parameters, enums, ranges and defaults, so the model picks valid values before spending credits.
- **Discovery that costs nothing.** `estimate_cost` prices a request, while `recommend_model`, `validate_params` and `preflight_check` work without running a generation.
- **Structured output.** Every tool returns a schema'd result (`outputSchema` + `structuredContent`), not an opaque blob.
- **Built-in reliability.**
  - Every submit carries an idempotency key, so retries (backoff with jitter, plus a circuit breaker) never double-charge.
  - Errors come back as typed cases: auth, out of credits, concurrency limit, bot challenge, network.
- **Webhooks and every output type.** It surfaces images, video, audio and the extra video/3D files (zip, mov, jsx, fbx, ply).

## Install

The package is [`genmedia-mcp`](https://pypi.org/project/genmedia-mcp/) on PyPI, and its command is `genmedia-mcp`.
With [uv](https://docs.astral.sh/uv/) there's nothing to install up front:

```bash
uvx genmedia-mcp     # starts the stdio MCP server
```

Or install it with pip:

```bash
pip install genmedia-mcp
genmedia-mcp
```

To run from source instead:

```bash
git clone https://github.com/Hikhakk/genmedia-mcp
cd genmedia-mcp
uv sync
uv run genmedia-mcp
```

## Configure

Set the keys for the providers you use; models of an unconfigured provider fail with a message saying which key is missing.

**Higgsfield.**
No Higgsfield account yet? [Sign up here](https://higgsfield.ai?fpr=kypros-819e4f) (referral link).
Create an API key at [console.higgsfield.ai](https://console.higgsfield.ai) → **API keys**, then set:

```bash
export HIGGSFIELD_API_KEY=...        # key ID
export HIGGSFIELD_SECRET=...         # key secret
```

**fliq.**
Sign up at [letsfliq.com](https://letsfliq.com/signup) and create a key in the console, then set:

```bash
export FLIQ_API_KEY=sk-fliq-...
```

### Claude Desktop

`~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "genmedia": {
      "command": "uvx",
      "args": ["genmedia-mcp"],
      "env": {
        "HIGGSFIELD_API_KEY": "...",
        "HIGGSFIELD_SECRET": "...",
        "FLIQ_API_KEY": "sk-fliq-..."
      }
    }
  }
}
```

### Claude Code

```bash
claude mcp add genmedia \
  -e HIGGSFIELD_API_KEY=... -e HIGGSFIELD_SECRET=... -e FLIQ_API_KEY=... \
  -- uvx genmedia-mcp
```

Cursor and other stdio clients use the same command; see [`examples/`](examples/).
If you run from source, use `uv run --directory /path/to/genmedia-mcp genmedia-mcp` as the command.

### First run

1. `preflight_check()` confirms that credentials are configured.
2. `estimate_cost("higgsfield-ai/soul/v2/standard", {"prompt": "…"})` prices a Higgsfield request for free.
3. `generate_image(...)` returns a `job_handle`.
   Pass it to `subscribe(job_handle)` to wait for the output URLs.

Outputs are kept for at least 7 days on both providers, so download anything you want to keep.

## Tools

| Tool | What it does |
|---|---|
| `list_models(kind?, backend?, include_unverified?)` | The model registry: each model's `supports` (accepted params) and `constraints` (enums, ranges, defaults, required fields). |
| `recommend_model(intent, kind?, top?)` | Ranks models for a described goal (local, no API call). |
| `validate_params(model_id, params)` | Checks params against a model before submitting. |
| `estimate_cost(model_id, params)` | Prices a Higgsfield request in credits + USD without submitting it. |
| `preflight_check()` | Checks credentials and backend configuration without spending a generation. |
| `generate_image(model_id, prompt?, …, extra_params?, webhook_url?, expires_after?)` | Text-to-image, image editing, Soul character generations, ads and character sheets. |
| `generate_video(model_id, prompt?, image_url?, …, extra_params?, webhook_url?, expires_after?)` | Text-, image-, reference- and video-to-video, edits, extensions and motion transfer. |
| `generate_batch(requests[])` | Submits many image/video jobs concurrently; one failure never sinks the rest. |
| `get_status(job_handle)` / `subscribe(job_handle)` | Polls, or waits (2s → 10s backoff) until done. Returns `images`, `video_url`, `audio_urls`, `artifacts` and `expires_at`. |
| `cancel_job(job_handle)` | Cancels a job that is still queued (refunded). On fliq, Seedance tasks only. |
| `delete_request(job_handle)` | Deletes a finished job's outputs, inputs, prompt and parameters now (Higgsfield official jobs, fliq Seedance tasks). Billing records are kept. |
| `upload_image(path \| data_base64, mime?)` | Uploads a local image, WAV or MP4 to Higgsfield and returns a URL to pass as `image_url` / `audio_url` / `video_url`. fliq has no upload endpoint; pass public URLs. |
| `list_model_presets(model_id, search?, size?, cursor?)` | Genjutsu Restyle styles, Marketing Studio Image presets and AI Influencer appearance options. |
| `create_character(name, image_urls, model_version?)` / `get_character` / `list_characters` / `delete_character` | Trains and manages Soul ID characters (`v1` / `v2` / `cinema`) for use as `soul_id`. |
| `get_balance()` / `list_jobs()` / `list_soul_styles()` / `list_motions()` / `generate_speech_video(...)` | Account and legacy helpers on undocumented `/v1` routes; best-effort. |

Model-specific fields beyond the named arguments go in `extra_params`, for example `image_urls`, `video_url`, `generate_audio`, `negative_prompt`, `preset_id` or `multi_prompt`.
Keys a model doesn't list in `supports` are dropped before the request is sent.

### Webhooks

Pass `webhook_url` (public HTTPS) and the provider POSTs the result to that URL.

- **Higgsfield official models:** sent as the documented `hf_webhook` query parameter.
- **fliq Seedance models:** sent as `callback_url`. fliq POSTs the task body on each status it sees, and always on the final one (retried up to four times over about six minutes).
- Other fliq models don't take webhooks; use `subscribe`.

A Higgsfield receiver should expect:

- **Payload:** `{request_id, status, error, expires_at, payload}`, with the outputs under `payload`.
- **Signatures:** deliveries are signed per [Standard Webhooks](https://www.standardwebhooks.com/) (`webhook-id`, `webhook-timestamp`, `webhook-signature`). Verify the raw body with the `whsec_` secret from Console → **Settings**; the secret is created the first time you reveal it, and deliveries are unsigned until then.
- **Duplicates:** deliveries can repeat, so dedupe by `webhook-id` (or `request_id` + `status` when unsigned).
- **Retries:** network errors and `5xx` responses are retried for up to 2 hours; `4xx` is treated as permanent. Nothing is delivered after the request's data is deleted.

`get_status` is the fallback if a delivery is lost.
See [Webhooks](https://docs.higgsfield.ai/docs/how-to/webhooks).

## Resources & prompts

- **Resources:**
  - `genmedia://models` is the full catalog.
  - `genmedia://models/{kind}` filters it by kind.
  - Clients can read these instead of calling `list_models` repeatedly.
- **Prompts:** `cinematic_shot`, `product_360`, `animate_portrait`, `action_sequence`, `b_roll`.
  These are parameterized scaffolds for the generation tools.

## Models

Run `list_models()` for the live catalog.

**Official API (85, verified).** The registry is generated from each model page on [docs.higgsfield.ai](https://docs.higgsfield.ai/docs/models.md), using its endpoint ID and complete JSON schema.
It's then cross-checked against the [open.higgsfield.ai](https://open.higgsfield.ai/explore) console.
Where the two sources disagree, the model's `constraints` say so.

| | Models |
|---|---|
| **Image** | Soul, Soul V2 (text- and image-to-image), Soul Cinema, AI Influencer, Ads Studio, Marketing Studio Image (2.0, Flare, Sunburst), Grok Image 2, Ideogram 4, Qwen Image 3, Recraft v4.1 (+ Pro, Utility), Z-Image Turbo |
| **Video** | Seedance 2.0 / 2.5, Kling 2.5 Turbo / 2.6 / 3.0 (std, pro, 4K, turbo) / O3 / Omni, Kling Motion Control 2.6 / 3.0, Wan 2.6 / 2.7 / 3.0 / 3.0 Prime, Happy Horse 1.0 / 1.1, Genjutsu (motion transfer, object swap, restyle), Cinema Studio 4.0, MiniMax Hailuo 2.3 / H3, LTX 2.5, PixVerse v6, Grok Video 1.5 |

Availability depends on your account; the console is the source of truth.

**fliq (24, verified against the site catalog).** Model IDs start with `fliq/`.
The registry is generated from the catalog embedded in the [letsfliq.com/models](https://letsfliq.com/models) pages.
Seedance and Seedream go through fliq's BytePlus ModelArk-compatible `/api/v3`; the other vendors go through its `/v1/videos` and `/v1/images/generations`.

| | Models |
|---|---|
| **Image** | Seedream 5.5 / 5.0 Pro / 5.0 Flash / 5.0 Lite, Gemini Nano Banana 2.1 / 3.1 Flash Image / 3.1 Flash Lite Image / 3 Pro Image, GPT Image 2.6 / 2.5 (Sunburst, Flare) |
| **Video** | Seedance 2.5 (+ Draft, Flash), Seedance 2.0 (+ Fast, Mini), Veo 3.1 (+ Fast, Lite), Kling 4.0 (+ Flash), Gemini Omni 1.2 Flash |

fliq image calls answer when the images are ready, so their `job_handle` is already complete; those results live in memory until the server restarts.

**Higgsfield web backend (34, opt-in).** Sora 2, Veo 3 / 3.1, Nano Banana, OpenAI Hazel, Soul v2, Kling, Seedance, Wan, Grok and others, all from the consumer app.
16 of them are marked `inferred`: the slug is real, but the endpoint is a best guess.
They're hidden unless you pass `include_unverified=true`.

## Experimental web backend

Some models only exist in the consumer app at `higgsfield.ai`.
To reach them:

```bash
export HIGGSFIELD_ENABLE_WEB_BACKEND=1
export HIGGSFIELD_CLERK_CLIENT=...   # __client cookie from higgsfield.ai (rotates ~weekly)
# or, for one-shot tests only:
export HIGGSFIELD_JWT=...            # __session cookie (expires in ~1 minute)
```

> **This will break.** `fnf.higgsfield.ai` is the consumer app's private backend, not a public API.
> It was integrated by reverse-engineering.
> Expect the following:
>
> - **Auth churn.** The session JWT lasts about 1 minute and is refreshed from the `__client` cookie.
>   Clerk rotates that cookie roughly every week; when it does, paste a new one.
> - **Bot protection.** Cloudflare fingerprints TLS. Browser-impersonating TLS (`curl_cffi`) gets through today, but it's brittle.
> - **Schema drift.** Paths and body keys are undocumented and change without notice.
> - **Probably against the terms of service.** Review them before you enable this.
>
> It's off by default.
> Without the flag, the web backend is never called.

## Development

```bash
uv sync --extra dev
uv run --extra dev pytest -q
uv run --extra dev ruff check . && uv run --extra dev ruff format --check .
uv run --extra dev mypy src
```

Design specs and phased plans live in `docs/superpowers/`.

## Contributing

PRs are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).
Merges to `main` require code-owner approval (`@Hikhakk`) and green CI.

## Credits

This builds on two earlier community efforts:

- [`geopopos/geo_higgsfield_ai_mcp`](https://github.com/geopopos/geo_higgsfield_ai_mcp), the first Python MCP for the official API.
- [`jfikrat/higgsfield-mcp`](https://github.com/jfikrat/higgsfield-mcp), the first MCP to expose the web models and the source of the original web registry.

## License

MIT; see [LICENSE](LICENSE).
