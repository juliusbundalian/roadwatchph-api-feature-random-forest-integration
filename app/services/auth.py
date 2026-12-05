import logging
import hashlib
import os
import secrets
import bcrypt
from fastapi import Security, Depends, HTTPException, status
from fastapi.security.api_key import APIKeyHeader
from sqlalchemy.orm import Session
from ..database import get_db
from ..models import Device

logger = logging.getLogger(__name__)

API_KEY_NAME = "X-Device-API-Key"
api_key_header = APIKeyHeader(name=API_KEY_NAME, auto_error=True)
operator_header = APIKeyHeader(name="X-Operator-API-Key", auto_error=False)

def generate_api_key() -> str:
    """Generate a random api key."""
    return f"rw_{secrets.token_hex(20)}"

def hash_api_key(api_key: str) -> str:
    """Hash the API key using bcrypt."""
    hashed = bcrypt.hashpw(api_key.encode(), bcrypt.gensalt()).decode()
    logger.debug("API key hashed (bcrypt): %s...", hashed[:12])
    return hashed

def check_api_key(api_key: str, hashed: str) -> bool:
    """Verify an API key against a bcrypt hash."""
    return bcrypt.checkpw(api_key.encode(), hashed.encode())

def get_current_device(
    api_key: str = Security(api_key_header),
    db: Session = Depends(get_db)
) -> Device:
    """Validate device API key against database hashes."""
    devices = db.query(Device).filter(Device.deleted_at == None).all()
    logger.debug("Authenticating: checking %d device(s)", len(devices))
    for device in devices:
        if check_api_key(api_key, device.api_key_hash):
            logger.debug("Device authenticated: '%s'", device.device_id)
            return device
    logger.warning("Authentication failed: no device matched the provided API key")
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing X-Device-API-Key header",
    )


def require_operator(api_key: str | None = Security(operator_header)) -> str:
    """Fail closed and compare fixed-length digests without logging credentials."""
    expected = os.getenv("OPERATOR_API_KEY", "")
    maximum_length = 512
    sentinel = "replace-with-a-long-random-secret"
    expected_is_safe = (
        16 <= len(expected) <= maximum_length
        and bool(expected.strip())
        and expected != sentinel
    )
    presented = api_key or ""
    presented_is_safe = bool(presented.strip()) and len(presented) <= maximum_length
    # Never hash an attacker-controlled unbounded value. Both digests have the
    # same fixed length for the constant-time comparison.
    expected_input = expected if len(expected) <= maximum_length else ""
    presented_input = presented if presented_is_safe else ""
    expected_digest = hashlib.sha256(expected_input.encode()).digest()
    presented_digest = hashlib.sha256(presented_input.encode()).digest()
    if (
        not expected_is_safe
        or not presented_is_safe
        or not secrets.compare_digest(presented_digest, expected_digest)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid or missing operator credential",
        )
    return "operator"
