"""Run eval workers outside the web process: `python -m app.worker` (set AGENTFORGE_WORKER=0 on the web process).
Any number of these can share one database; each run is claimed by exactly one of them."""

import logging

from . import jobs, models  # noqa: F401
from .db import Base, engine

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    Base.metadata.create_all(engine)
    logging.getLogger("agentforge.jobs").info("eval worker %s started", jobs.WORKER_ID)
    try:
        jobs.run_forever()
    except KeyboardInterrupt:
        jobs.stop()
