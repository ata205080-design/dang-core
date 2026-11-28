# Google audio model integration

This module adds audio contracts and Google-only adapters. It does not add phone calling, SIP, a voice UI, or an always-on microphone.

## Capability mapping

| Capability | Google service/model | API | State in this branch |
|---|---|---|---|
| Audio understanding and transcript-style analysis | Gemini 3.6 Flash (`gemini-3.6-flash`) | Gemini Interactions API | Adapter implemented; requires `GEMINI_API_KEY` |
| Speech-to-text | Chirp 3 (`chirp_3`) | Cloud Speech-to-Text V2 | Adapter implemented for synchronous short audio; requires Google Cloud ADC |
| Text-to-speech | Gemini 2.5 Flash TTS (`gemini-2.5-flash-tts`) | Cloud Text-to-Speech API | Adapter implemented; requires Google Cloud ADC |
| Higher-control TTS | Gemini 2.5 Pro TTS (`gemini-2.5-pro-tts`) | Cloud Text-to-Speech API | Accepted as a model ID; live API test required |
| Newer preview TTS | Gemini 3.1 Flash TTS Preview (`gemini-3.1-flash-tts-preview`) | Cloud Text-to-Speech API | Accepted as a model ID; preview, not production default |
| Real-time audio-to-audio | Gemini 3.8 Live / Gemini 3.1 Flash Live Preview | Gemini Live API over WebSocket | Catalogued for the next implementation stage; no adapter/session runtime in this branch |

The Gemini audio understanding guide documents audio transcription, translation, diarization, emotion analysis, timestamps, and non-speech sound understanding. Chirp 3 supports automatic language detection and speaker diarization for supported recognition methods. Gemini Live API supports real-time audio/video and 70 languages. The exact locale and feature availability remains model/region-specific. The retired `gemini-3.1-flash-tts-preview`, `gemini-3.1-flash-live-preview`, and `gemini-2.5-flash-native-audio-preview-12-2025` models (shutdown November 17, 2026) are deliberately excluded. Gemini 3.5 Transcribe and Transcribe Live are active GA model families; the latter's streaming API remains a separate WebSocket implementation.

## Language policy

- Audio requests default to `language=auto`.
- There is no hard-coded language allowlist in DANG's audio contracts.
- Chirp 3 receives `languageCodes: ["auto"]` unless a BCP-47 locale is explicitly supplied.
- TTS accepts a BCP-47 locale and lets the selected Google TTS model validate availability. GA and Preview locales remain distinct in Google's current model documentation.
- A language being supported by Gemini text or Embedding 2 does not automatically mean that the same language is GA for every STT/TTS model.

## Authentication and setup

Install the optional Google Cloud dependency:

```bash
pip install -e ".[google_cloud]"
```

Set server-side configuration:

- `GEMINI_API_KEY` for Gemini audio understanding.
- `GOOGLE_CLOUD_PROJECT` for Cloud Speech-to-Text and Cloud Text-to-Speech.
- `GOOGLE_CLOUD_REGION` to a region supported by the selected Google service/model.
- Enable the Speech-to-Text V2 and Cloud Text-to-Speech APIs and billing in the Google Cloud project.
- Configure Application Default Credentials (ADC) using an attached service account or a managed workload identity. Do not store service-account JSON in source control.

The Cloud adapters obtain short-lived OAuth access tokens through ADC. No static access token is stored in the repository.

## Limits and safety

- Gemini inline audio analysis is limited to 14 MiB by this adapter to stay below the documented 20 MB total request limit after Base64 and prompt overhead. Larger files need a Google Files API upload adapter, which is not yet included.
- Chirp 3 currently uses the synchronous short-audio recognition endpoint. Long recordings need a Cloud Speech-to-Text BatchRecognize adapter; that is not yet included.
- Speaker diarization is requested only when explicitly enabled.
- TTS enforces Google's 4,000-byte text and prompt limits and an 8,000-byte combined limit.
- Audio is passed through memory for the request; this module does not persist raw recordings or transcripts.
- API routes, tenant-scoped audio storage, retention/deletion, consent capture, quotas, and production credential wiring are not yet enabled.
- Gemini Live API requires a separate stateful WebSocket session and ephemeral-token/security design. It is not implemented here and does not imply phone/SIP integration.

## Official Google references

- [Gemini audio understanding](https://ai.google.dev/gemini-api/docs/audio)
- [Gemini Live API](https://ai.google.dev/gemini-api/docs/live-api)
- [Cloud Speech-to-Text Chirp 3](https://docs.cloud.google.com/speech-to-text/docs/models/chirp-3)
- [Gemini-TTS models, voices, languages, and regions](https://docs.cloud.google.com/text-to-speech/docs/gemini-tts)
- [Gemini 3.8 TTS migration guide](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/text-to-speech/migration-guide)
- [Gemini model deprecation schedule](https://ai.google.dev/gemini-api/docs/deprecations)
- [Gemini API pricing and current Live/TTS model IDs](https://ai.google.dev/gemini-api/docs/pricing)
