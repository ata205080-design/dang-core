# Render cloud deployment

The Render Blueprint is maintained at the repository root in `/render.yaml`.

- Service runtime: native Python (no Docker).
- Operator guide: [Render GitHub deployment](../../../docs/operations/RENDER_GITHUB_DEPLOYMENT.md).
- Architecture decision: [Cloud-native deployment without Docker](../../../docs/architecture/ADR_CLOUD_NATIVE_DEPLOYMENT_NO_DOCKER_2026-11-30.md).

Keep API credentials in Render Environment settings. Do not commit production secrets or enable optional workers before their independent cloud deployment and security gates are complete.
