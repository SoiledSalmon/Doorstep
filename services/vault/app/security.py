from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from app.config import settings

http_bearer = HTTPBearer(auto_error=False)


async def verify_service_token(credentials: HTTPAuthorizationCredentials = Depends(http_bearer)) -> bool:
    """Verify the service token for core API -> vault communication."""
    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Service token required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if credentials.credentials != settings.vault_service_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid service token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return True