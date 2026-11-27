# DingDang â Global Privacy and Google Play Release Requirements

Status: engineering requirements and release gates; not a legal certification or published privacy notice.
Scope: DingDang Android distribution through Google Play and its backend services.

## 1. Non-negotiable release principles

- Privacy by design and by default: collect only data required for a documented feature, restrict access by tenant and role, use purpose-specific retention periods, and document every processor and transfer.
- Do not claim "GDPR compliant" or "globally compliant" solely because technical controls exist. Compliance depends on actual data flows, operator identity, contracts, jurisdictions, and operational practices.
- Do not publish a privacy notice or complete Play Console Data safety answers until the Android build, backend, analytics, crash reporting, AI providers, payment SDKs, and all other SDKs have been inventoried.
- No production release while account deletion, data access/export, correction, applicable consent, retention enforcement, incident response, and processor contracts remain unverified.

## 2. Google Play requirements

### Store and in-app disclosures
- Publish a stable, public, non-geofenced HTTPS privacy-policy URL. Identify DingDang and the legal developer/operator; provide a privacy contact; explain collection, use, sharing, security, retention, and deletion.
- Make the privacy policy reachable from inside the app and link it in Play Console.
- Complete the Data safety form from observed runtime and SDK behavior, not assumptions. Keep the form, policy, in-app disclosures, and actual implementation consistent.
- For data use outside a user's reasonable expectations, show a prominent in-app disclosure before collection/access and obtain affirmative consent before starting the activity when Play policy requires it.
- Request Android runtime permissions only when needed and explain the feature-specific purpose before the system permission prompt.
- Audit every SDK and AI provider for collection, onward transfers, retention, training use, subprocessors, and policy compatibility.

### Account deletion
- If users can create accounts, provide an easily discoverable in-app account deletion request.
- Provide a public web deletion-request route and enter its URL in the designated Play Console field.
- Deletion must remove the account and associated personal data from active systems, queues, object storage, analytics, and processors where applicable; document backup expiry and legally required retention separately.
- If data must be retained for security, fraud, tax, accounting, or legal obligations, disclose the category, purpose, legal basis, and retention period. Account suspension is not deletion.
- Verify deletion end-to-end, including tenant-owned records and third-party processors. Keep only a minimal deletion audit record that does not recreate the deleted profile.

### Google Play Billing
- Use Google Play Billing for digital subscriptions and digital features sold inside the Android app unless a specific current Play policy exception/program applies to the target market and product.
- The backend, not the Android client, is the entitlement source of truth. Verify purchase tokens with the Google Play Developer API before granting access.
- Bind purchases to the authenticated DingDang account using an opaque account identifier; never trust a client-supplied product, price, currency, expiry, or success flag.
- Process RTDN as a notification to re-fetch authoritative subscription state from Play. Authenticate Pub/Sub push delivery, validate audience/issuer, deduplicate message/event IDs, and make processing idempotent.
- Support purchase acknowledgement, pending purchases, grace period, account hold, cancellation, expiry, revoke, refund, replacement, upgrade/downgrade, restore, and reconciliation.
- Do not store or log raw purchase tokens. Persist a keyed digest/reference and minimum event metadata needed for replay protection and support.
- Subscription screens must clearly disclose localized price, billing period, auto-renewal, trial/introductory offer conditions, when charges begin, cancellation route, and what remains available after cancellation. Avoid deceptive preselection or hidden terms.
- Keep provider-specific product IDs, package name, and credentials in deployment configuration/secrets. Do not commit credentials or invent production IDs.
- The Play package identifier and product catalogue are release blockers until confirmed from the actual Android application and Play Console.

## 3. Global privacy/legal baseline

A jurisdiction-by-jurisdiction review is required before enabling each market. At minimum assess:
- EU/EEA: GDPR, national ePrivacy/cookie rules where relevant, international transfer mechanism and transfer risk, controller/processor roles, data-subject rights, records of processing, breach notification, DPIA where high risk, and DPO requirements where applicable.
- United Kingdom: UK GDPR and Data Protection Act 2018, plus PECR where relevant.
- Brazil: LGPD and applicable ANPD rules.
- Canada: PIPEDA and applicable provincial privacy laws.
- United States: applicable state privacy laws, including California CCPA/CPRA, children's privacy requirements, and sector-specific rules if the product enters regulated contexts.
- Other markets: local privacy, consumer protection, subscription-renewal, tax, data-localization, sanctions/export, and e-commerce requirements before launch.

Do not assume one global consent model or one retention period fits every market. Record for each processing purpose: data categories, purpose, legal basis, data subjects, recipients/processors, locations/transfers, retention, rights route, and security controls.

## 4. Required technical controls

- Tenant isolation: enforce organization membership and authorization server-side; test cross-tenant read/write denial for every personal-data endpoint.
- Authentication: secure session/token handling, rate limits, abuse protection, and account recovery controls.
- Transport/storage: HTTPS/TLS in transit; managed encryption at rest; secret manager for keys; no secrets in source control or logs.
- Data minimization: avoid collecting contacts, precise location, advertising IDs, microphone/camera, or other sensitive device data unless a documented core feature requires it.
- AI providers: document prompts/context sent to each provider, region, retention/training settings, subprocessors, and whether personal data is included. Do not claim providers never train on data without contractual evidence.
- Logs: redact credentials, access tokens, purchase tokens, personal content, and sensitive payloads. Define log access and expiry.
- Retention: enforce purpose-specific TTL/deletion jobs; backups must expire on a documented schedule.
- Rights workflow: authenticated access/export, correction, deletion, objection/restriction where applicable, and a tracked response process.
- Incident response: documented triage, containment, evidence preservation, processor escalation, and jurisdiction-specific notification timelines.
- Children: establish age/audience targeting before launch. Do not target children or submit a Families declaration without the required product, SDK, and policy review.
- Accessibility and localization: localize legal disclosures and purchase terms for every enabled locale.

## 5. Required implementation work before production

1. Confirm the legal developer/operator name, registered address, privacy contact, and target countries.
2. Inventory the Android app and every SDK; map actual data collection and sharing.
3. Confirm the package name and Play Console product IDs; configure Google Play API service identity and Pub/Sub RTDN securely.
4. Implement server purchase verification, account binding, idempotent event processing, subscription lifecycle reconciliation, and acknowledgement.
5. Implement in-app and public-web account deletion; prove deletion across all systems and processors.
6. Implement data access/export and correction workflows and documented retention enforcement.
7. Publish the final privacy policy, terms, support/refund contact, and deletion page on stable public HTTPS URLs.
8. Complete Play Console Data safety, account deletion, target audience, content rating, app access, and financial feature declarations from the final build.
9. Run a jurisdictional legal review and security/privacy acceptance test before release.

## 6. Release acceptance checklist

- [ ] Android source and release artifact reviewed; package identifier matches Play Console.
- [ ] SDK and data-flow inventory is complete and versioned.
- [ ] Privacy policy is public, accessible in-app, and consistent with runtime behavior.
- [ ] Data safety answers match all app, backend, and SDK behavior.
- [ ] In-app and web account deletion are operational and tested end-to-end.
- [ ] Data access/export/correction and applicable objection/restriction workflows are tested.
- [ ] Retention, backup expiry, and processor deletion are documented and enforced.
- [ ] Consent and prominent disclosures are implemented for applicable data flows.
- [ ] Play Billing purchase verification and all subscription state transitions are tested against Play test tracks.
- [ ] RTDN authentication, deduplication, replay, and reconciliation are tested.
- [ ] Prices, renewal, cancellation, refund, and trial disclosures are localized and clear.
- [ ] Security review, incident-response plan, processor agreements, and transfer assessments are complete.
- [ ] Country-specific legal review approved the launch markets.

## 7. Current known blockers

- The Android application source and release artifact are not present in this backend repository inventory; client-side Play Billing and in-app privacy/deletion UI cannot be verified here.
- The production package identifier has not been confirmed. com.dingdang.app was only proposed and must not be treated as final.
- Production Play Console subscription product IDs, legal operator details, privacy contact, public policy URLs, and target launch countries are not yet confirmed.
- A server-side Google Play subscription verifier exists in the backend codebase, but purchase activation, durable provider-event processing, RTDN, and full subscription lifecycle reconciliation still require implementation and tests.
- This document is a build specification. It is not a substitute for the final privacy policy, consumer terms, tax advice, or jurisdiction-specific legal review.


## Account deletion request API

The backend now exposes authenticated user-level endpoints independent of organization membership:

- `POST /v1/privacy/account-deletion` records an idempotent deletion request and returns a tracking ID.
- `GET /v1/privacy/account-deletion` returns the authenticated user's latest request status.
- Users cannot update, delete, or read another user's request. Only the trusted server role can process status transitions.
- The request record stores a user reference and timestamps only; it does not collect a free-text reason.
- The endpoint records a request; it does not itself erase the Supabase Auth user or organization data.

Release blockers remain: a trusted deletion worker must define data inventory, processor deletion, lawful financial/audit retention, backup expiry, and completion reporting; the Android app must expose the in-app flow; and a public HTTPS web page must be published for users who have uninstalled the app. Do not describe the product as having complete account deletion until those steps are implemented and tested.
