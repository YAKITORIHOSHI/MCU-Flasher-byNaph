"""Offline HTTP URL recognition for the serial display and device address field."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from ipaddress import ip_address, ip_network, IPv6Address
import re
from urllib.parse import urlsplit, urlunsplit

from src.modules.sketch_tool_assets import ASSET_ROOT


Origin = tuple[str, str, int]
MAX_URL_LENGTH = 4096
DEFAULT_PORT = {"http": 80, "https": 443}
_DEVICE_NETWORKS = tuple(ip_network(network) for network in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "fc00::/7", "fe80::/10",
))
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
_BAD_CHAR = re.compile(r"[\s\x00-\x1f\x7f\\<>\"']")
_FULL_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*://", re.IGNORECASE)
_BARE_IPV6 = re.compile(r"[0-9a-f]*:[0-9a-f:.]*:[0-9a-f:.]*\Z", re.IGNORECASE)
_IPV6_AUTHORITY = re.compile(r"\[[0-9a-f:.]+\](?::[0-9]+)?\Z", re.IGNORECASE)
_TOKEN_CHAR = r'''[^\s"'<>`{}|\\^\x00-\x1f\x7f]'''
_LINK = re.compile(
    r"(?<![\w@./%+\\-])(?:"
    rf"(?:[a-z][a-z0-9+.-]*://|www\.){_TOKEN_CHAR}+"
    rf"|(?:\[[0-9a-f:.]+\]|[\w-]+\.[\w-]+|[0-9a-f]*:[0-9a-f:.]*:[0-9a-f:.]*){_TOKEN_CHAR}*)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Address:
    url: str
    origin: Origin
    on_local_network: bool
    public: bool
    device_ip: bool


@dataclass(frozen=True)
class SerialLink:
    start: int
    end: int
    address: Address
    opens_viewer: bool


@lru_cache(maxsize=1)
def public_suffixes():
    try:
        data = (ASSET_ROOT / "iana-tlds.txt").read_text(encoding="ascii")
    except (OSError, UnicodeError):
        return frozenset()
    return frozenset(line.lower() for line in data.splitlines() if line and not line.startswith("#"))


def parse_address(text: str) -> Address | None:
    """Normalize browser addresses without looking up hostnames or guessing protocol from DNS."""
    if not text or len(text) > MAX_URL_LENGTH or _BAD_CHAR.search(text):
        return None
    explicit = _FULL_SCHEME.match(text) is not None
    if not explicit and _BARE_IPV6.fullmatch(text):
        try:
            text = f"[{IPv6Address(text).compressed}]"
        except ValueError:
            return None
    try:
        split = urlsplit(text if explicit else f"//{text}")
        if not split.hostname or "@" in split.netloc or "%" in split.netloc:
            return None
        if "[" in split.netloc or "]" in split.netloc:
            if not _IPV6_AUTHORITY.fullmatch(split.netloc):
                return None
        elif split.netloc.endswith(":"):
            return None
        port = split.port
        host = split.hostname.rstrip(".").encode("idna").decode("ascii").lower()
    except (ValueError, UnicodeError):
        return None
    if port == 0 or (explicit and split.scheme not in DEFAULT_PORT):
        return None

    try:
        ip = ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if ip.is_unspecified or ip.is_multicast or str(ip) == "255.255.255.255":
            return None
        host = ip.compressed
        local = any(ip in network for network in _DEVICE_NETWORKS)
        public = ip.is_global
        authority = f"[{host}]" if ip.version == 6 else host
    else:
        labels = host.split(".")
        last = labels[-1]
        if (len(host) > 253 or any(not _HOST_LABEL.fullmatch(label) for label in labels)
                or last.isdigit() or re.fullmatch(r"0x[0-9a-f]+", last)):
            return None
        local = host.endswith((".local", ".home.arpa"))
        public = len(labels) > 1 and not local and last in public_suffixes()
        authority = host

    scheme = split.scheme if explicit else ("https" if public and ip is None else "http")
    if port is not None:
        authority = f"{authority}:{port}"
    url = urlunsplit((scheme, authority, split.path or "/", split.query, split.fragment))
    # Use literal, usable LAN addresses in the embedded browser. A hostname
    # can change its destination through DNS, and IPv6 link-local URLs need a scope.
    device_ip = ip is not None and local and not (ip.version == 6 and ip.is_link_local)
    return Address(url, (scheme, host, port if port is not None else DEFAULT_PORT[scheme]), local, public, device_ip)


def _trim(text: str) -> str:
    end = len(text)
    pairs = {"(": ")", "[": "]"}
    excess = {close: text.count(close) - text.count(opener) for opener, close in pairs.items()}
    while end:
        char = text[end - 1]
        if char not in ".,;:!?*" and excess.get(char, 0) <= 0:
            break
        if char == ":" and _BARE_IPV6.fullmatch(text[:end]):
            break
        if char in excess:
            excess[char] -= 1
        end -= 1
    return text[:end]


def find_links(text: str):
    """Yield spans without replacing or adding characters to device output."""
    for match in _LINK.finditer(text):
        raw = match[0]
        if len(raw) > MAX_URL_LENGTH:
            continue
        trimmed = _trim(raw)
        address = parse_address(trimmed)
        if address is None:
            continue
        if address.on_local_network or address.public:
            yield SerialLink(match.start(), match.start() + len(trimmed), address, address.device_ip)
