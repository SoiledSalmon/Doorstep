"""Resolve a rate-limit source across the local nginx and tunnel listeners."""
from asyncio import get_running_loop
from ipaddress import ip_address


def normalized(value):
    try:
        parsed = ip_address(value)
        return str((getattr(parsed, "ipv4_mapped", None) or parsed))
    except ValueError:
        return None


async def client_address(request):
    peer = normalized(request.client.host) if request.client else None
    proxied = normalized(request.headers.get("X-Doorstep-Client-IP"))
    if not peer or not proxied:
        return peer or "-"
    try:
        console = await get_running_loop().getaddrinfo("console", None)
    except OSError:
        return peer
    return proxied if any(normalized(item[4][0]) == peer for item in console) else peer
