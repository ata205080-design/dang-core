# DANG customer-responder pilot

This is a scoped, read-only text API. It is not enabled by the normal application
factory unless an operator explicitly injects a `CustomerResponder`. It never uses
staff agent tools, private knowledge, or model-generated facts. A human-contact result
gives the approved contact; it does not create a ticket or claim a handoff occurred.

For a **local** pilot, use `uvicorn dang.customer_responder.local_app:create_local_app
--factory --host 127.0.0.1 --port 8000` with
`DANG_CUSTOMER_CATALOG_FILE=examples/customer-responder/demo-catalog.json`.
This requires the project's normal Supabase configuration. An order lookup needs a
valid Supabase user token and exact ownership; the public FAQ and availability do not.
The identifiers in the sample are fictional and cannot authenticate against a live service.

`POST /v1/customer/demo-store/chat` with JSON `{"message":"چای موجوده؟"}` is read-only.
Use approved customer-facing data only. Private order rows belong exclusively on the
server. This file is a pilot snapshot, not an automatically refreshed integration.
A live connector, ingress quotas and request-size limits, a staffed ticket/queue and
an authorized staging deployment are required before public launch.

## Server-side staff voice
Install `.[voice]` on the server and configure the normal staff AgentCore and Supabase
identity first. Configure Google ADC for a staging project, then explicitly enable
`DANG_STAFF_VOICE_ENABLED`. No provider credentials are configured by default.
`POST /v1/voice/turn?organization_id=...&request_id=...&language=fa` takes
a short signed-in staff PCM WAV recording and returns transcript, the existing Agent
turn (including approvals) and optional playback bytes. It is turn-based, not
streaming or telephony. A failed TTS call leaves the text turn intact.

The Android app's Firebase identity and this branch's Supabase staff identity are not
interchangeable. Use an audited server-side link or an approved staging sign-in; do not
substitute identifiers, service-role credentials, or direct Gemini calls on Android.
