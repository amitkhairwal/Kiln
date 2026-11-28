import hashlib
import hmac
import os
import secrets
import time

import jwt

from kiln import config

KEY_PREFIX = "kn_"

_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    _, salt, expected = stored.split("$")
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **_SCRYPT)
    return hmac.compare_digest(digest.hex(), expected)


# Checked against when the email is unknown, so a miss costs the same as a wrong password.
DUMMY_HASH = hash_password("not-a-real-password")


def make_token(user_id: int) -> str:
    claims = {"sub": str(user_id), "exp": int(time.time()) + config.JWT_TTL_SECONDS}
    return jwt.encode(claims, config.JWT_SECRET, algorithm="HS256")


def read_token(token: str) -> int | None:
    try:
        claims = jwt.decode(token, config.JWT_SECRET, algorithms=["HS256"])
        return int(claims["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None


def new_api_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_api_key(key: str) -> str:
    # Keys are 256 random bits, so a fast hash is enough. No salt or stretching needed.
    return hashlib.sha256(key.encode()).hexdigest()
