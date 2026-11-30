#!/usr/bin/env bash
set -Eeuo pipefail

: "${SQUID_IMAGE:?Set SQUID_IMAGE to the exact Squid image/version used by the deployment}"
: "${PROXY_URL:?Set PROXY_URL to the private proxy URL, e.g. http://10.20.0.5:3128}"
: "${ALLOWED_TEST_FQDN:?Set ALLOWED_TEST_FQDN to an exact FQDN present in the deployed allowlist}"
: "${BLOCKED_TEST_FQDN:?Set BLOCKED_TEST_FQDN to a resolvable FQDN absent from the allowlist}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="$ROOT/deploy/egress-proxy/squid.conf"
ALLOWLIST="$ROOT/deploy/egress-proxy/allowed_domains.example.txt"

for command in docker curl python3 grep; do
  command -v "$command" >/dev/null 2>&1 || {
    echo "Missing required command: $command" >&2
    exit 2
  }
done

echo "[1/7] Validate Squid configuration with the deployment image"
docker run --rm --entrypoint squid \
  -v "$CONFIG:/etc/squid/squid.conf:ro" \
  -v "$ALLOWLIST:/etc/squid/allowed_domains.txt:ro" \
  "$SQUID_IMAGE" -k parse -f /etc/squid/squid.conf

echo "[2/7] Confirm both test FQDNs resolve only to globally routable addresses"
assert_public_fqdn() {
  python3 - "$1" <<'PY'
import ipaddress
import socket
import sys

hostname = sys.argv[1]
try:
    addresses = {
        ipaddress.ip_address(item[4][0])
        for item in socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    }
except OSError as exc:
    raise SystemExit(f"{hostname} does not resolve: {exc}")

if not addresses or any(not address.is_global for address in addresses):
    raise SystemExit(f"{hostname} must resolve exclusively to global addresses: {sorted(map(str, addresses))}")
PY
}
assert_public_fqdn "$ALLOWED_TEST_FQDN"
assert_public_fqdn "$BLOCKED_TEST_FQDN"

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

expect_proxy_403() {
  local mode="$1"
  local label="$2"
  shift 2
  local output
  if output="$("$@" --write-out 

echo "[3/7] Verify approved HTTPS FQDN"
probe_allowed_https
echo "PASS: approved HTTPS FQDN reached an HTTP endpoint"

echo "[4/7] Verify unapproved FQDN is denied"
expect_proxy_403 connect "unapproved FQDN" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" \
  "https://$BLOCKED_TEST_FQDN/"

echo "[5/7] Verify IP-literal metadata destination is denied"
expect_proxy_403 connect "metadata IP literal" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" \
  "https://169.254.169.254/"

echo "[6/7] Verify non-HTTPS URL is denied"
expect_proxy_403 http "plain HTTP URL" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" \
  "http://$ALLOWED_TEST_FQDN/"

echo "[7/7] Verify CONNECT to a non-443 port is denied"
expect_proxy_403 connect "non-443 CONNECT" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" \
  "https://$ALLOWED_TEST_FQDN:444/"

echo "PASS: automated Squid configuration and basic live-proxy checks completed."
echo "NOTE: DNS rebinding, IPv6 edge cases, redirects, direct-egress isolation,"
echo "      worker/container namespaces, and restart/cache-expiry tests remain manual gates."
\\nCONNECT=%{http_connect} HTTP=%{http_code}\\n' 2>&1)"; then
    echo "FAIL: proxy unexpectedly allowed $label" >&2
    return 1
  fi
  case "$mode" in
    connect)
      if ! grep -Fq 'CONNECT=403' <<<"$output"; then
        echo "FAIL: $label did not receive HTTP 403 on the proxy CONNECT handshake" >&2
        echo "$output" >&2
        return 1
      fi
      ;;
    http)
      if ! grep -Fq 'CONNECT=000 HTTP=403' <<<"$output"; then
        echo "FAIL: $label did not receive HTTP 403 from the plain-HTTP proxy request" >&2
        echo "$output" >&2
        return 1
      fi
      ;;
    *)
      echo "Invalid denial mode: $mode" >&2
      return 2
      ;;
  esac
  echo "PASS: proxy explicitly denied $label with HTTP 403"
}

echo "[3/7] Verify approved HTTPS FQDN"
probe_allowed_https
echo "PASS: approved HTTPS FQDN reached an HTTP endpoint"

echo "[4/7] Verify unapproved FQDN is denied"
expect_proxy_403 "unapproved FQDN" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" \
  "https://$BLOCKED_TEST_FQDN/"

echo "[5/7] Verify IP-literal metadata destination is denied"
expect_proxy_403 "metadata IP literal" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" \
  "https://169.254.169.254/"

echo "[6/7] Verify non-HTTPS URL is denied"
expect_proxy_403 "plain HTTP URL" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" \
  "http://$ALLOWED_TEST_FQDN/"

echo "[7/7] Verify CONNECT to a non-443 port is denied"
expect_proxy_403 "non-443 CONNECT" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" \
  "https://$ALLOWED_TEST_FQDN:444/"

echo "PASS: automated Squid configuration and basic live-proxy checks completed."
echo "NOTE: DNS rebinding, IPv6 edge cases, redirects, direct-egress isolation,"
echo "      worker/container namespaces, and restart/cache-expiry tests remain manual gates."
