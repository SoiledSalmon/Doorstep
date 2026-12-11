from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from app.config import settings
from app.models import Base


class BaseModel(DeclarativeBase):
    pass


# Registry DB engine
registry_engine = create_async_engine(
    settings.registry_db_url,
    echo=False,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
)

RegistrySessionLocal = async_sessionmaker(
    registry_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)

async def get_registry_db() -> AsyncSession:
    async with RegistrySessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def init_db():
    """Initialize database tables (for development/testing)."""
    async with registry_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def close_db():
    await registry_engine.dispose()
    await vault_engine.dispose()
