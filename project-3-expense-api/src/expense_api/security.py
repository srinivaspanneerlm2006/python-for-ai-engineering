"""Passwords and login tokens. Two separate jobs:

1. PASSWORD HASHING (pwdlib + Argon2id): we never store a password, only a hash.

       hash("correct horse") -> "$argon2id$v=19$m=65536,t=3,p=4$<salt>$<hash>"

   - One-way: from the hash you cannot get the password back.
   - Salted: a random salt per user, so two people with the same password get different
     hashes, and precomputed "rainbow tables" are useless.
   - SLOW on purpose (~100 ms, 64 MB of memory): nothing for one login, but an attacker
     who steals the database can try only a few guesses per second per CPU, not billions.
   The hash string carries its own settings, so stronger settings later still verify old ones.

2. TOKENS (PyJWT, HS256): proof of "I already logged in", sent with every request.

       header.payload.signature      payload = {"sub": "7", "iat": ..., "exp": ...}

   - Anyone can READ the payload (it is only base64): never put secrets in it.
   - Nobody can CHANGE it: the signature is HMAC-SHA256(header.payload, JWT_SECRET).
     Change "sub" from 7 to 8 and the signature no longer matches -> 401.
   - It expires (`exp`), so a stolen token stops working on its own.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import jwt
from pwdlib import PasswordHash

from expense_api.errors import AuthError

ALGORITHM = "HS256"
Now = Callable[[], datetime]


def default_password_hasher() -> PasswordHash:
    """Argon2id with pwdlib's recommended settings (the winner of the Password Hashing
    Competition, and what OWASP recommends first)."""
    return PasswordHash.recommended()


def utc_now() -> datetime:
    return datetime.now(UTC)


class TokenService:
    def __init__(self, secret: str, minutes: int, now: Now = utc_now) -> None:
        self._secret = secret
        self.lifetime = timedelta(minutes=minutes)
        self._now = now

    def issue(self, user_id: int) -> str:
        issued = self._now()
        claims = {"sub": str(user_id), "iat": issued, "exp": issued + self.lifetime}
        return jwt.encode(claims, self._secret, algorithm=ALGORITHM)

    def user_id(self, token: str) -> int:
        """The user id inside a valid token, or AuthError.

        algorithms=[ALGORITHM]: accept ONLY what we issue. Letting the token's own header
        choose (e.g. "alg": "none") is a classic JWT hole.
        """
        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=[ALGORITHM],
                options={"require": ["sub", "iat", "exp"]},
            )
            return int(claims["sub"])
        except jwt.ExpiredSignatureError:
            raise AuthError("Your login has expired. Log in again.") from None
        except jwt.PyJWTError, ValueError:
            raise AuthError("Invalid login token") from None
