import secrets
import string

# 62 URL-safe alphanumeric characters: 0-9, a-z, A-Z
BASE62_ALPHABET = string.digits + string.ascii_lowercase + string.ascii_uppercase
BASE = len(BASE62_ALPHABET)
DEFAULT_SHORT_CODE_LENGTH = 7


def encode_base62(number: int) -> str:
    """Convert a non-negative integer into its Base62 string representation."""
    if number < 0:
        raise ValueError("number must be a non-negative integer")
    if number == 0:
        return BASE62_ALPHABET[0]

    encoded_chars: list[str] = []
    while number > 0:
        number, remainder = divmod(number, BASE)
        encoded_chars.append(BASE62_ALPHABET[remainder])

    # Remainders are collected from least-significant to most-significant digit.
    encoded_chars.reverse()
    return "".join(encoded_chars)


def generate_short_code(length: int = DEFAULT_SHORT_CODE_LENGTH) -> str:
    """
    Generate a fixed-length, cryptographically secure Base62 short code.

    Uses `secrets.randbelow` over the full [0, 62**length) keyspace and
    left-pads with '0' so every character position is uniformly random.
    """
    if length < 1:
        raise ValueError("length must be at least 1")

    max_value = BASE**length
    random_number = secrets.randbelow(max_value)
    return encode_base62(random_number).rjust(length, BASE62_ALPHABET[0])
