"""
Pydantic schemas for authentication
"""
from pydantic import EmailStr, Field
from app.schemas._instants import APIModel as BaseModel
from typing import List, Optional
from datetime import datetime


class LoginRequest(BaseModel):
    """Request schema for user login"""
    # users.username is String(255); 256 matches PasswordResetConfirmRequest.
    username: str = Field(..., max_length=255)
    password: str = Field(..., max_length=256)


class LoginResponse(BaseModel):
    """Response schema for successful login"""
    access_token: str
    token_type: str = "bearer"
    user_id: str
    username: str
    email: str
    role: str
    permissions: List[str]
    must_change_password: bool = False


class ChangePasswordRequest(BaseModel):
    """Request schema for changing password (Q7)"""
    current_password: str = Field(..., max_length=256)
    new_password: str = Field(..., min_length=1, max_length=256)


class ChangePasswordResponse(BaseModel):
    """Response after successful password change"""
    access_token: str
    token_type: str = "bearer"
    must_change_password: bool = False
    message: str = "Password updated"


class PasswordResetRequest(BaseModel):
    """Ask for a reset link. The response does not say whether the email exists."""
    email: EmailStr


class PasswordResetResponse(BaseModel):
    message: str


class PasswordResetConfirmRequest(BaseModel):
    """Choose a new password with the token from the email. Does not sign in."""
    token: str = Field(..., min_length=1, max_length=512)
    new_password: str = Field(..., min_length=1, max_length=256)


class VerifyEmailRequest(BaseModel):
    """Request schema for email verification"""
    email: EmailStr
    token: str


class VerifyEmailResponse(BaseModel):
    """Response schema for email verification"""
    message: str
    verified: bool


class TokenData(BaseModel):
    """Schema for JWT token payload"""
    user_id: str
    username: str
    role: str
    permissions: List[str]
    must_change_password: bool = False
    password_epoch: int = 0
    jti: Optional[str] = None
    exp: Optional[datetime] = None
