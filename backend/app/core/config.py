"""
Application configuration
"""
import os
import re
import sys
from dotenv import load_dotenv

from app.core.db_url import resolve_db_url

load_dotenv()

_LOCAL_ENVIRONMENTS = frozenset({"development", "dev", "test"})

# Known insecure / placeholder JWT secrets (S3)
_INSECURE_SECRET_DEFAULTS = frozenset(
    {
        "",
        "your-secret-key-change-in-production",
        "your-secret-key-here",
        "change-me-in-production",
        "changeme",
        "secret",
    }
)

# Phrases that mark a value copied from an example file, README, or manual
# rather than generated. Matched against the lowercased value with runs of
# whitespace, underscores, and dots folded to "-".
_PLACEHOLDER_SECRET_MARKERS = (
    "change-me",
    "changeme",
    "change-in-production",
    "your-secret",
    "replace-me",
    "placeholder",
)

# HS256 needs a key at least as long as its 256-bit output (RFC 7518 3.2).
MIN_SECRET_KEY_LENGTH = 32


def _env_flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


def insecure_defaults_allowed() -> bool:
    """Local/dev/test may use placeholder secrets only with an explicit flag (Q3)."""
    env = (os.getenv("ENVIRONMENT") or "").strip().lower()
    if env not in _LOCAL_ENVIRONMENTS:
        return False
    return _env_flag("ALLOW_INSECURE_DEFAULTS")


def _is_placeholder_secret(secret: str) -> bool:
    folded = re.sub(r"[\s_.]+", "-", secret.strip().lower())
    if secret in _INSECURE_SECRET_DEFAULTS or folded in _INSECURE_SECRET_DEFAULTS:
        return True
    return any(marker in folded for marker in _PLACEHOLDER_SECRET_MARKERS)


def _is_deployed_environment() -> bool:
    """An explicit ENVIRONMENT other than development/dev/test (unset is local)."""
    env = (os.getenv("ENVIRONMENT") or "").strip().lower()
    return bool(env) and env not in _LOCAL_ENVIRONMENTS


def resolve_secret_key() -> str:
    """
    Resolve JWT HMAC secret.

    Precedence: SECRET_KEY, then JWT_SECRET_KEY (compose historically set the latter).
    Refuses missing, default, and published example values unless ENVIRONMENT
    is development/test AND ALLOW_INSECURE_DEFAULTS=true. Any explicit
    ENVIRONMENT other than development/dev/test also requires at least
    MIN_SECRET_KEY_LENGTH characters.
    """
    raw = os.getenv("SECRET_KEY")
    if raw is None or str(raw).strip() == "":
        raw = os.getenv("JWT_SECRET_KEY")
    secret = (raw or "").strip()
    if _is_placeholder_secret(secret):
        if insecure_defaults_allowed():
            return secret or "your-secret-key-change-in-production"
        raise RuntimeError(
            "Refusing to start with a missing or default JWT secret. "
            "Set SECRET_KEY (preferred) or JWT_SECRET_KEY to a strong random value. "
            "For local development only, set ENVIRONMENT=development|test and "
            "ALLOW_INSECURE_DEFAULTS=true."
        )
    if _is_deployed_environment() and len(secret) < MIN_SECRET_KEY_LENGTH:
        raise RuntimeError(
            "Refusing to start with a short JWT secret. "
            f"Set SECRET_KEY (preferred) or JWT_SECRET_KEY to at least "
            f"{MIN_SECRET_KEY_LENGTH} random characters, for example the output of "
            "`openssl rand -hex 32`."
        )
    return secret


def validate_security_config() -> None:
    """Call at process start so misconfiguration fails loudly."""
    try:
        resolve_secret_key()
    except RuntimeError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


# JWT Configuration — fail closed at import for app/runtime
SECRET_KEY = resolve_secret_key()
ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
ACCESS_TOKEN_EXPIRE_MINUTES = int(
    os.getenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES")
    or os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES")
    or "30"
)

# Database Configuration. Required. No embedded default.
DATABASE_URL = resolve_db_url()

# CORS Configuration
CORS_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]

ENVIRONMENT = (os.getenv("ENVIRONMENT") or "development").strip().lower()
ALLOW_DEV_SEED_USERS = _env_flag("ALLOW_DEV_SEED_USERS")

# S15 login lockout
LOGIN_MAX_FAILURES = int(os.getenv("LOGIN_MAX_FAILURES") or "5")
LOGIN_LOCKOUT_MINUTES = int(os.getenv("LOGIN_LOCKOUT_MINUTES") or "15")
LOGIN_FAILURE_WINDOW_MINUTES = int(os.getenv("LOGIN_FAILURE_WINDOW_MINUTES") or "15")
# Reverse proxies whose X-Forwarded-For names the caller (IPs, CIDRs, or
# hostnames). Empty trusts none: the TCP peer is the caller.
TRUSTED_PROXIES = tuple(
    entry.strip()
    for entry in (os.getenv("TRUSTED_PROXIES") or "").split(",")
    if entry.strip()
)

# Password reset email. Empty host means the feature tells every caller it is
# unavailable (no account lookup). PUBLIC_APP_URL is required outside local/test.
SMTP_HOST = (os.getenv("SMTP_HOST") or "").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT") or "587")
SMTP_USER = (os.getenv("SMTP_USER") or "").strip()
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD") or ""
SMTP_FROM = (os.getenv("SMTP_FROM") or "").strip()
SMTP_TLS = (os.getenv("SMTP_TLS") or "true").strip().lower() in ("1", "true", "yes", "on")
SMTP_SSL = _env_flag("SMTP_SSL")
PUBLIC_APP_URL = (os.getenv("PUBLIC_APP_URL") or "").strip()
PASSWORD_RESET_TTL_MINUTES = int(os.getenv("PASSWORD_RESET_TTL_MINUTES") or "60")
PASSWORD_RESET_MAX_PER_HOUR = int(os.getenv("PASSWORD_RESET_MAX_PER_HOUR") or "3")

# P4 / S10 cookie AuthN
AUTH_COOKIE_NAME = os.getenv("AUTH_COOKIE_NAME") or "nimble_access"
CSRF_COOKIE_NAME = os.getenv("CSRF_COOKIE_NAME") or "nimble_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"
COOKIE_PATH = "/"
COOKIE_SAMESITE = "lax"
# Secure cookies on production, or when explicitly forced (HTTPS local)
COOKIE_SECURE = ENVIRONMENT in ("production", "prod") or _env_flag("COOKIE_SECURE")
