# Prompt model profiles

In Foley, open the model settings and choose **Prompt model** under the prompt
writer. Video variants has the same selector under **Models and prompt writer**.
Selecting a profile sets both the API URL and model name. Fable remains the
default. Existing custom URLs, model names, fallback settings, prompts and output
limits are retained; choosing a main profile clears “Always use local” so that it
does not bypass the selection. The existing optional local fallback still applies
and announces failures in progress messages.

| Profile | API base URL | Model |
| --- | --- | --- |
| Fable (default) | `http://192.168.1.12:8000/v1` | `qwen3.8-27b-twin-turbo-ultra` |
| Turbo Brilliance — Flash-Next | `http://192.168.1.12:18000/v1` | `qwen3.8-flash-next-turbo-brilliance` |

Turbo uses Chat Completions without an API key. It supports images, streamed
responses, native JSON schema and tools. Its total input/output context is 262144
tokens, enforced by the server. Existing per-job output budgets are unchanged.
Research callers also receive this total context limit for their context budgeting.
Its sampling settings are temperature 0.7, top_p 0.95, top_k 20, min_p 0,
presence_penalty 0, frequency_penalty 0 and repetition_penalty 1. These settings
apply only to the matching Turbo endpoint/model pair. No persona or story prompt
is added.

**Enable thinking for prompt requests** is off by default. Each queued job captures
this setting and sends `chat_template_kwargs.enable_thinking`. The shared raw HTTP
client places nonstandard fields directly in the JSON request (no OpenAI SDK).

## Memory handoff

The two named backends stay warm between prompt jobs. Requests through this client
are serialized while switching profiles; outstanding requests and controller
transitions finish before the previous backend is unloaded and the next is loaded.
The client uses `/on-demand/status`, `/on-demand/load` and `/on-demand/unload` on
the endpoint origin. NInfer's `stop` mode is supported and unload is confirmed only
when model memory and its process are gone. No vLLM sleep endpoint is used for it.

Foley audio generation and Video variants generation/masking release the named
backends before loading generation models. Existing local fallback leases still
offload at their previous boundaries. On a worker sharing the main inference GPU,
its existing `motion-worker.json` can list the main API URL in
`shared_gpu_vllm_urls`; both named profiles are then treated as sharing that GPU
when releasing ComfyUI models before loading inference. A separate GPU worker
must not list endpoints on the main GPU as local.

The experimental container's `COMFYUI_GUARD_URL` must be empty for queued ComfyUI
prompt nodes. Its production guard, free-VRAM guard and application memory
management remain enabled. This source change does not recreate containers or
change Docker settings.

## Verification (2026-11-04)

Live neutral checks confirmed the advertised model ID and 262144 context limit,
text JSON, a red-square image returned as JSON, thinking off/on (reasoning was
returned when on), streamed JSON, native tool calling, switching to Fable and
back, and managed full-process NInfer unload. No render was submitted. Both
inference backends were released afterwards. The experimental guard was already
empty, with its production guard and 85000 MiB minimum free memory retained.

Regression coverage includes profile settings and selection, warm sessions,
outstanding requests, backend switching, output budgets, schema/tool/image
passthrough, thinking, streams, GPU handoff, and the existing Foley/variants
browser tests. This checkout predates Series maker; its separate running
installation has not been overwritten with these older application files.
