"""
Application configuration
"""
import os
import sys
from dotenv import load_dotenv

from app.core.db_url import resolve_db_url

load_dotenv()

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


def _env_flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


def insecure_defaults_allowed() -> bool:
    """Local/dev/test may use placeholder secrets only with an explicit flag (Q3)."""
    env = (os.getenv("ENVIRONMENT") or "").strip().lower()
    if env not in ("development", "dev", "test"):
        return False
    return _env_flag("ALLOW_INSECURE_DEFAULTS")


def resolve_secret_key() -> str:
    """
    Resolve JWT HMAC secret.

    Precedence: SECRET_KEY, then JWT_SECRET_KEY (compose historically set the latter).
    Refuses known defaults unless ENVIRONMENT is development/test AND
    ALLOW_INSECURE_DEFAULTS=true.
    """
    raw = os.getenv("SECRET_KEY")
    if raw is None or str(raw).strip() == "":
        raw = os.getenv("JWT_SECRET_KEY")
    secret = (raw or "").strip()
    if secret in _INSECURE_SECRET_DEFAULTS:
        if insecure_defaults_allowed():
            return secret or "your-secret-key-change-in-production"
        raise RuntimeError(
            "Refusing to start with a missing or default JWT secret. "
            "Set SECRET_KEY (preferred) or JWT_SECRET_KEY to a strong random value. "
            "For local development only, set ENVIRONMENT=development|test and "
            "ALLOW_INSECURE_DEFAULTS=true."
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
# Peers whose X-Real-IP / X-Forwarded-For are believed when keying the lockout.
# Default: loopback and private ranges (the Compose frontend proxy). Set to the
# proxy's address or subnet when the backend port is reachable from those ranges.
LOGIN_TRUSTED_PROXIES = [
    part.strip()
    for part in (
        os.getenv("LOGIN_TRUSTED_PROXIES")
        or "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7"
    ).split(",")
    if part.strip()
]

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
