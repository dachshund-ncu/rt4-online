"""One direct-peer and browser boundary around both integrated WSGI apps."""

from dataclasses import dataclass
from ipaddress import ip_address, ip_network
import re
import socket
from urllib.parse import urlsplit

import psutil
from werkzeug.wrappers import Response


def authority(address, port):
    host = f"[{address}]" if ":" in address else address
    return host if port == 80 else f"{host}:{port}"


def dns_names(value):
    if value is None:
        return ()
    names = []
    for position, item in enumerate(value.split(","), 1):
        # Strip spaces only. Tabs and other controls are invalid even at the edges.
        name = item.strip(" ")
        labels = name.split(".")
        # Browsers interpret a decimal or hexadecimal final label as an IPv4 candidate.
        if (len(name) > 253 or not name.isascii()
                or any(not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
                       for label in labels)
                or re.fullmatch(r"[0-9]+|0[xX][a-fA-F0-9]*", labels[-1])):
            raise ValueError(f"Invalid --allowed-hosts (RT4_ARCHIVE_ALLOWED_HOSTS) entry {position}. "
                             "Use comma-separated ASCII DNS names without wildcards, IPs, ports or URLs.")
        names.append(name.lower())
    return tuple(dict.fromkeys(names))


@dataclass(frozen=True)
class Listener:
    host: str
    port: int | None
    interface_hosts: tuple[str, ...]
    networks: tuple
    allowed_hosts: tuple[str, ...] = ()

    @property
    def hosts(self):
        return self.interface_hosts + self.allowed_hosts

    @classmethod
    def configure(cls, host, port, allow_network=False, cidrs=None, allowed_hosts=None):
        if not 1 <= port <= 65535:
            raise ValueError("Port must be between 1 and 65535.")
        try:
            address = ip_address("127.0.0.1" if host == "localhost" else host)
        except ValueError:
            raise ValueError("Use a literal interface IP address or localhost.") from None
        if not address.is_loopback and not allow_network:
            raise ValueError("--integrated requires a loopback host unless --allow-network is explicit.")
        if address.is_multicast or "%" in host or (address.version == 6 and
                (address.is_unspecified or address.ipv4_mapped)):
            raise ValueError("Use a unicast interface IP address or 0.0.0.0.")
        networks = []
        if cidrs is not None:
            if not allow_network:
                raise ValueError("--allowed-cidrs requires --allow-network.")
            for item in cidrs.split(","):
                try:
                    prefix, bits = item.strip().split("/")
                    if not bits.isdecimal() or "%" in prefix:
                        raise ValueError
                    network = ip_network(f"{prefix}/{bits}")
                    if network.version != address.version:
                        raise ValueError
                except ValueError:
                    raise ValueError("Use comma-separated CIDR networks matching the listener's IP family "
                                     "(for example 192.168.10.0/24).") from None
                networks.append(network)

        # 0.0.0.0 is a bind instruction, never a wildcard Host permission.
        if address.is_unspecified:
            hosts = sorted({a.address for interface in psutil.net_if_addrs().values()
                            for a in interface if a.family == socket.AF_INET},
                           key=lambda value: (value != "127.0.0.1", value))
        else:
            hosts = [str(address)]
        if address.is_loopback or address.is_unspecified:
            hosts.append("localhost")
        names = tuple(name for name in dns_names(allowed_hosts) if name not in hosts)
        return cls(str(address), port, tuple(hosts), tuple(networks), names)

    def permits(self, peer):
        if ip_address(self.host).is_loopback and not peer.is_loopback:
            return False
        return not self.networks or any(peer in network for network in self.networks)

    def probe_address(self):
        for host in self.interface_hosts:
            if host != "localhost" and self.permits(ip_address(host)):
                return host
        raise ValueError("The readiness probe needs an allowed local address. Include the bound address "
                         "in RT4_ARCHIVE_ALLOWED_CIDRS (127.0.0.1/32 works for 0.0.0.0).")

    def protect(self, app):
        def guarded(environ, start_response):
            # Waitress runs without a trusted proxy. Never consult forwarded headers.
            try:
                peer = ip_address(environ.get("REMOTE_ADDR", ""))
            except ValueError:
                return Response("Invalid peer.", 403)(environ, start_response)
            if not self.permits(peer):
                return Response("Client network denied.", 403)(environ, start_response)
            # The CLI pins the port. A directly constructed loopback WSGI app
            # gets it from the server, independently of the HTTP Host field.
            port = self.port or int(environ["SERVER_PORT"])
            host = environ.get("HTTP_HOST", "")
            if not host.isascii():
                return Response("Invalid Host.", 400)(environ, start_response)
            host = host.lower()
            if port == 80:
                host = host.removesuffix(":80")
            name = next((name for name in self.hosts if host == authority(name, port)), None)
            if name is None:
                return Response("Invalid Host.", 400)(environ, start_response)
            local_only = name == "localhost" or (name in self.interface_hosts and name.startswith("127."))
            if local_only and not peer.is_loopback:
                return Response("Invalid Host.", 400)(environ, start_response)
            if not same_origin(environ, host):
                return Response("Cross-origin request denied.", 403)(environ, start_response)
            # Werkzeug also checks TRUSTED_HOSTS, using a case-sensitive comparison.
            if name in self.allowed_hosts:
                environ["HTTP_HOST"] = host

            def headers(status, values, exc_info=None):
                values.extend([("Content-Security-Policy", "frame-ancestors 'self'"),
                               ("X-Content-Type-Options", "nosniff"),
                               ("Referrer-Policy", "same-origin")])
                return start_response(status, values, exc_info)

            return app(environ, headers)
        return guarded


def same_origin(environ, host):
    if environ.get("HTTP_SEC_FETCH_SITE", "none") not in ("same-origin", "none"):
        return False
    expected = {"http://" + host}
    if ":" not in host or host.endswith("]"):
        expected.add("http://" + host + ":80")
    if "HTTP_ORIGIN" in environ and environ["HTTP_ORIGIN"].lower() not in expected:
        return False
    if "HTTP_REFERER" in environ:
        try:
            ref = urlsplit(environ["HTTP_REFERER"])
        except ValueError:
            return False
        if f"{ref.scheme}://{ref.netloc.lower()}" not in expected:
            return False
    return True


def flag_networks(cidrs):
    """None leaves admission to Listener. An explicit list can only narrow it."""
    if cidrs is None:
        return None
    try:
        networks = []
        for item in cidrs.split(","):
            address, prefix = item.strip().split("/")
            if not prefix.isdecimal() or "%" in address:
                raise ValueError
            network = ip_network(f"{address}/{prefix}")
            if not network.prefixlen:
                raise ValueError
            networks.append(network)
        return tuple(networks)
    except (AttributeError, TypeError, ValueError):
        raise ValueError("Use comma-separated CIDRs with nonzero prefixes in RT4_ARCHIVE_FLAG_WRITE_CIDRS "
                         "(--flag-write-cidrs), or omit the setting.") from None
