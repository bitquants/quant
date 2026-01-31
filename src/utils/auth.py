"""
Authentication and authorization utilities.
"""

from datetime import datetime, timedelta
from typing import Optional, Dict, Any
from enum import Enum

from jose import jwt, JWTError
from passlib.context import CryptContext
from fastapi import HTTPException, status, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel

from src.utils.config import settings

# Security
security = HTTPBearer()
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


class UserRole(str, Enum):
    """User roles for access control"""
    ADMIN = "admin"
    QUANT = "quant"  # Strategy developer
    TRADER = "trader"  # Can trade, view dashboards
    VIEWER = "viewer"  # Read-only access


class User(BaseModel):
    """User model"""
    id: str
    email: str
    username: str
    role: UserRole
    is_active: bool = True
    created_at: datetime
    last_login: Optional[datetime] = None


class TokenData(BaseModel):
    """Token payload data"""
    sub: str  # User ID
    email: str
    role: UserRole
    exp: datetime


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against its hash"""
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    """Hash a password"""
    return pwd_context.hash(password)


def create_access_token(
    data: Dict[str, Any],
    expires_delta: Optional[timedelta] = None,
) -> str:
    """
    Create a JWT access token.
    
    Args:
        data: Payload data to encode
        expires_delta: Token expiration time
        
    Returns:
        Encoded JWT token string
    """
    to_encode = data.copy()
    
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(
            minutes=settings.access_token_expire_minutes
        )
    
    to_encode.update({"exp": expire})
    
    encoded_jwt = jwt.encode(
        to_encode,
        settings.secret_key,
        algorithm=settings.algorithm,
    )
    
    return encoded_jwt


def decode_token(token: str) -> TokenData:
    """
    Decode and validate a JWT token.
    
    Args:
        token: JWT token string
        
    Returns:
        TokenData with decoded payload
        
    Raises:
        HTTPException: If token is invalid or expired
    """
    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.algorithm],
        )
        
        sub = payload.get("sub")
        email = payload.get("email")
        role = payload.get("role")
        
        if sub is None or email is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token payload",
                headers={"WWW-Authenticate": "Bearer"},
            )
        
        return TokenData(
            sub=sub,
            email=email,
            role=UserRole(role),
            exp=datetime.fromtimestamp(payload.get("exp")),
        )
        
    except JWTError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Could not validate credentials: {str(e)}",
            headers={"WWW-Authenticate": "Bearer"},
        )


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> TokenData:
    """
    FastAPI dependency to get the current authenticated user.
    
    Usage:
        @app.get("/protected")
        async def protected_route(current_user: TokenData = Depends(get_current_user)):
            return {"user": current_user.email}
    """
    return decode_token(credentials.credentials)


async def get_current_active_user(
    current_user: TokenData = Depends(get_current_user),
) -> TokenData:
    """
    FastAPI dependency to get the current active user.
    
    Raises:
        HTTPException: If user is inactive
    """
    # In production, check against database
    # For now, just return the token data
    return current_user


def require_role(*allowed_roles: UserRole):
    """
    FastAPI dependency factory for role-based access control.
    
    Usage:
        @app.get("/admin-only")
        async def admin_route(
            user: TokenData = Depends(require_role(UserRole.ADMIN))
        ):
            return {"message": "Admin access granted"}
    """
    async def role_checker(
        current_user: TokenData = Depends(get_current_user),
    ) -> TokenData:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role {current_user.role} not allowed. Required: {allowed_roles}",
            )
        return current_user
    
    return role_checker


# Role-based permission matrix
PERMISSIONS = {
    UserRole.ADMIN: [
        "read:all",
        "write:all",
        "delete:all",
        "manage:users",
        "manage:strategies",
        "manage:system",
    ],
    UserRole.QUANT: [
        "read:strategies",
        "write:strategies",
        "read:backtests",
        "write:backtests",
        "read:data",
    ],
    UserRole.TRADER: [
        "read:dashboard",
        "read:positions",
        "write:orders",
        "read:strategies",
        "read:backtests",
    ],
    UserRole.VIEWER: [
        "read:dashboard",
        "read:positions",
        "read:strategies",
    ],
}


def has_permission(role: UserRole, permission: str) -> bool:
    """Check if a role has a specific permission"""
    return permission in PERMISSIONS.get(role, [])


def role_hierarchy(role: UserRole) -> int:
    """Get role hierarchy level (higher = more privileges)"""
    levels = {
        UserRole.VIEWER: 0,
        UserRole.TRADER: 1,
        UserRole.QUANT: 2,
        UserRole.ADMIN: 3,
    }
    return levels.get(role, 0)


class APIKeyManager:
    """
    Manager for API keys (for exchange connections).
    
    In production, these would be stored in HashiCorp Vault.
    """
    
    @staticmethod
    async def store_api_key(
        user_id: str,
        exchange: str,
        api_key: str,
        encrypted_key: str,
    ) -> bool:
        """Store encrypted API key"""
        # In production, use HashiCorp Vault
        # For now, just cache in Redis
        import redis.asyncio as redis
        
        r = redis.from_url(settings.redis_url)
        key = f"apikey:{user_id}:{exchange}"
        
        await r.setex(key, 86400 * 30, encrypted_key)  # 30 days
        await r.close()
        
        return True
    
    @staticmethod
    async def get_api_key(
        user_id: str,
        exchange: str,
    ) -> Optional[str]:
        """Retrieve encrypted API key"""
        import redis.asyncio as redis
        
        r = redis.from_url(settings.redis_url)
        key = f"apikey:{user_id}:{exchange}"
        
        encrypted_key = await r.get(key)
        await r.close()
        
        return encrypted_key.decode() if encrypted_key else None
    
    @staticmethod
    async def delete_api_key(
        user_id: str,
        exchange: str,
    ) -> bool:
        """Delete stored API key"""
        import redis.asyncio as redis
        
        r = redis.from_url(settings.redis_url)
        key = f"apikey:{user_id}:{exchange}"
        
        await r.delete(key)
        await r.close()
        
        return True
