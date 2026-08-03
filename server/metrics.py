"""O3/OBS4: process-local counters the admin metrics endpoint reads.

A plain dict, not a database or cache.py entry -- the key set is fixed (one entry per
background sweep function, set at import time by server/main.py's own definitions) and never
grows at runtime, so it doesn't run into the unbounded-key-set problem cache.py's own
docstring warns about. Separate module (rather than living in server/main.py, where the sweep
functions are defined) purely to avoid a circular import: server/routers/admin.py needs to
read this and server/main.py already imports server.routers.admin.
"""

SWEEP_DURATIONS_SEC: dict[str, float] = {}
