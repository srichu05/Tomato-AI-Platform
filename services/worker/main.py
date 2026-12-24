"""Async trace pipeline & eval worker stub (implemented in Phase 4).

Shared by both deployment modes:
- RUN_IN_PROCESS_WORKER=true (Render Free): spawned inside FastAPI lifespan.
- RUN_IN_PROCESS_WORKER=false (local / docker-compose): run standalone.
"""

import asyncio
import logging

logger = logging.getLogger(__name__)


async def run_worker() -> None:
    """Stub Valkey Streams consumer loop until Phase 4 replaces it."""
    logger.info("Worker stub started (Valkey Streams consumer lands in Phase 4).")
    stop_event = asyncio.Event()
    try:
        await stop_event.wait()
    except asyncio.CancelledError:
        logger.info("Worker stub stopping cleanly.")
        raise


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
