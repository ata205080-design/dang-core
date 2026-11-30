# Google Gemini model catalog

DANG Core discovers model resources at runtime rather than maintaining a frozen list of Gemini model IDs.

## Sources

- Gemini Developer API: reads the paginated `models.list` catalog using `GEMINI_API_KEY`. It retains the provider's `supportedGenerationMethods` and token limits.
- Gemini Enterprise Agent Platform / Model Garden: reads Google publisher models visible to the configured project and location using ADC. The query lists publisher models visible to the configured project and location, including foundation models that are not deployable. This is a separate surface from the Developer API.

The two catalogs are kept separate because the model IDs, authentication, endpoints, and exposed metadata are not interchangeable. Model Garden is a publisher-model catalog, not a guarantee that every listed model can be invoked through the same inference method.

## API

`GET /v1/models/catalog?organization_id=<uuid>`

Requires a Supabase bearer token and active organization membership with role `owner`, `admin`, or `manager`. The endpoint never returns API keys or access tokens.

## Configuration

- `GEMINI_API_KEY`: enables Gemini Developer API model discovery.
- `GOOGLE_CLOUD_PROJECT`: enables Agent Platform Model Garden discovery.
- `GOOGLE_CLOUD_MODEL_CATALOG_LOCATION`: Agent Platform Model Garden location; defaults to `us-central1`. ADC must have permission to list publisher models.
- `DANG_LLM_GEMINI_API_KEY`: enables configured Gemini text generation providers.
- `DANG_LLM_GEMINI_MODELS`: optional comma-separated list of model IDs to register as independent LLM router candidates. Each model must be available to the key and expose `generateContent`. The legacy single-model setting `DANG_LLM_GEMINI_MODEL` remains supported.

## Safety and metadata limits

- Catalog presence is not proof that a model can be invoked successfully by this project. The response explicitly reports that runtime execution was not verified.
- Google model catalog responses do not reliably provide retirement status for every model. The registry does not label an unspecified model as GA, and does not claim that a catalog-listed deprecated model is executable.
- Preview/experimental labels are inferred only when the provider's own name/description includes preview markers; otherwise lifecycle remains `unspecified`.
- Input/output modalities are returned only when the provider supplies explicit modality metadata. The registry does not guess modality support from model names.
- `execution_eligible` is true only when the running DANG process has a task-specific adapter registered for that exact model ID and API surface. Text generation is eligible only for models configured in the active LLM router; audio tasks are eligible only when the optional audio runtime is enabled and has the corresponding adapter.
- The current LLM router uses Gemini Developer API `generateContent` models. Agent Platform text generation is not yet registered as an LLM adapter. Embedding models are not executable through this LLM router; the existing embedding provider remains a separate RAG component.

This is discovery, not a universal compatibility promise. Retired, inaccessible, preview-only, and project-restricted models must not be treated as production-ready.

## Current Google API references

- [Gemini Developer API: list models](https://ai.google.dev/api/models#method:-models.list)
- [Agent Platform Model Garden: list publisher models (v1beta1)](https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/rest/v1beta1/publishers.models/list)
- [Agent Platform publisher model metadata and launch stage](https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/rest/v1beta1/publishers.models)

The Agent Platform publisher model list method is currently documented under `v1beta1`; the catalog adapter deliberately uses that API version. It does not apply a `can_deploy(true)` filter, because that would omit foundation models that support publisher inference but do not expose a deployment action.
