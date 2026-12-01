# dang-core

Private source repository for the DANG enterprise AI platform.

## Deployment

DANG Core uses a cloud-native Render Blueprint and a native Python runtime. Local Docker is not required.

See [Render GitHub deployment guide](docs/operations/RENDER_GITHUB_DEPLOYMENT.md) for the GitHub connection, environment variables, deployment, health checks, automatic deploys, and rollback procedure.

The API is started with:

```bash
python -m uvicorn dang.main:create_app --factory --host 0.0.0.0 --port $PORT
```

Never commit production credentials. Configure `SUPABASE_URL` and `SUPABASE_SECRET_KEY` in the Render service environment.
