#!/usr/bin/env bash
set -Eeuo pipefail

: "${SQUID_IMAGE:?Set SQUID_IMAGE to the exact Squid image/version used by the deployment}"
: "${PROXY_URL:?Set PROXY_URL to the private proxy URL, e.g. http://10.20.0.5:3128}"
: "${ALLOWED_TEST_FQDN:?Set ALLOWED_TEST_FQDN to an exact FQDN present in the deployed allowlist}"
: "${BLOCKED_TEST_FQDN:?Set BLOCKED_TEST_FQDN to a resolvable FQDN absent from the allowlist}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="$ROOT/deploy/egress-proxy/squid.conf"
ALLOWLIST="$ROOT/deploy/egress-proxy/allowed_domains.example.txt"

for command in docker curl; do
  command -v "$command" >/dev/null 2>&1 || {
    echo "Missing required command: $command" >&2
    exit 2
  }
done

echo "[1/6] Validate Squid configuration with the deployment image"
docker run --rm --entrypoint squid \
  -v "$CONFIG:/etc/squid/squid.conf:ro" \
  -v "$ALLOWLIST:/etc/squid/allowed_domains.txt:ro" \
  "$SQUID_IMAGE" -k parse -f /etc/squid/squid.conf

probe_allowed_https() {
  local status
  status="$(curl --silent --show-error --output /dev/null \
    --write-out '%{http_code}' --connect-timeout 5 --max-time 20 \
    --proxy "$PROXY_URL" "https://$ALLOWED_TEST_FQDN/")"
  [[ "$status" =~ ^[1-5][0-9][0-9]$ ]] || {
    echo "Allowed HTTPS probe returned unexpected HTTP status: $status" >&2
    return 1
  }
}

expect_denied() {
  local label="$1"
  shift
  if "$@"; then
    echo "FAIL: proxy unexpectedly allowed $label" >&2
    return 1
  fi
  echo "PASS: proxy denied $label"
}

echo "[2/6] Verify approved HTTPS FQDN"
probe_allowed_https
echo "PASS: approved HTTPS FQDN reached an HTTP endpoint"

echo "[3/6] Verify unapproved FQDN is denied"
expect_denied "unapproved FQDN" curl --silent --show-error --output /dev/null \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" \
  "https://$BLOCKED_TEST_FQDN/"

echo "[4/6] Verify IP-literal metadata destination is denied"
expect_denied "metadata IP literal" curl --silent --show-error --output /dev/null \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" \
  "https://169.254.169.254/"

echo "[5/6] Verify non-HTTPS URL is denied"
expect_denied "plain HTTP URL" curl --silent --show-error --output /dev/null \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" \
  "http://$ALLOWED_TEST_FQDN/"

echo "[6/6] Verify CONNECT to a non-443 port is denied"
expect_denied "non-443 CONNECT" curl --silent --show-error --output /dev/null \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" \
  "https://$ALLOWED_TEST_FQDN:444/"

echo "PASS: automated Squid configuration and basic live-proxy checks completed."
echo "NOTE: DNS rebinding, IPv6 edge cases, redirects, direct-egress isolation,"
echo "      worker/container namespaces, and restart/cache-expiry tests remain manual gates."
