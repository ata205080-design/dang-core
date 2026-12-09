# Isolated DANG staging

Synthetic catalog and fixture authentication only. Zero provider calls, no
production Supabase, no credentials required, and no new paid resources. The
root is a Persian smoke page, not the Android product.

```sh
python -m pip install '.[live]'
uvicorn deploy.staging.app:create_staging_app --factory --host 127.0.0.1 --port 19279 --ws websockets-sansio --ws-max-size 16384 --no-access-log
```

Check `/health`, `/staging` and the fictional customer responder on `/`.
Optionally set a random `DANG_STAGING_FIXTURE_TOKEN` of at least 32 characters
for private fixture-order and synthetic PCM streaming tests, and configure it
only as a secret in the hosting dashboard. Do not reuse any actual application
key or production credentials. When not set, order verification is unavailable
and the audio WebSocket is not mounted. The PCM reply is silence, not AI output.

For a remotely reachable test instance, Render supports a free Python web
service. Choose the private repository and the `feat/dang-durable-runtime-wiring`
branch, and explicitly select `deploy/staging/render.yaml`; if setting up a web
service manually, use the commands and health path in that file and select the
Free compute plan with no payment method. Real Gemini, live shop data and
actual user login are separate follow-on stages, not parts of this fixture.

Run a self-contained smoke test on a cloud development machine without opening
a public port:

```sh
python -m deploy.staging.verify_fixture
```

It starts an ephemeral loopback-only FastAPI server and checks health, the
synthetic customer responder, authentication rejection and each of the three
audio-mode contracts over real local WebSockets. The test stops the process
afterward. It requires the `[live]` extra, but makes zero external model calls.
