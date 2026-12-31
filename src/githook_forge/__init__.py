"""githook_forge: a general git hook system.

Units are registered in a JSON registry, dispatched by trampoline hooks in a
single core.hooksPath directory, chained by (priority, name), and every
execution is appended to a JSONL log.
"""

__version__ = "0.1.0"

SCHEMA_VERSION = 1
