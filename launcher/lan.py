"""Find IPv4 addresses shown by the opt-in LAN launcher."""

from ipaddress import IPv4Address, IPv4Network
import socket


def access_urls(port):
    try:
        interfaces = socket.getaddrinfo(socket.gethostname(), port, socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        return []
    addresses = sorted({IPv4Address(entry[4][0]) for entry in interfaces})
    # VPNs using fake-IP DNS often register a benchmark address beside the WLAN address.
    benchmark = IPv4Network("198.18.0.0/15")
    return [f"http://{ip}:{port}" for ip in addresses
            if not (ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip in benchmark)]
