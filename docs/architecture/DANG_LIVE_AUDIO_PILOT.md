# Live audio pilot

The Android app must connect to DANG FastAPI and never directly to Google. This
transport is a pilot; neither the catalog nor a passing local test is evidence
that the target account supports a model.

- FastAPI route: `/v1/voice/live`, WebSocket over TLS. The client sends an
  authenticated Supabase staff bearer token in the header, never in the URL.
  Required query fields: `organization_id`, `mode`, and `consent=voice-v1`
  (set only after presenting voice processing disclosure and recording consent).
- Modes: `conversation` (Gemini 4 Live), `conversation_3_8` (Gemini 3.8 Live),
  `translation` (Gemini 4 Live Translate). Only translation adds
  `target_language=fa|en|ar|tr`. No silent model substitution.
- After the server sends `{"type":"ready","sample_rate_hz":24000}`, send binary
  mono 16-bit little-endian PCM (16 kHz, at most 8192 bytes per frame), not WAV.
  Receive PCM audio (24 kHz) in binary messages. Text `end` marks a microphone
  pause; on `{"type":"interrupted"}`, Android discards buffered playback. Closing
  the client cancels upstream and releases the organization slot.
- Both conversation modes are audio-only with no staff actions, data retrieval,
  or tool execution. Existing turn-based assistant and tool approvals are
  separate. The interpreter is not an organizational agent.
- Disabled by default. For authorized staging only: install the `[live]`
  extra, provide a dedicated secret in `DANG_GEMINI_LIVE_PILOT_API_KEY`, set a
  UUID allowlist via `DANG_GEMINI_LIVE_PILOT_ORGANIZATIONS`, and then enable
  `DANG_GEMINI_LIVE_PILOT_ENABLED`. No audio gets persisted by this route.
- Run a single staging process with an upstream-approved cost ceiling, a WebSocket
  message limit at the server/edge (16 KiB, compression off), and no bearer or
  audio logging. Before production, add deployment-wide admission, budget and
  usage reconciliation, real two-way audio and language tests, and Android
  permission, playback, interruption, disconnect, fallback and background tests.

Reference: [Google Live API implementation guide](https://github.com/google-gemini/gemini-skills/blob/main/skills/gemini-live-api-dev/SKILL.md).
