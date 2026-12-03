# vLLM, llama.cpp and Gemini generation adapters (v0.2.0)

Date: 2026-12-03. Status: design decided by the assistant under the user's "do all" instruction;
implemented on branch `generation-adapters`.

## Purpose

vLLM and the llama.cpp server already work through `openai_compatible`, but only if the user knows
the URL, that the API key is optional, and that usage arrives in different places. Their health
checks also say only "reachable". Gemini has no adapter at all. Success means each one is a named
provider with correct defaults, a health check that says something useful, and tests against
recorded response shapes, with no network needed.

## Decisions

- **Three new provider names:** `vllm`, `llamacpp`, `gemini` in `generation.provider`.
- **vLLM** (`VLLMProvider`, a subclass of the OpenAI chat adapter in compatible mode). Default URL
  `http://127.0.0.1:8000/v1`, vLLM's own default. rag-engine's API also defaults to port 8000, so
  the guide says to move one of them. Optional key from `api_key_env` (no default variable).
  Streams request `stream_options.include_usage`, which vLLM supports, so streamed answers report
  token counts. The health check lists `/models` and fails, naming the served models, when the
  configured model is not one of them (vLLM rejects unknown model names).
- **llama.cpp** (`LlamaCppProvider`, same base). Default URL `http://127.0.0.1:8080/v1`. Optional
  key. The server serves one model and ignores the `model` field, so the model name is only a
  label and the health check does not compare it. The check calls the server's root `/health`,
  which answers 503 while the model loads, and reports "loading" separately from "unreachable".
  Usage is read from the final stream chunk when the server sends it.
- **Gemini** (`GeminiProvider`, native API, not Google's OpenAI-compatible endpoint, so system
  instructions, safety blocks and finish reasons map faithfully). Default URL
  `https://generativelanguage.googleapis.com`, key from `GEMINI_API_KEY` (or `api_key_env`), sent
  in the `x-goog-api-key` header, never in the URL. `POST /v1beta/models/{model}:generateContent`
  and `:streamGenerateContent?alt=sse`.
  - System messages become `systemInstruction`; `assistant` becomes role `model`.
  - Options map to `generationConfig`: `temperature`, `maxOutputTokens`, `stopSequences`, and
    `responseMimeType: application/json` for JSON output.
  - Text is the concatenation of a candidate's text parts, skipping parts marked `thought`.
  - Usage from `usageMetadata.promptTokenCount` and `candidatesTokenCount`.
  - A prompt blocked by safety settings (`promptFeedback.blockReason`, no candidates) raises
    `GenerationError` kind `bad_request` with the reason; a candidate stopped for `SAFETY` or
    `RECITATION` with no text returns empty text with that finish reason, so the engine's
    grounding check reports it as unsupported rather than crashing.
  - A model given as `models/gemini-...` is accepted (the prefix is dropped).
  - Health: `GET /v1beta/models/{model}`.
  - Gemini is remote, so it needs `allow_remote = true`, as OpenAI and Anthropic do.

## Out of scope

Vertex AI (service-account auth), Gemini tool calling and multimodal input, vLLM guided decoding,
llama.cpp grammar sampling.

## Testing

Unit tests with `httpx.MockTransport` for each adapter: payload shape, generate, stream (text,
usage, finish reason), errors (HTTP status mapping, safety block), health outcomes, factory
defaults, keys, and the `allow_remote` guard. A manual check against a real server is optional
and not part of CI.
