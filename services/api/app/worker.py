"""Worker module for background jobs: graph builds, imagery processing, etc."""
import asyncio
import structlog
from app.database import get_registry_db
from app.graph import broadcast_live_event
from app.imagery import process_imagery_run
from app.tasks import generate_stale_record_tasks, generate_photo_missing_tasks
from sqlalchemy import select, func
from app.models import ImageryRun, ImageryRunStatus

logger = structlog.get_logger()


async def process_pending_imagery_runs():
    """Process pending imagery runs."""
    from app.database import RegistrySessionLocal
    from app.models import ImageryRun, ImageryRunStatus

    async with RegistrySessionLocal() as db:
        result = await db.execute(
            select(ImageryRun).where(ImageryRun.status == ImageryRunStatus.pending)
        )
        runs = result.scalars().all()

        for run in runs:
            logger.info("processing_imagery_run", run_id=str(run.id))
            await process_imagery_run(db, run.id)


async def periodic_tasks():
    """Run periodic maintenance tasks."""
    from app.database import RegistrySessionLocal
    from app.tasks import generate_stale_record_tasks, generate_photo_missing_tasks

    async with RegistrySessionLocal() as db:
        await generate_stale_record_tasks(db)
        await generate_photo_missing_tasks(db)


async def main():
    """Main worker loop."""
    logger.info("worker_starting")

    while True:
        try:
            await process_pending_imagery_runs()
            await periodic_tasks()
        except Exception as e:
            logger.error("worker_error", error=str(e))

        # Sleep for 5 minutes
        await asyncio.sleep(300)


if __name__ == "__main__":
    asyncio.run(main())