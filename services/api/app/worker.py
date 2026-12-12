"""Worker module for background jobs: graph builds, imagery processing, etc."""
import asyncio
import structlog
from app.database import RegistrySessionLocal
from app.graph import process_pending_graph
from app.incidents import escalate_sos
from app.imagery import process_imagery_run
from app.tasks import generate_stale_record_tasks, generate_photo_missing_tasks
from sqlalchemy import select
from app.models import ImageryRun, ImageryRunStatus

logger = structlog.get_logger()


async def process_pending_imagery_runs():
    """Process pending imagery runs."""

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

    async with RegistrySessionLocal() as db:
        await generate_stale_record_tasks(db)
        await generate_photo_missing_tasks(db)


async def main():
    """Main worker loop."""
    logger.info("worker_starting")

    clock = asyncio.get_running_loop()
    maintenance_due = 0
    while True:
        try:
            await process_pending_graph()
            await escalate_sos()
            if clock.time() >= maintenance_due:
                maintenance_due = clock.time() + 300
                await process_pending_imagery_runs()
                await periodic_tasks()
        except Exception as error:
            logger.error("worker_error", exception_type=type(error).__name__)

        await asyncio.sleep(2)


if __name__ == "__main__":
    asyncio.run(main())
