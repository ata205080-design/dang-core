# Phase 152 — Squid Runtime Validation and Network Isolation

Date: 2026-11-30
Status: **Validation harness hardened; runtime execution NOT VERIFIED**

## Scope

This phase adds a repeatable command for checking the Squid configuration with
the exact deployment image and probing a running private proxy. It does not
deploy Squid, change firewall/routing rules, or enable outbound integrations.

## Prerequisites

- A Linux host or CI runner with Docker and curl.
- The exact Squid container image/version intended for deployment.
- A running Squid instance reachable only on the private application network.
- An operator-managed allowlist containing the exact approved test FQDN.
- A second resolvable FQDN that is intentionally absent from that allowlist. The test host must resolve it independently before the proxy-denial assertion, avoiding DNS failure as a false-positive deny.
- The DANG application worker must not have a direct outbound route that
  bypasses Squid. This is a network/firewall requirement, not established by
  this script.

Do not expose TCP/3128 publicly. Replace the sample client CIDR in
`deploy/egress-proxy/squid.conf` with the actual isolated application subnet.
The allowlist template is intentionally empty. Squid `dstdomain` entries without a leading dot are exact-host matches; do not add a leading dot unless a reviewed requirement explicitly authorizes the entire domain and its subdomains.

## Run

From the repository root:

```bash
chmod +x scripts/validate_egress_proxy.sh

SQUID_IMAGE='your-exact-squid-image:version' \
PROXY_URL='http://PRIVATE_PROXY_IP:3128' \
ALLOWED_TEST_FQDN='approved.example.com' \
BLOCKED_TEST_FQDN='unapproved.example.net' \
./scripts/validate_egress_proxy.sh
```

The values above are examples only. Use real operator-approved test hosts and
the exact image/version selected for the deployment. Do not add these example
domains to a production allowlist without a documented business requirement.

The script:
1. Runs `squid -k parse` inside the supplied Squid image against the checked-in
   configuration and allowlist template.
2. Confirms an approved HTTPS FQDN can reach an HTTP endpoint through the
   running proxy.
3. Resolves both test FQDNs from the test host and requires every returned IPv4/IPv6 address to be globally routable, so DNS failure or a private-address answer cannot masquerade as an allowlist denial.
4. Forces curl to use the configured proxy even when `NO_PROXY` is set. It requires HTTP 403 specifically on the proxy CONNECT handshake for the unapproved FQDN, metadata IP literal `169.254.169.254`, and CONNECT to TCP/444; plain HTTP must receive HTTP 403 from the proxy. Generic timeouts, origin-server errors, or connection failures do not count as a pass.

The approved-host probe must also prove the proxy CONNECT handshake returned
HTTP 200 before accepting any origin HTTP response. A 403 response from Squid
must never be treated as a successful allowlisted-host reachability check.
The CI readiness loop applies the same CONNECT=200 requirement.

A successful run proves only these specific checks. It is not a full network
isolation or DNS-rebinding security attestation.

## Mandatory manual / infrastructure gates

The following checks are not automated by the script and remain release
blockers:

- DNS rebinding: change A and AAAA answers from public to private/metadata
  destinations between validation and connection; verify the connection is
  denied. Repeat after DNS cache expiry.
- IPv4 and IPv6: loopback, RFC1918, CGNAT, link-local, multicast, reserved,
  IPv4-mapped IPv6, IPv6 ULA, and IPv6 link-local.
- Redirects: ensure clients do not follow redirects to unapproved hosts and
  the proxy denies independent attempts to those hosts.
- Direct egress: from every DANG worker/container/network namespace, verify
  public and private destinations cannot be reached except through explicitly
  permitted internal services and the proxy.
- Proxy exposure: verify TCP/3128 is unreachable from the public Internet.
- Restart and recovery: repeat probes after Squid restart and DNS cache expiry.
- Runtime wiring: verify all four HTTPX adapters use the explicit proxy and
  ambient proxy environment variables cannot create an alternate route.

Capture the exact image digest, Squid version, host/network topology, test
commands, timestamps, and raw exit statuses as release evidence.

## Runtime activation rule

Keep `DANG_EGRESS_POLICY_ENFORCED=false` until every mandatory gate above has
passed and evidence has been reviewed. Do not activate the flag based only on
configuration parsing or this basic probe script.

No live Supabase migration, production deployment, firewall change, proxy
activation, or integration enablement is authorized by this phase.


## CI execution evidence — 2026-11-30

The GitHub-hosted CI environment currently prevents runtime validation from starting.
The following workflow jobs were inspected through the GitHub Actions API:

| Workflow | Run ID | Requested runner label | Assigned runner | Steps |
|---|---:|---|---|---:|
| Squid Egress Proxy Runtime (original) | 46436011807 | ubuntu-latest | none (runner_id=0) | 0 |
| Python Quality (original) | 46436011901 | ubuntu-latest | none (runner_id=0) | 0 |
| Squid Egress Proxy Runtime (diagnostic) | 46437119277 | ubuntu-24.04 | none (runner_id=0) | 0 |
| Python Quality (diagnostic) | 46437119549 | ubuntu-latest | none (runner_id=0) | 0 |
| Google Play RTDN Ordering SQL | 46437119330 | ubuntu-latest | none (runner_id=0) | 0 |

Each job was marked failed approximately two seconds after start, with an empty
runner name, no executed steps, and no downloadable job log. The Squid workflow
was changed to request the explicit `ubuntu-24.04` label and to emit runner/Docker
diagnostics as its first step; this did not change the result. A third unrelated
workflow also failed before runner assignment. This is strong evidence of a
repository/account-level GitHub-hosted runner provisioning or availability
blocker, not evidence of a Squid configuration or Python test failure. The
precise GitHub-side cause cannot be established from the available job metadata.

**Required before continuing runtime validation:** restore GitHub-hosted runner
availability for this private repository/account (check Actions settings,
runner restrictions, and billing/usage limits), then rerun the workflows. Do not
switch to a self-hosted runner unless an operator explicitly provisions and
secures one. No Docker installation on the developer workstation is required.

Phase 152 remains **NOT VERIFIED** until the Squid runtime job executes all
steps and the separate manual network-isolation gates are evidenced.


## Follow-up probe hardening

A review found that the earlier approved-host probe accepted any origin HTTP
status, including a Squid-generated 403. That could falsely report success even
when the allowlisted destination was denied. The probe and CI readiness loop now
require `CONNECT=200` before accepting an origin HTTP response, and a regression
test protects this requirement. This is a source-level correction only; it has
not yet been executed in GitHub Actions because the hosted runner is still not
being assigned.

## Supplementary static checks

While GitHub-hosted runners were unavailable, the validation script was copied into
an isolated shell environment and checked with `bash -n` (passed). The exact-FQDN
regular expression was also exercised independently against 3 accepted and 10
rejected examples (all expected outcomes passed). These checks validate shell
syntax and the hostname pattern only; they do not execute pytest, parse the Squid
configuration, start a proxy, or prove network isolation.


## Latest CI evidence — commit `9655fe81`

The additional static regression tests were committed, but the workflows again
failed before assigning a hosted runner:

| Workflow | Run ID | Job ID | Runner label | Runner ID | Steps |
|---|---:|---:|---|---:|---:|
| Squid Egress Proxy Runtime (push) | 46440004272 | 141922155685 | ubuntu-24.04 | 0 | 0 |
| Squid Egress Proxy Runtime (pull request) | 46440020507 | 141922214883 | ubuntu-24.04 | 0 | 0 |
| Python Quality (pull request) | 46440020560 | 141922215322 | ubuntu-latest | 0 | 0 |

All three jobs completed as failed within approximately 1–2 seconds, with empty
runner names and no steps. Attempts to retrieve job logs returned a missing-log
response, consistent with jobs that never reached a runner. The Actions run
listing also showed the push and pull-request triggers for the same commit.

The test source now additionally asserts that the denial helper distinguishes
CONNECT denial (`CONNECT=403`) from plain HTTP denial
(`CONNECT=000 HTTP=403`), and that all four denial scenarios call the correct
mode. These are source-level assertions only; pytest remains unexecuted.


## Follow-up CI evidence — latest head `b52df575` (2026-11-30)

The latest branch head was rechecked after the earlier runner diagnosis. All relevant workflows still fail before reporting any executed step:

| Workflow | Run ID | Job ID | Runner assignment | Steps | Job logs |
|---|---:|---:|---|---:|---|
| Squid Egress Proxy Runtime (PR) | 46440369085 | 141923459471 | no runner reported | 0 / null | unavailable (`BlobNotFound`) |
| Python Quality (PR) | 46440369052 | 141923458721 | no runner reported | 0 / null | unavailable (`BlobNotFound`) |
| Google Play RTDN Ordering SQL (push) | 46440361614 | 141923429826 | no runner reported | 0 / null | unavailable (`BlobNotFound`) |
| Squid Egress Proxy Runtime (push) | 46440361419 | 141923437766 | no runner reported | 0 / null | unavailable (`BlobNotFound`) |
| Python Quality (push) | 46440361414 | 141923429132 | no runner reported | 0 / null | unavailable (`BlobNotFound`) |

This confirms the runner-allocation blocker persists on the current head and also affects the unrelated SQL workflow. The metadata does not identify the precise account/repository setting responsible. No pytest, Ruff, SQL replay, Docker, or Squid command can be claimed as executed in these runs.

## Reproducibility finding — CI image is not pinned

The current runtime workflow sets `SQUID_IMAGE=ubuntu/squid:latest`. This is a moving tag and does not provide reproducible image identity. Before treating a CI runtime pass as release evidence, select and pin the approved Squid image by immutable digest (and record its version/digest). The deployment must use the same image identity. Do not guess a version or digest, and do not infer production readiness from a test against an unpinned image.

## Current gate decision

Phase 152 remains **NOT VERIFIED**. Required blockers are: (1) restore GitHub-hosted runner assignment, (2) pin the approved Squid image by digest and align deployment/test image identity, and (3) execute and retain evidence for all mandatory manual network-isolation gates listed above. Keep `DANG_EGRESS_POLICY_ENFORCED=false`.


## Latest CI evidence — head `5885c12e` (2026-11-30)

After the knowledge-worker and runtime hardening changes, GitHub Actions was
checked again. All three workflows failed before a runner was assigned:

| Workflow | Run ID | Job ID | Requested runner | Runner ID | Steps |
|---|---:|---:|---|---:|---:|
| Python Quality (push) | 46446097998 | 141943814674 | ubuntu-latest | 0 | 0 |
| Squid Egress Proxy Runtime (push) | 46446097948 | 141943815009 | ubuntu-24.04 | 0 | 0 |
| Google Play RTDN Ordering SQL (push) | 46446098082 | 141943815086 | ubuntu-latest | 0 | 0 |

All jobs have empty runner names and no executed steps. The Python Quality job
log is unavailable (`BlobNotFound`). Since unrelated workflows fail in the
same pre-runner state, these results do not establish a code/test failure and
do not establish a successful test run. The current commit's Python tests,
Ruff checks, SQL replay, and Squid runtime probes remain unverified.

The source changes added since the previous evidence include: (1) explicit
embedding private-HTTP configuration, (2) an opt-in FastAPI knowledge queue
scheduler, (3) lease heartbeats during object-storage downloads, and (4)
strict parsing of the reranker private-HTTP setting. These changes have
regression tests in the branch, but those tests have not executed in CI.

**Gate remains closed:** do not enable production egress enforcement, start
production queue workers, deploy, or merge based on these unexecuted tests.


## Squid image pin — 2026-11-30

The CI image has now been changed from the mutable `ubuntu/squid:latest` tag
to Canonical's multi-platform stable manifest digest:

`ubuntu/squid@sha256:51e524f1b8c72b5ce15c288ba0b1618771cee09dc1a317b0dd7d81dc4f441312`

The digest is listed for Canonical's `ubuntu/squid:7.2-26.04_stable` image
on Docker Hub. The CI runner is Ubuntu 24.04 x86_64, so Docker selects the
linux/amd64 platform manifest from this pinned index. This resolves the
mutable-tag reproducibility issue for the CI image; it does not prove that the
image has been pulled or that the Squid probes have passed. The deployment
image must be reviewed and pinned to the same approved digest before release.

Source: Canonical's verified Docker Hub image tags and stable image manifest.
