#!/usr/bin/env bash
set -Eeuo pipefail

: "${ALLOWED_TEST_FQDN:?Set ALLOWED_TEST_FQDN to an exact FQDN present in the deployed allowlist}"
: "${BLOCKED_TEST_FQDN:?Set BLOCKED_TEST_FQDN to a resolvable FQDN absent from the allowlist}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SOURCE_CONFIG="$ROOT/deploy/egress-proxy/squid.conf"
ALLOWLIST="$ROOT/deploy/egress-proxy/allowed_domains.example.txt"
SQUID_BIN="${SQUID_BIN:-squid}"
TMP_DIR="$(mktemp -d)"
SQUID_PID=""

# Use a dedicated ephemeral loopback port so package-managed Squid cannot
# satisfy probes intended for this isolated test process.
TEST_PORT="$(python3 - <<'PY'
import socket
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    print(sock.getsockname()[1])
PY
)"
PROXY_URL="http://127.0.0.1:$TEST_PORT"
TEST_ALLOWLIST="$TMP_DIR/allowed_domains.txt"

cleanup() {
  if [[ -n "$SQUID_PID" ]] && kill -0 "$SQUID_PID" 2>/dev/null; then
    if [[ "$EUID" -eq 0 ]]; then
      kill "$SQUID_PID" 2>/dev/null || true
    else
      sudo kill "$SQUID_PID" 2>/dev/null || true
    fi
    wait "$SQUID_PID" 2>/dev/null || true
  fi
  if [[ -f "$TMP_DIR/squid.log" ]]; then
    echo "--- Squid runtime log ---"
    cat "$TMP_DIR/squid.log"
  fi
  rm -rf "$TMP_DIR"
}
trap cleanup EXIT

for command in "$SQUID_BIN" curl python3 grep; do
  command -v "$command" >/dev/null 2>&1 || {
    echo "Missing required command: $command" >&2
    exit 2
  }
done

# Run an isolated loopback-only test instance using the same policy rules.
# The temporary allowlist contains only the selected approved test hostname.
# No container engine or privileged network namespace is required.
python3 - "$ALLOWED_TEST_FQDN" <<'PY'
import ipaddress
import re
import sys

hostname = sys.argv[1]
if not re.fullmatch(r"(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\\.)+[A-Za-z]{2,63}", hostname):
    raise SystemExit("ALLOWED_TEST_FQDN must be a valid exact DNS hostname")
try:
    ipaddress.ip_address(hostname)
except ValueError:
    pass
else:
    raise SystemExit("ALLOWED_TEST_FQDN must be a hostname, not an IP literal")
PY
printf '%s\\n' "$ALLOWED_TEST_FQDN" > "$TEST_ALLOWLIST"
TEST_CONFIG="$TMP_DIR/squid.conf"
sed \\
  -e "s|http_port 0.0.0.0:3128|http_port 127.0.0.1:$TEST_PORT|" \\
  -e 's|acl dang_clients src 172.30.0.0/16|acl dang_clients src 127.0.0.1/32|' \\
  -e "s|/etc/squid/allowed_domains.txt|$TEST_ALLOWLIST|" \\
  "$SOURCE_CONFIG" > "$TEST_CONFIG"
cat >> "$TEST_CONFIG" <<EOF
cache_log $TMP_DIR/cache.log
access_log stdio:$TMP_DIR/access.log
pid_filename $TMP_DIR/squid.pid
coredump_dir $TMP_DIR
EOF
chmod 777 "$TMP_DIR"

run_squid() {
  if [[ "$EUID" -eq 0 ]]; then
    "$SQUID_BIN" "$@"
  else
    sudo "$SQUID_BIN" "$@"
  fi
}

echo "[1/7] Validate Squid configuration with the installed native Squid binary"
run_squid -k parse -f "$TEST_CONFIG"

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

echo "[3/7] Start isolated loopback Squid runtime"
if [[ "$EUID" -eq 0 ]]; then
  "$SQUID_BIN" -N -d1 -f "$TEST_CONFIG" > "$TMP_DIR/squid.log" 2>&1 &
else
  sudo "$SQUID_BIN" -N -d1 -f "$TEST_CONFIG" > "$TMP_DIR/squid.log" 2>&1 &
fi
SQUID_PID=$!

ready=false
for attempt in $(seq 1 30); do
  result="$(curl --silent --output /dev/null --write-out '%{http_connect} %{http_code}' \
    --connect-timeout 2 --max-time 5 \
    --proxy "$PROXY_URL" --noproxy "" "https://$ALLOWED_TEST_FQDN/" || true)"
  connect_status="${result%% *}"
  http_status="${result##* }"
  if [[ "$connect_status" == "200" && "$http_status" =~ ^[1-5][0-9][0-9]$ ]]; then
    ready=true
    break
  fi
  sleep 2
done
if [[ "$ready" != true ]]; then
  echo "Squid did not become ready" >&2
  cat "$TMP_DIR/squid.log" >&2 || true
  exit 1
fi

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

echo "[4/7] Verify approved HTTPS FQDN"
probe_allowed_https
echo "PASS: approved HTTPS FQDN reached an HTTP endpoint"

echo "[5/7] Verify unapproved FQDN and metadata IP literal are denied"
expect_proxy_403 connect "unapproved FQDN" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" --noproxy "" \
  "https://$BLOCKED_TEST_FQDN/"
expect_proxy_403 connect "metadata IP literal" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" --noproxy "" \
  "https://169.254.169.254/"

echo "[6/7] Verify non-HTTPS URL is denied"
expect_proxy_403 http "plain HTTP URL" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" --noproxy "" \
  "http://$ALLOWED_TEST_FQDN/"

echo "[7/7] Verify CONNECT to a non-443 port is denied"
expect_proxy_403 connect "non-443 CONNECT" curl --silent --show-error --fail \
  --connect-timeout 5 --max-time 15 --proxy "$PROXY_URL" --noproxy "" \
  "https://$ALLOWED_TEST_FQDN:444/"

echo "PASS: native Squid configuration and live-proxy checks completed."
echo "NOTE: DNS rebinding, IPv6 edge cases, redirects, direct-egress isolation,"
echo "      cloud worker namespaces, and restart/cache-expiry tests remain manual gates."
