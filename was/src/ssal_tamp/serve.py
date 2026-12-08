"""Production launcher: uvicorn on ONE dual-stack socket (IPv4 + IPv6).

`uvicorn --host ::` is IPv6-only, because asyncio sets IPV6_V6ONLY on the sockets it
creates. Railway needs both: its private network (web -> was) is IPv6, while its deploy
healthcheck connects over IPv4. This binds `[::]:PORT` with IPV6_V6ONLY off and hands the
socket to uvicorn, keeping the same options as the compose command.

    python -m ssal_tamp.serve            # PORT (default 8000), FORWARDED_ALLOW_IPS

Only reachable from the platform's private network: there is no public domain on this
service, so trusting X-Forwarded-For from FORWARDED_ALLOW_IPS (the nginx in front) is safe.
"""

import os
import socket

import uvicorn


def dual_stack_socket(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    sock.bind(("::", port))
    sock.set_inheritable(True)
    return sock


def main() -> None:
    port = int(os.environ.get("PORT", "8000"))
    config = uvicorn.Config(
        "ssal_tamp.main:app",
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"),
        server_header=False,
        # nginx writes a masked access log; uvicorn's would contain QR tokens in paths.
        access_log=False,
        timeout_graceful_shutdown=10,
    )
    uvicorn.Server(config).run(sockets=[dual_stack_socket(port)])


if __name__ == "__main__":
    main()
