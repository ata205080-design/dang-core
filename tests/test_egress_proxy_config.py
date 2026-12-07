import re
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
PROXY_CONFIG = ROOT / "deploy" / "egress-proxy" / "squid.conf"
ALLOWLIST_TEMPLATE = ROOT / "deploy" / "egress-proxy" / "allowed_domains.example.txt"
EXACT_FQDN = re.compile(
    r"(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}"
)


def test_egress_proxy_policy_is_default_deny_and_https_only():
    config = PROXY_CONFIG.read_text(encoding="utf-8")
    assert "http_access deny !CONNECT" in config
    assert "acl SSL_ports port 443" in config
    assert "http_access deny CONNECT !SSL_ports" in config
    assert "http_access deny forbidden_dst" in config
    assert "http_access deny all" in config
    assert "http_access allow dang_clients allowed_domains" in config


def test_egress_proxy_access_rules_preserve_fail_closed_order():
    config = PROXY_CONFIG.read_text(encoding="utf-8")
    access_rules = [
        line.strip()
        for line in config.splitlines()
        if line.strip().startswith("http_access ")
    ]
    assert access_rules == [
        "http_access deny !CONNECT",
        "http_access deny CONNECT !SSL_ports",
        "http_access deny to_localhost",
        "http_access deny to_linklocal",
        "http_access deny forbidden_zero_network",
        "http_access deny forbidden_dst",
        "http_access allow dang_clients allowed_domains",
        "http_access deny all",
    ]


def test_egress_proxy_listener_and_cache_policy_remain_restricted():
    config = PROXY_CONFIG.read_text(encoding="utf-8")
    assert "http_port 0.0.0.0:3128" in config
    assert "cache deny all" in config
    assert 'acl allowed_domains dstdomain "/etc/squid/allowed_domains.txt"' in config


def test_allowed_https_probe_requires_successful_proxy_connect():
    script = (ROOT / "scripts" / "validate_egress_proxy.sh").read_text(encoding="utf-8")
    workflow = (ROOT / ".github" / "workflows" / "squid-egress-runtime.yml").read_text(
        encoding="utf-8"
    )
    assert "%{http_connect} %{http_code}" in script
    assert '[[ "$connect_status" == "200" ]]' in script
    assert "response_code=" in workflow
    assert '[[ "$response_code" =~ ^[1-5][0-9][0-9]$ ]]' in workflow


def test_egress_proxy_blocks_private_reserved_and_metadata_address_ranges():
    config = PROXY_CONFIG.read_text(encoding="utf-8")
    required_ranges = (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "::/128",
        "::1/128",
        "64:ff9b::/96",
        "100::/64",
        "2001::/23",
        "2001:db8::/32",
        "2002::/16",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
    )
    for network in required_ranges:
        assert network in config
    active_config = [
        line.strip()
        for line in config.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert all("::ffff:0:0/96" not in line for line in active_config)


def test_egress_proxy_allowlist_template_has_no_preapproved_hosts():
    entries = [
        line.strip()
        for line in ALLOWLIST_TEMPLATE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert entries == []


def test_egress_proxy_allowlist_entries_are_exact_fqdns_only():
    entries = [
        line.strip()
        for line in ALLOWLIST_TEMPLATE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    for entry in entries:
        assert entry == entry.lower()
        assert EXACT_FQDN.fullmatch(entry), f"Not an exact normalized FQDN: {entry}"


@pytest.mark.parametrize("fqdn", ["example.com", "api.example.co.uk", "a-b.example.io"])
def test_egress_proxy_accepts_exact_fqdn_syntax(fqdn):
    assert EXACT_FQDN.fullmatch(fqdn)


@pytest.mark.parametrize(
    "value",
    [
        "*.example.com",
        ".example.com",
        "https://example.com",
        "example.com/path",
        "example",
        "-bad.example.com",
        "bad-.example.com",
        "example.com:443",
        "example..com",
        "example.com.",
    ],
)
def test_egress_proxy_rejects_wildcards_and_non_fqdn_allowlist_values(value):
    assert not EXACT_FQDN.fullmatch(value)


def test_proxy_denial_probe_requires_explicit_403_for_each_protocol_mode():
    script = (ROOT / "scripts" / "validate_egress_proxy.sh").read_text(encoding="utf-8")

    assert 'case "$mode" in' in script
    assert "connect)" in script
    assert "grep -Fq 'CONNECT=403'" in script
    assert "http)" in script
    assert "grep -Fq 'CONNECT=000 HTTP=403'" in script
    assert "Invalid denial mode:" in script


def test_all_denial_probes_use_the_expected_protocol_mode():
    script = (ROOT / "scripts" / "validate_egress_proxy.sh").read_text(encoding="utf-8")

    assert 'expect_proxy_403 connect "unapproved FQDN"' in script
    assert 'expect_proxy_403 connect "metadata IP literal"' in script
    assert 'expect_proxy_403 http "plain HTTP URL"' in script
    assert 'expect_proxy_403 connect "non-443 CONNECT"' in script
