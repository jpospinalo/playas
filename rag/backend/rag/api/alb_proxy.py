"""Resolve the client address from an ALB configured to append its last hop."""

from ipaddress import IPv4Network, IPv6Network, ip_address, ip_network

from starlette.types import ASGIApp, Receive, Scope, Send


def alb_proxy_networks(value: str) -> tuple[IPv4Network | IPv6Network, ...]:
    if not value:
        return ()
    networks = tuple(ip_network(cidr.strip()) for cidr in value.split(","))
    if any(network.prefixlen == 0 for network in networks):
        raise ValueError("ALB_TRUSTED_PROXY_CIDRS no puede confiar en todas las IP")
    return networks


class AlbClientAddressMiddleware:
    """Use only the address appended by the ALB, even for clients in ALB subnets."""

    def __init__(self, app: ASGIApp, *, networks: tuple[IPv4Network | IPv6Network, ...]) -> None:
        self.app = app
        self.networks = networks

    def _client_address(self, scope: Scope) -> str | None:
        peer = scope.get("client")
        if scope["type"] != "http" or not peer or not self.networks:
            return None
        try:
            peer_address = ip_address(peer[0])
        except ValueError:
            return None
        if not any(peer_address in network for network in self.networks):
            return None

        forwarded = [value for name, value in scope["headers"] if name == b"x-forwarded-for"]
        if len(forwarded) != 1:
            return None
        try:
            last_hop = forwarded[0].rsplit(b",", 1)[-1].strip().decode("ascii")
            if "%" not in last_hop:
                return str(ip_address(last_hop))
        except (UnicodeDecodeError, ValueError):
            pass
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        address = self._client_address(scope)
        if address is not None:
            scope = {**scope, "client": (address, 0)}
        await self.app(scope, receive, send)
