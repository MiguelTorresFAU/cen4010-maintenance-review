"""Password hashing and account-field rules. Standard library only."""
import hashlib
import hmac
import re
import secrets

SCRYPT_N, SCRYPT_R, SCRYPT_P, KEY_LEN = 2 ** 14, 8, 1, 32
USERNAME_RE = re.compile(r'^[a-z0-9_.-]{3,32}$')
MIN_PASSWORD, MAX_PASSWORD = 10, 128


def hash_password(password):
    """Return 'scrypt$n$r$p$salt$hash' with a fresh 16-byte random salt."""
    check_password_rules(password)
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=KEY_LEN)
    return f'scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}'


def verify_password(password, stored):
    """Constant-time comparison against a stored scrypt record. Malformed records never verify."""
    try:
        scheme, n, r, p, salt, expected = stored.split('$')
        if scheme != 'scrypt' or not isinstance(password, str):
            return False
        digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                                dklen=len(bytes.fromhex(expected)))
    except (ValueError, AttributeError):
        return False
    return hmac.compare_digest(digest.hex(), expected)


def normalize_username(username):
    username = (username or '').strip().lower()
    if not USERNAME_RE.match(username):
        raise ValueError('Usernames use 3-32 lowercase letters, digits, dots, dashes, or underscores.')
    return username


def check_password_rules(password):
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise ValueError(f'Passwords must be {MIN_PASSWORD}-{MAX_PASSWORD} characters.')


def check_display_name(name):
    name = (name or '').strip()
    if not 1 <= len(name) <= 60:
        raise ValueError('Enter a display name of 1-60 characters.')
    return name


# Verified against when a username does not exist, so unknown users cost the same work as wrong passwords.
DUMMY_HASH = hash_password(secrets.token_urlsafe(24))
