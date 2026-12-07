# NimbleLIMS Authentication Implementation

## Overview

This implementation provides a complete authentication system for the NimbleLIMS based on the technical document and user stories. It includes JWT-based authentication, role-based access control (RBAC), and comprehensive security features.

## Features Implemented

### 1. FastAPI Application Structure
- **Main App**: `app/main.py` - FastAPI application with CORS middleware
- **Database**: `app/database.py` - SQLAlchemy configuration and session management
- **Routers**: `app/routers/auth.py` - Authentication endpoints

### 2. Authentication Endpoints
- **POST /auth/login**: User authentication with username/password (returns `must_change_password`); sets **httpOnly** `nimble_access` + readable `nimble_csrf` cookies (P4 / S10)
- **POST /auth/change-password**: Change password; clears `must_change_password` (Q7); refreshes auth cookies
- **POST /auth/logout**: Clears auth cookies (CSRF required when cookie session present)
- **GET /auth/me**: Current user (cookie **or** `Authorization: Bearer`; includes `must_change_password`)
- **POST /auth/verify-email**: Email verification (stub implementation; disabled in production)
- **POST /auth/password-reset**: Email a one-time reset link. No login. The response does not say whether the email exists, in its body or in how long it takes: the account lookup, the hourly cap, the token write, and the SMTP send run in a background task after the response is sent, for every address. **503** with the same message for every caller when SMTP is not configured (no account lookup).
- **POST /auth/password-reset/confirm**: Set a new password from that link. Does not sign in. Clears `must_change_password` and login lockout. Older sessions for that user stop working.

### 3. Security Features
- **Password Hashing**: bcrypt (legacy unsalted SHA256 verified once, then upgraded on login)
- **Login lockout (S15)**: `LOGIN_MAX_FAILURES` (default 5) failed sign-ins within `LOGIN_FAILURE_WINDOW_MINUTES` (default 15) lock that username **for the address they came from** for `LOGIN_LOCKOUT_MINUTES` (default 15): **429** `login_locked` with `Retry-After`, even for the correct password. Other addresses can still sign in to the same account, so failed guesses cannot keep a known username such as `admin` signed out. Each lock is logged as a warning with the username and source address. A password reset clears the locks for that username from every address. The caller address is the TCP peer. `X-Forwarded-For` is read only when the peer is listed in `TRUSTED_PROXIES` (comma-separated IPs, CIDRs, or hostnames), and only from the right, past trusted hops. Compose sets `TRUSTED_PROXIES=frontend` (the nginx that serves `/api/`). If another proxy or load balancer sits in front, add it, or every browser sign-in shares that proxy's address. Do not list addresses that untrusted callers can connect from.
- **Must change password**: `users.must_change_password` — while true, only change-password / me / logout; other routes **403** `password_change_required`
- **Complexity**: min 12 chars; upper, lower, digit, symbol; ≠ username; ≠ current password
- **JWT Tokens**: PyJWT; claim `pwd_change` when change required; claim `pwd_epoch` matches `users.password_epoch`. A password change increments the epoch, so older tokens are **401**. `SECRET_KEY` (alias `JWT_SECRET_KEY`); refuse defaults and the placeholder values published in `.env.example`, `backend/.env.example`, and these manuals unless `ALLOW_INSECURE_DEFAULTS` in development/test. Any other explicit `ENVIRONMENT` (production, staging, …) also needs at least 32 characters (`openssl rand -hex 32`). Changing the key signs everyone out and makes stored configuring-agent provider keys unreadable, so re-enter those after a rotation
- **Cookie AuthN (P4 / S10)**: SPA uses `nimble_access` (httpOnly, SameSite=Lax, Secure in prod) — **not** `localStorage`. Double-submit CSRF: `nimble_csrf` cookie + `X-CSRF-Token` header on mutating requests when authenticated via cookie. Bearer still accepted for scripts/API (CSRF skipped).
- **JWT denylist**: each token has a `jti`; logout (and password change) inserts into `revoked_tokens`. Resent Bearer after logout → **401**.
- **Project access (S7)**: Lab Technician / Lab Manager on a tenant client need a `project_users` row (no same-client short-circuit). Client role keeps same-client isolation. System-client lab users and admins unchanged.
- **RBAC**: 17 core permissions for granular access control (with additional permissions added in migrations). **Frontend `hasPermission` is UX only** — server RBAC + Postgres RLS are AuthZ.
- **Token Validation**: Secure token verification with expiration
- **Bootstrap**: `BOOTSTRAP_ADMIN_PASSWORD` for production admin create; `ALLOW_DEV_SEED_USERS` for local/demo temporary seeds
- **Password reset email** (production): sign-in shows **Forgot password?**. `SMTP_HOST`, `SMTP_FROM`, and `PUBLIC_APP_URL` must be set (`SMTP_PORT` default 587, `SMTP_TLS` default true, `SMTP_USER` / `SMTP_PASSWORD` when the server requires them, `SMTP_SSL=true` for implicit TLS). The link is `{PUBLIC_APP_URL}/reset-password#token=...` (the token is in the fragment, so it is not in the request line). Only the SHA-256 of the token is stored. Default life is 60 minutes (`PASSWORD_RESET_TTL_MINUTES`). A new link retires the previous one. More than 3 sends in an hour for one account (`PASSWORD_RESET_MAX_PER_HOUR`) stay quiet and do not send another message. The email never contains a password. Inactive accounts are not mailed. A failed send does not leave a usable token.
- **DB roles (P0d)**: runtime `DATABASE_URL` is **`lims_app`** (`NOSUPERUSER`, `NOBYPASSRLS`). Alembic uses **`MIGRATE_DATABASE_URL`** as **`lims_migrate`** (`NOSUPERUSER`, `BYPASSRLS`), which owns application objects. The Compose `POSTGRES_USER` is only the bootstrap superuser. See [db-roles.md](db-roles.md). `start.sh` runs Alembic as `lims_migrate`, then `ensure_lims_app_role.py` (create-once password from `LIMS_APP_PASSWORD`; grants idempotent; rotate only with `ENSURE_LIMS_APP_PASSWORD_ROTATE=true`). RLS GUCs: `app.current_user_id` / `app.client_id` via `set_config(..., true)`

### 4. Core Permissions (17 total)
```
sample:create, sample:read, sample:update
test:assign, test:update
result:enter, result:review, result:update, result:delete
batch:manage, batch:read, batch:update, batch:delete
project:manage
user:manage, role:manage, config:edit
```

Migration `0136` adds `test:read` and `project:read`. The **Client** role holds only `sample:read`, `test:read`, `result:read`, `project:read`, and `batch:read`. It has no `test:assign`, `result:review`, or `project:manage`, so a Client cannot create or review tests, or create, change, or delete projects or client projects (**403**).

**Note**: The code references `test:configure` permission in several places (analyses, analytes, test batteries endpoints), but this permission is not currently created in the database. These endpoints use `require_any_permission(["config:edit", "test:configure"])`, which effectively requires `config:edit` since `test:configure` doesn't exist. Consider adding `test:configure` as a separate permission in a future migration if you want to distinguish test configuration from general configuration editing.

### 5. Database Models
- **User**: Authentication and user information
- **Role**: User roles with permissions
- **Permission**: Granular permissions
- **RolePermission**: Many-to-many relationship

### 6. Pydantic Schemas
- **LoginRequest/Response**: Login endpoint schemas
- **VerifyEmailRequest/Response**: Email verification schemas
- **TokenData**: JWT token payload structure

## Installation and Setup

### 1. Install Dependencies
```bash
cd backend
pip install -r requirements.txt
```

### 2. Environment Configuration
Create `.env` file with:
```
DATABASE_URL=postgresql://lims_app:change-me@localhost:5432/lims_db
MIGRATE_DATABASE_URL=postgresql://lims_migrate:change-me@localhost:5432/lims_db
SECRET_KEY=change-me-to-a-long-random-string
ACCESS_TOKEN_EXPIRE_MINUTES=30
```

### 3. Database Setup

**Automatic (Recommended):**
When using Docker Compose, copy `.env.example` to `.env` first. Migrations run on backend startup via `backend/start.sh` as `lims_migrate`. The script:
1. Waits up to 60 seconds for the database on `MIGRATE_DATABASE_URL`, then exits non-zero if it is still down. `DATABASE_URL` and `MIGRATE_DATABASE_URL` are required. There is no default connection string.
2. Ensures `lims_app`, runs Alembic as `lims_migrate`, then ensures grants again
3. Starts the FastAPI server, which connects as `lims_app` (`DATABASE_URL`)

**Manual (Development):**
```bash
# Run migrations manually
python run_migrations.py
```

**Note:** `Base.metadata.create_all()` is NOT used in production. All schema changes must go through Alembic migrations.

### 4. Run the Server
```bash
python run_server.py
```

## API Usage

### Login
```bash
curl -X POST "http://localhost:8000/auth/login" \
  -H "Content-Type: application/json" \
  -d '{"username": "testuser", "password": "testpassword"}'
```

**Response:**
```json
{
  "access_token": "eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9...",
  "token_type": "bearer",
  "user_id": "uuid-here",
  "username": "testuser",
  "email": "test@example.com",
  "role": "lab_technician",
  "permissions": ["sample:create", "sample:read", "result:enter"]
}
```

### Using JWT Token (scripts / API clients)
```bash
curl -X GET "http://localhost:8000/samples" \
  -H "Authorization: Bearer your-jwt-token"
```

### Cookie session (SPA / browser)
Login sets `nimble_access` + `nimble_csrf`. Browser calls use credentials; mutating requests must send `X-CSRF-Token` matching `nimble_csrf`:
```bash
curl -c cookies.txt -b cookies.txt -X POST "http://localhost:8000/auth/login" \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"..."}'
# CSRF=$(grep nimble_csrf cookies.txt | awk '{print $7}')
curl -b cookies.txt -X POST "http://localhost:8000/auth/logout" \
  -H "X-CSRF-Token: $CSRF"
```

## Testing

### Run Tests
```bash
pytest tests/ -v
```

### Test Coverage
- Login success/failure scenarios
- JWT token creation and validation
- Password hashing and verification
- Permission system validation
- Email verification (stub)

## Security Features

### 1. Password Security
- bcrypt hashing with salt
- Secure password verification
- No plain text password storage

### 2. JWT Security
- HS256 algorithm for token signing
- Configurable token expiration
- Secure token validation
- Bearer token authentication

### 3. RBAC Implementation
- Granular permission system
- Role-based access control
- Permission dependency injection
- User context for RLS

### 4. Database Security
- Row Level Security (RLS) support
- User context setting for queries
- Audit trail integration
- Secure session management

## Architecture

```
app/
├── main.py              # FastAPI application
├── database.py          # Database configuration
├── core/
│   ├── config.py        # Application configuration
│   └── security.py      # Security utilities
├── models/
│   └── user.py          # User, Role, Permission models
├── schemas/
│   └── auth.py          # Pydantic schemas
└── routers/
    └── auth.py          # Authentication endpoints
```

## Next Steps

1. ✅ **Database Migration**: Alembic migrations run automatically on startup
2. ✅ **Initial Data**: Default roles, permissions, and admin user created by migrations
3. **User Management**: Implement user creation and management UI
4. ✅ **Frontend Integration**: React frontend connected to auth endpoints
5. **Email Service**: Implement actual email verification
6. **Audit Logging**: Add comprehensive audit trails

## Compliance with Requirements

✅ **US-12**: User Authentication - Username/password + email verification  
✅ **US-13**: Role-Based Access Control - 17 permissions via roles  
✅ **Technical Document 4.1**: JWT authentication with security  
✅ **PEP8 Compliance**: Code follows Python standards  
✅ **Pydantic Schemas**: Request/response validation  
✅ **Comprehensive Testing**: pytest test suite included
