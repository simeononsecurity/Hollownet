"""Address plan: which address each simulated host answers on.

real mode      hosts that were crawled keep the public addresses they had on
               the real internet. Captures and DNS answers then look like the
               real thing. Use only on a network with no path to the internet.
reserved mode  every host gets an address from benchmark ranges that never
               route on the internet (default 198.18.0.0/15). Safe anywhere.

The plan feeds the DNS responder (`serve --address-plan`), the local routes
on the service host, and later the router configs.
"""
from __future__ import annotations

import ipaddress
import json
from pathlib import Path

RESERVED_POOLS = ["198.18.0.0/15"]


def build(packs_dir: Path, mode: str = "real", pools: list[str] | None = None) -> dict:
    hosts: dict[str, str] = {}
    if mode == "real":
        for manifest in sorted(Path(packs_dir).glob("*/manifest.json")):
            try:
                addresses = json.loads(manifest.read_text()).get("addresses", {})
            except (ValueError, OSError):
                continue
            for host, found in addresses.items():
                if found and ipaddress.ip_address(found[0]).is_global:
                    hosts.setdefault(host.lower(), found[0])
    elif mode != "reserved":
        raise ValueError("mode must be real or reserved")
    pools = pools or RESERVED_POOLS
    # Routes: what the service host must answer for and what routers announce.
    nets = [ipaddress.ip_network(p) for p in pools]
    nets += [ipaddress.ip_network(f"{a}/24", strict=False) for a in hosts.values()]
    routes = [str(n) for n in ipaddress.collapse_addresses(sorted(set(nets), key=lambda n: (int(n.network_address), n.prefixlen)))]
    return {"mode": mode, "pools": pools, "hosts": dict(sorted(hosts.items())), "routes": routes}


def route_commands(plan: dict) -> list[str]:
    """Commands that make a Linux service host accept traffic for every planned address."""
    return [f"ip route replace local {route} dev lo" for route in plan["routes"]]
