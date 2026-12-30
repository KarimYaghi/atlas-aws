"""IP / CIDR helpers for the reachability engine (spec 3.2.3 CIDR matching).

All pure functions over the stdlib `ipaddress` module. IPv4 only in v1 —
IPv6 is an explicit UNKNOWN reason handled by the caller, so anything here
that is handed an IPv6 literal raises and the caller degrades to unknown.
"""

from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network, ip_address, ip_network


def parse_network(cidr: str) -> IPv4Network | None:
    """Parse a CIDR (or bare host) into an IPv4Network, or None if not IPv4.

    Accepts ``0.0.0.0/0``, ``10.0.0.0/24``, and bare addresses (treated /32).
    Returns None for IPv6, prefix-list ids, or anything unparseable — the
    engine must never guess on data it can't read.
    """
    text = cidr.strip()
    if not text or ("/" not in text and _looks_non_ip(text)):
        return None
    try:
        net = ip_network(text, strict=False)
    except ValueError:
        return None
    if not isinstance(net, IPv4Network):
        return None
    return net


def parse_host(ip: str) -> IPv4Address | None:
    try:
        addr = ip_address(ip.strip())
    except ValueError:
        return None
    return addr if isinstance(addr, IPv4Address) else None


def host_network(ip: str) -> IPv4Network | None:
    """A single host address as a /32 network."""
    addr = parse_host(ip)
    return IPv4Network((addr, 32)) if addr is not None else None


def cidr_contains(rule_cidr: str, target: IPv4Network) -> bool:
    """True if ``rule_cidr`` fully contains ``target`` (target is a subnet of it).

    Used for SG/NACL CIDR rules: a rule permitting 10.0.0.0/16 covers a target
    host 10.0.1.5/32 and a target subnet 10.0.1.0/24, but NOT a broader network.
    """
    net = parse_network(rule_cidr)
    if net is None:
        return False
    return target.subnet_of(net)


def networks_overlap(a: str, b: IPv4Network) -> bool:
    net = parse_network(a)
    if net is None:
        return False
    return net.overlaps(b)


def longest_prefix_match[T](
    target: IPv4Network, routes: list[tuple[str, T]]
) -> tuple[str, T] | None:
    """Classic route selection: among routes whose CIDR contains ``target``,
    return the one with the longest prefix (most specific). None if no match.

    ``routes`` is ``[(destination_cidr, payload)]``; the payload rides along so
    the caller gets the winning route's target/state without a second lookup.
    """
    best: tuple[str, T] | None = None
    best_len = -1
    for cidr, payload in routes:
        net = parse_network(cidr)
        if net is None:
            continue
        if target.subnet_of(net) and net.prefixlen > best_len:
            best = (cidr, payload)
            best_len = net.prefixlen
    return best


def _looks_non_ip(text: str) -> bool:
    # bare tokens with no dot/colon (prefix-list ids like "pl-123") are not IPs
    return "." not in text and ":" not in text
