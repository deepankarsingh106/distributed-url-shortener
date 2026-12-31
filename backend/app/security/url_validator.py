import ipaddress
import re
from urllib.parse import urlsplit

from app.config import get_block_private_urls

ALLOWED_SCHEMES = {"http", "https"}
MAX_URL_LENGTH = 2048
MAX_HOSTNAME_LENGTH = 253

# Matches any '%' not followed by exactly two hexadecimal digits.
MALFORMED_PERCENT_PATTERN = re.compile(r"%(?![0-9A-Fa-f]{2})")
# RFC 1035/1123 hostname label: 1-63 chars, alphanumeric + interior hyphens only.
HOSTNAME_LABEL_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def _check_ip_policy(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    """Reject local, private, link-local, or reserved IP destinations when policy is enabled."""
    # Unwrap IPv4-mapped IPv6 addresses (e.g., ::ffff:127.0.0.1 -> 127.0.0.1).
    target_ip = ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped else ip

    if (
        target_ip.is_loopback
        or target_ip.is_private
        or target_ip.is_link_local
        or target_ip.is_unspecified
        or target_ip.is_reserved
        or target_ip.is_multicast
    ):
        raise ValueError(
            "URLs pointing to private, loopback, link-local, or reserved IP addresses are not allowed."
        )


def _validate_domain_hostname(hostname: str, block_private: bool) -> None:
    """Validate non-IP DNS hostnames."""
    lowered = hostname.lower()
    if block_private and (lowered == "localhost" or lowered.endswith(".localhost")):
        raise ValueError("URLs pointing to localhost are not allowed.")

    if len(hostname) > MAX_HOSTNAME_LENGTH:
        raise ValueError(f"Hostname must not exceed {MAX_HOSTNAME_LENGTH} characters.")

    labels = hostname.split(".")
    if any(not label for label in labels):
        raise ValueError("URL contains a malformed hostname.")

    # Catch invalid numeric dotted strings like "999.999.999.999" that ip_address() rejected.
    if all(label.isdigit() for label in labels):
        raise ValueError("URL contains an invalid IPv4 address.")

    for label in labels:
        if not HOSTNAME_LABEL_PATTERN.fullmatch(label):
            raise ValueError("URL contains a malformed hostname.")


def validate_raw_url(raw_url: str, block_private: bool | None = None) -> str:
    """
    Validate a raw URL string BEFORE Pydantic normalizes or strips characters.

    Preserves valid HTTP/HTTPS paths, query strings, fragments, and valid IPv4/IPv6
    destinations while rejecting control characters, malformed percent encoding,
    malformed hostnames/ports, and (optionally) private/local destinations.
    """
    if not raw_url or not raw_url.strip():
        raise ValueError("original_url must not be empty or whitespace.")

    if raw_url != raw_url.strip():
        raise ValueError("original_url must not contain leading or trailing whitespace.")

    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_url):
        raise ValueError("original_url must not contain control characters.")

    if len(raw_url) > MAX_URL_LENGTH:
        raise ValueError(f"original_url must not exceed {MAX_URL_LENGTH} characters.")

    if MALFORMED_PERCENT_PATTERN.search(raw_url):
        raise ValueError("original_url contains malformed percent encoding.")

    try:
        parsed = urlsplit(raw_url)
    except ValueError as exc:
        raise ValueError("original_url is malformed.") from exc

    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise ValueError("original_url must use the http or https scheme.")

    if not parsed.netloc or "\\" in parsed.netloc or any(ch.isspace() for ch in parsed.netloc):
        raise ValueError("original_url contains a malformed authority or missing hostname.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("original_url contains an invalid port.") from exc

    if port is not None and not (1 <= port <= 65535):
        raise ValueError("original_url port must be between 1 and 65535.")

    hostname = parsed.hostname
    if not hostname:
        raise ValueError("original_url must include a valid hostname.")

    enforce_private_block = (
        get_block_private_urls() if block_private is None else block_private
    )

    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        _validate_domain_hostname(hostname, block_private=enforce_private_block)
    else:
        if enforce_private_block:
            _check_ip_policy(ip)

    return raw_url
