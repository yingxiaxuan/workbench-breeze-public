"""Startup helpers shared by the GUI launcher.

The first-run wizard must stay usable even when the drop-in libraries are
broken, so the engine only starts once setup reports the installation usable.
A corrupt ``environments/manifest.json`` raises
:class:`core.environments.EnvironmentError`; that (and plain I/O failures while
reading setup state) must defer the engine instead of crashing the window.
Programming errors deliberately keep propagating.
"""

from __future__ import annotations

import logging

from core.environments import EnvironmentError as SetupEnvironmentError

LOG = logging.getLogger("breeze.startup")


def start_engine_if_ready(context, engine) -> bool:
    """Start ``engine`` unless first-run setup still has work to do.

    Returns ``True`` when the engine was started and ``False`` when startup was
    deferred because setup is incomplete or its state cannot be read.
    """

    try:
        status = context.setup.status()
    except (SetupEnvironmentError, OSError) as exc:
        LOG.warning("setup status unavailable (%s); engine start deferred", exc)
        return False
    if status.get("setupRequired"):
        LOG.info("first-run setup required; engine start deferred")
        return False
    engine.start_async()
    return True
