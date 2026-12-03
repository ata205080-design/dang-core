# Google audio model integration

This module adds audio contracts and Google-only adapters. It does not add phone calling, SIP, a voice UI, or an always-on microphone.

## Capability mapping

| Capability | Google service/model | API | State in this branch |
|---|---|---|---|
| Audio understanding and transcript-style analysis | Gemini 3.8 Flash (`gemini-3.8-flash`) | Gemini Interactions API | Adapter implemented; requires `GEMINI_API_KEY` |
| Speech-to-text | Gemini 3.5 Transcribe (`gemini-3.5-transcribe`) | Agent Platform GenerateContent API | Adapter implemented for prerecorded audio; auto language detection, optional word timestamps and diarization; requires Google Cloud ADC |
| Speech-to-text fallback | Chirp 3 (`chirp_3`) | Cloud Speech-to-Text V2 | Adapter implemented for synchronous short audio; requires Google Cloud ADC |
| Real-time speech-to-text | Gemini 3.5 Transcribe Live (`gemini-3.5-transcribe-live`) | Agent Platform Gemini Live API | WebSocket session adapter implemented using Google Gen AI SDK; requires `google_genai` extra and ADC |
| Text-to-speech | Gemini 3.8 Flash TTS (`gemini-3.8-flash-tts`) | Gemini Developer API Interactions API (`v1beta`) | API-key adapter implemented; available on the Gemini API free tier subject to account/model quotas |
| Text-to-speech (Cloud) | Gemini 3.8 Flash-Lite TTS (`gemini-3.8-flash-lite-tts`) | Agent Platform GenerateContent API | ADC adapter implemented; GA, optimized for high throughput and low latency |
| Higher-fidelity TTS (Cloud) | Gemini 3.8 Flash TTS (`gemini-3.8-flash-tts`) | Agent Platform GenerateContent API | ADC adapter implemented; GA, supports expressive and multi-speaker generation |
| Legacy TTS | Gemini 2.5 Flash / Pro TTS | Cloud Text-to-Speech API | Adapter implemented; retain only where the Cloud TTS API/model is required |
| Real-time audio-to-audio | Gemini 3.8 Live (`gemini-3.8-live`) | Agent Platform Gemini Live API over WebSocket | Bidirectional audio session adapter implemented; requires `google_genai` extra and ADC |

Gemini 3.5 Transcribe supports auto-detection across 85+ languages, mid-session code-mixing, word-level timestamps and speaker diarization for prerecorded audio. Word timestamps and diarization are experimental features in the current model documentation; diarization supports up to eight speakers, with 3+ experimental. The prerecorded endpoint supports audio up to 15 minutes, with a shorter limit when timestamps or diarization are enabled. Gemini 3.5 Transcribe Live supports streaming transcription for up to 10 minutes. These models are GA in the current Agent Platform catalog. Gemini 3.8 Live supports bidirectional audio and dynamic language switching across 24 documented languages; its audio input is 16 kHz PCM and audio output is 24 kHz PCM. The retired `gemini-3.1-flash-tts-preview`, `gemini-3.1-flash-live-preview`, and `gemini-2.5-flash-native-audio-preview-12-2025` models are deliberately excluded.

Gemini 3.6 Flash is not the default: Google blocks new and inactive projects from using it as of November 19, 2026, and lists permanent shutdown on January 28, 2027. Existing eligible projects may retain temporary access, but DANG defaults to the current Gemini 3.8 Flash model.

## Language policy

- Audio requests default to `language=auto`.
- There is no hard-coded language allowlist in DANG's audio contracts.
- Gemini 3.5 Transcribe omits language hints when `language=auto`, allowing automatic detection and code-mixing. Explicit BCP-47 locale tags are passed through without a DANG language allowlist.
- Chirp 3 receives `languageCodes: ["auto"]` unless a BCP-47 locale is explicitly supplied.
- Gemini 3.8 TTS defaults to automatic language detection and can switch between supported languages in one text request. DANG omits `languageCode` when `language=auto`; set a BCP-47 tag only when intentionally constraining speech to one locale.
- The legacy Gemini 2.5 Cloud TTS adapter requires an explicit BCP-47 locale.
- A language being supported by Gemini text or Embedding 2 does not automatically mean that the same language is GA for every STT/TTS model.

## DANG API integration

The optional FastAPI audio router is wired into the main application and is disabled by default. Enable it only after configuring Google Cloud credentials:

```bash
DANG_AUDIO_ENABLED=true
GOOGLE_CLOUD_PROJECT=your-google-cloud-project
GOOGLE_CLOUD_REGION=eu
DANG_AUDIO_STT_MODEL=gemini-3.5-transcribe
DANG_AUDIO_TTS_MODEL=gemini-3.8-flash-lite-tts
DANG_AUDIO_MAX_UPLOAD_BYTES=14680064
```

All HTTP audio endpoints require a Supabase Bearer access token and an active membership in the supplied organization. Owner, admin, manager, and operator roles may use the endpoints; viewer role is denied by default:

- `POST /v1/audio/transcriptions?organization_id=...` — send raw audio bytes with the matching `Content-Type`; optional query parameters are `language`, `word_timestamps`, and `diarization`.
- `POST /v1/audio/understanding?organization_id=...&prompt=...` — send raw audio bytes for Gemini audio analysis. Requires `GEMINI_API_KEY`.
- `POST /v1/audio/speech` — JSON request containing `organization_id` and `text`; `language` defaults to `auto`, with optional `voice_name`, `style_prompt`, `model_id`, and `audio_encoding`; returns audio bytes.

The API streams incoming HTTP audio into a bounded in-memory buffer and handles Live audio as bounded PCM chunks. It does not persist raw audio or transcripts, and returns `Cache-Control: no-store` for generated speech. No Google API key or service-account credential is sent to the client.

A tenant-authenticated WebSocket route is available at `GET /v1/audio/live?organization_id=...` (WebSocket upgrade). It requires a Bearer access token in the `Authorization` header and an active organization membership. It accepts bounded base64 PCM audio chunks at 8, 16, 24, or 48 kHz and returns transcript, text, audio, interruption and turn events. Audio is transient and not persisted. Do not expose the HTTP or WebSocket endpoints publicly until rate limiting, per-tenant usage metering, role-specific policy, consent/retention policy, connection concurrency limits, and operational monitoring are configured. The feature remains off unless `DANG_AUDIO_ENABLED=true`.

## Authentication and setup

Install the optional dependencies required by the selected capabilities:

```bash
pip install -e ".[google_cloud,google_genai]"
```

Set server-side configuration:

- `GEMINI_API_KEY` for Gemini audio understanding and Gemini Developer API TTS.
- `GOOGLE_CLOUD_PROJECT` for Gemini Enterprise Agent Platform, Cloud Speech-to-Text, and legacy Cloud Text-to-Speech.
- `GOOGLE_CLOUD_REGION` must be `global`, `us`, or `eu` for Gemini 3.5 Transcribe and Gemini 3.8 TTS. The EU endpoint uses `aiplatform.eu.rep.googleapis.com`.
- Enable the Gemini Enterprise API and billing for Agent Platform Gemini 3.5 Transcribe and Agent Platform TTS. The Gemini Developer API TTS route uses `GEMINI_API_KEY` through Interactions API `v1beta`; it does not require Google Cloud ADC or Cloud Billing, but free-tier access and quotas depend on the Gemini API account and model availability. Enable Speech-to-Text V2 only when using the Chirp 3 fallback. Enable Cloud Text-to-Speech only when using the legacy Gemini 2.5 TTS adapter.
- Configure Application Default Credentials (ADC) using an attached service account or a managed workload identity. Do not store service-account JSON in source control.

The Cloud adapters obtain short-lived OAuth access tokens through ADC. No static access token is stored in the repository.

## Live Gemini smoke test

The repository includes a manual GitHub Actions workflow named `gemini-smoke-test`. Add the Gemini API key as the repository Actions secret `GEMINI_API_KEY`, then open **Actions → gemini-smoke-test → Run workflow** and select the feature branch.

- The workflow checks LLM, embedding and TTS independently.
- STT is reported as `SKIP` unless a prerecorded speech fixture is supplied.
- To include STT, add a short test WAV under `tests/fixtures/audio/` and provide its repository path, MIME type and language in the workflow inputs.
- The workflow validates that the fixture resolves to a file inside that directory. Do not commit private or customer recordings.
- The TTS check verifies a non-empty mono, 16-bit, 24 kHz WAV container, not merely a successful HTTP response.

Do not paste API keys into chat, commit them, or place them in workflow inputs.

## Limits and safety

- Gemini inline audio analysis is limited to 14 MiB by this adapter to stay below the documented 20 MB total request limit after Base64 and prompt overhead. Larger files need a Google Files API upload adapter, which is not yet included.
- Chirp 3 currently uses the synchronous short-audio recognition endpoint. Long recordings need a Cloud Speech-to-Text BatchRecognize adapter; that is not yet included.
- Speaker diarization is requested only when explicitly enabled.
- The Gemini 3.8 TTS models accept up to 8,192 input tokens. DANG applies a conservative 32,000-byte request safety ceiling; exact token validation remains model-side. The legacy Cloud Text-to-Speech adapter separately enforces its 4,000-byte text/prompt and 8,000-byte combined limits.
- Gemini 3.8 TTS unary responses are complete WAV (24 kHz, mono, 16-bit PCM) by default. The Developer API adapter supports WAV (`LINEAR16`), raw L16 (`PCM`), A-law, and μ-law through the Interactions `response_format` settings. MP3 and OGG_OPUS are not native Gemini 3.8 output formats and are rejected rather than silently mislabeled.
- Gemini 3.8 TTS accepts an optional sample-rate override (for example 24,000, 16,000, or 8,000 Hz); when omitted, the API default is 24,000 Hz. DANG passes the requested rate through and reports the returned format and rate.
- Automatic language detection is the default for Gemini 3.8 TTS. Explicitly setting a language code constrains the model; leave it as `auto` for mixed-language text.
- Audio is passed through memory for the request; this module does not persist raw recordings or transcripts.
- Audio is transient and not stored. Tenant-authenticated HTTP and WebSocket endpoints are implemented, but tenant-scoped audio storage, retention/deletion, consent capture, per-tenant quotas, rate limiting, and production credential wiring are not complete. The API is disabled by default.
- Gemini 3.5 Transcribe Live now has a session adapter that waits for the server's `setup_complete` handshake before accepting audio, sends bounded 16 kHz PCM chunks, and exposes interim/final transcript and turn events. The adapter is tested with a mocked SDK session; a live Google credential/API integration test remains outstanding.
- Gemini 3.8 Live now has a stateful WebSocket session adapter with setup handshake, 16 kHz PCM input, 24 kHz PCM output, interim/final input transcripts, output transcripts, interruption events, and turn-complete events. The adapter is tested with a mocked SDK session; a live Google credential/API integration test remains outstanding.
- The Gemini Live session adapter does not expose function calling or session resumption yet. The `/v1/audio/live` route provides authenticated bidirectional audio, but live credential/region tests, connection quotas, rate limiting and operational monitoring remain production gates.
- Gemini 3.5 Transcribe and Gemini 3.5 Transcribe Live use Agent Platform GenerateContent and Live APIs, not the Gemini Developer Interactions API. The file adapter uses GenerateContent with ADC; the live adapter uses the Google Gen AI SDK with ADC.
- The API-key TTS adapter uses the Gemini Developer API Interactions endpoint on `v1beta`; the Cloud TTS adapter uses Agent Platform GenerateContent. Neither Gemini 3.8 TTS route should be sent to the Cloud Text-to-Speech `text:synthesize` endpoint. EU and US multi-region Agent Platform requests must use the `.rep.googleapis.com` hostnames.

## Official Google references

- [Gemini 3.5 Transcribe: file and live transcription](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-5-transcribe)
- [Gemini Live API overview, supported languages and formats](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/live-api)
- [Gemini Live API reference](https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/models/live-api)
- [Cloud Speech-to-Text Chirp 3](https://docs.cloud.google.com/speech-to-text/docs/models/chirp-3)
- [Gemini Developer API speech generation](https://ai.google.dev/gemini-api/docs/speech-generation)
- [Gemini 3.8 Flash TTS](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-8-flash-tts)
- [Gemini 3.8 Flash-Lite TTS](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-8-flash-lite-tts)
- [Generate speech with Gemini TTS](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/text-to-speech/overview)
- [Gemini 3.8 TTS migration guide](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/text-to-speech/migration-guide)
- [Gemini model deprecation schedule](https://ai.google.dev/gemini-api/docs/deprecations)
- [Gemini API pricing and current Live/TTS model IDs](https://ai.google.dev/gemini-api/docs/pricing)
