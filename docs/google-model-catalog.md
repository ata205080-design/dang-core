# Google Gemini model catalog

DANG Core discovers model resources at runtime rather than maintaining a frozen list of Gemini model IDs.

## Sources

- Gemini Developer API: reads the paginated `models.list` catalog using `GEMINI_API_KEY`. It retains the provider's `supportedGenerationMethods` and token limits.
- Gemini Enterprise Agent Platform / Model Garden: reads Google publisher models visible to the configured project and location using ADC. The query is limited to deployable catalog entries and is a separate surface from the Developer API.

The two catalogs are kept separate because the model IDs, authentication, endpoints, and exposed metadata are not interchangeable. Agent Platform Model Garden's deployable list is not a complete list of every managed inference model.

## API

`GET /v1/models/catalog?organization_id=<uuid>`

Requires a Supabase bearer token and active organization membership with role `owner`, `admin`, or `manager`. The endpoint never returns API keys or access tokens.

## Configuration

- `GEMINI_API_KEY`: enables Gemini Developer API model discovery.
- `GOOGLE_CLOUD_PROJECT`: enables Agent Platform Model Garden discovery.
- `GOOGLE_CLOUD_MODEL_CATALOG_LOCATION`: Agent Platform Model Garden location; defaults to `us-central1`. ADC must have permission to list publisher models.

## Safety and metadata limits

- Catalog presence is not proof that a model can be invoked successfully by this project. The response explicitly reports that runtime execution was not verified.
- Google model catalog responses do not reliably provide retirement status for every model. The registry does not label an unspecified model as GA, and does not claim that a catalog-listed deprecated model is executable.
- Preview/experimental labels are inferred only when the provider's own name/description includes preview markers; otherwise lifecycle remains `unspecified`.
- Input/output modalities are returned only when the provider supplies explicit modality metadata. The registry does not guess modality support from model names.
- A model is not routed to STT, TTS, Live, embeddings, or text generation solely because it appears in the catalog. Task-specific adapters must independently support the relevant API surface and capability.

This is discovery, not a universal compatibility promise. Retired, inaccessible, preview-only, and project-restricted models must not be treated as production-ready.
