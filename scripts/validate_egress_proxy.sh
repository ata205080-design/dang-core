#!/usr/bin/env bash
set -Eeuo pipefail

: "${SQUID_IMAGE:?Set SQUID_IMAGE to the exact Squid image/version used by the deployment}"
: "${PROXY_URL:?Set PROXY_URL to the private proxy URL, e.g. http://10.20.0.5:3128}"
: "${ALLOWED_TEST_FQDN:?Set ALLOWED_TEST_FQDN to an exact FQDN present in the deployed allowlist}"
: "${BLOCKED_TEST_FQDN:?Set BLOCKED_TEST_FQDN to a resolvable FQDN absent from the allowlist}"
: "${SQUID_CONTAINER_NAME:?Set SQUID_CONTAINER_NAME to the running Canonical Squid container name}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="$ROOT/deploy/egress-proxy/squid.conf"
ALLOWLIST="$ROOT/deploy/egress-proxy/allowed_domains.example.txt"

for command in docker curl python3 grep; do
  command -v "$command" >/dev/null 2>&1 || {
    echo "Missing required command: $command" >&2
    exit 2
  }
done

echo "[1/7] Verify the pinned Canonical Squid rock is running under Pebble"
docker image inspect "$SQUID_IMAGE" --format 'Image ID: {{.Id}}; Entrypoint: {{json .Config.Entrypoint}}'
docker exec "$SQUID_CONTAINER_NAME" pebble services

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
    raise SystemExit(
        f"{hostname} must resolve exclusively to global addresses: "
        f"{sorted(map(str, addresses))}"
    )
PY
}
assert_public_fqdn "$ALLOWED_TEST_FQDN"
assert_public_fqdn "$BLOCKED_TEST_FQDN"

probe_allowed_https() {
  local result connect_status http_status
  result="$(curl --silent --show-error --output /dev/null \
    --write-out '%{http_connect} %{http_code}' --connect-timeout 5 --max-time 20 \
    --proxy "$PROXY_URL" --noproxy "" "https://$ALLOWED_TEST_FQDN/")"
  read -r connect_status http_status <<<"$result"
  [[ "$connect_status" == "200" ]] || {
    echo "Approved HTTPS destination did not complete proxy CONNECT (expected 200, got: $result)" >&2
    return 1
  }
  [[ "$http_status" =~ ^[1-5][0-9][0-9]$ ]] || {
    echo "Approved HTTPS destination returned unexpected origin HTTP status: $http_status" >&2
    return 1
  }
}

expect_proxy_403() {
  local mode="$1"
  local label="$2"
  shift 2
  local output
  if output="$("$@" --write-out '\nCONNECT=%{http_connect} HTTP=%{http_code}\n' 2>&1)"; then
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
expect_proxy_403 connect "unapproved FQDN" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" --noproxy "" \
  "https://$BLOCKED_TEST_FQDN/"

echo "[5/7] Verify IP-literal metadata destination is denied"
expect_proxy_403 connect "metadata IP literal" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" --noproxy "" \
  "https://169.254.169.254/"
expect_proxy_403 connect "IPv4-mapped metadata address" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" --noproxy "" \
  "https://[::ffff:169.254.169.254]/"

echo "[6/7] Verify non-HTTPS URL is denied"
expect_proxy_403 http "plain HTTP URL" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" --noproxy "" \
  "http://$ALLOWED_TEST_FQDN/"

echo "[7/7] Verify CONNECT to a non-443 port is denied"
expect_proxy_403 connect "non-443 CONNECT" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" --noproxy "" \
  "https://$ALLOWED_TEST_FQDN:444/"

echo "PASS: automated Squid configuration and live-proxy checks completed."
echo "NOTE: DNS rebinding, IPv6 edge cases, redirects, direct-egress isolation,"
echo "      worker/container namespaces, and restart/cache-expiry tests remain manual gates."
