"""Generate a routed topology from an address plan.

The address plan (from `hollownet plan`) says which address each site answers
on. This builds a small internet in front of the Hollownet service: a client
network, transit networks, and content networks, with eBGP between them, so a
bot's traffic crosses several hops and distinct autonomous systems before it
reaches a site.

Output is one FRR configuration per router plus an interfaces file, written to
a directory. The same files drive FRR containers (docker compose) and FRR on a
VM, so the simulation is identical in both. Forwarding is the Linux kernel's;
FRR only distributes the routes.
"""
from __future__ import annotations

import ipaddress
import json
from dataclasses import dataclass, field
from pathlib import Path

# Private AS range for the simulation. These never appear on the real internet.
AS_BASE = 64512
# Point-to-point links between routers come from here.
LINK_POOL = ipaddress.ip_network("10.255.0.0/16")


@dataclass
class Router:
    name: str
    asn: int
    role: str                       # edge, transit, or content
    loopback: str
    links: dict[str, str] = field(default_factory=dict)      # peer name -> local address/peer address
    networks: list[str] = field(default_factory=list)        # prefixes this router originates
    peers: list[tuple[str, int, str]] = field(default_factory=list)   # peer name, peer asn, peer address


def _collapse(addresses: list[str]) -> list[ipaddress.IPv4Network]:
    nets = {ipaddress.ip_network(f"{a}/24", strict=False) for a in addresses}
    return list(ipaddress.collapse_addresses(sorted(nets, key=lambda n: int(n.network_address))))


def build(plan: dict, service_ip: str, transit_count: int = 3, content_count: int = 4) -> dict:
    """Plan a topology. Returns routers, links, and the client default route."""
    hosts = plan.get("hosts", {})
    content_prefixes = _collapse(list(hosts.values())) or [ipaddress.ip_network(p) for p in plan["pools"]]
    links = LINK_POOL.subnets(new_prefix=30)
    routers: dict[str, Router] = {}

    def loopback(index: int) -> str:
        return f"10.254.0.{index + 1}"

    # One edge router faces the clients and hands out a default route.
    edge = Router("edge", AS_BASE, "edge", loopback(0), networks=["0.0.0.0/0"])
    routers["edge"] = edge
    index = 1
    transits = []
    for t in range(transit_count):
        name = f"transit{t + 1}"
        routers[name] = Router(name, AS_BASE + index, "transit", loopback(index))
        transits.append(name)
        index += 1
    contents = []
    # Spread the content prefixes across the content routers.
    buckets: list[list[str]] = [[] for _ in range(max(content_count, 1))]
    for n, prefix in enumerate(content_prefixes):
        buckets[n % len(buckets)].append(str(prefix))
    for c in range(content_count):
        name = f"content{c + 1}"
        routers[name] = Router(name, AS_BASE + index, "content", loopback(index), networks=buckets[c])
        contents.append(name)
        index += 1

    def connect(a: str, b: str):
        net = next(links)
        first, second = list(net.hosts())[:2]
        routers[a].links[b] = f"{first}/30"
        routers[b].links[a] = f"{second}/30"
        routers[a].peers.append((b, routers[b].asn, str(second)))
        routers[b].peers.append((a, routers[a].asn, str(first)))

    # Edge peers with every transit; every transit peers with every content.
    for t in transits:
        connect("edge", t)
    for t in transits:
        for c in contents:
            connect(t, c)

    client_net = ipaddress.ip_network("10.9.0.0/24")
    return {
        "as_base": AS_BASE,
        "service_ip": service_ip,
        "client_network": str(client_net),
        "client_gateway": str(list(client_net.hosts())[0]),
        "routers": {name: _as_dict(r) for name, r in routers.items()},
    }


def _as_dict(r: Router) -> dict:
    return {"name": r.name, "asn": r.asn, "role": r.role, "loopback": r.loopback,
            "links": r.links, "networks": r.networks, "peers": r.peers}


def frr_config(router: dict, service_ip: str) -> str:
    """One frr.conf for a router. Content routers route their prefixes to the service."""
    lines = ["frr version 10.0", "frr defaults traditional", f"hostname {router['name']}",
             "log stdout", "!"]
    lines.append(f"router bgp {router['asn']}")
    lines.append(f" bgp router-id {router['loopback']}")
    lines.append(" no bgp ebgp-requires-policy")
    for net in router["networks"]:
        lines.append(f" network {net}")
    for peer_name, peer_asn, peer_addr in router["peers"]:
        lines.append(f" neighbor {peer_addr} remote-as {peer_asn}")
        lines.append(f" neighbor {peer_addr} description {peer_name}")
    lines.append("!")
    # Content routers send their advertised prefixes to the Hollownet service.
    for net in router["networks"]:
        if net != "0.0.0.0/0":
            lines.append(f"ip route {net} {service_ip}")
    lines.append("!")
    return "\n".join(lines) + "\n"


def write(topology: dict, out_dir: Path) -> list[str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, router in topology["routers"].items():
        folder = out / name
        folder.mkdir(exist_ok=True)
        (folder / "frr.conf").write_text(frr_config(router, topology["service_ip"]))
        (folder / "daemons").write_text("bgpd=yes\nzebra=yes\n")
        written.append(str(folder / "frr.conf"))
    (out / "topology.json").write_text(json.dumps(topology, indent=1))
    return written
