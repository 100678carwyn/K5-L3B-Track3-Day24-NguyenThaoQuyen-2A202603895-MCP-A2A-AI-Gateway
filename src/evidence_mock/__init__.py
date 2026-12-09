"""Local mock of the Day09 MCP Evidence Gateway, served from a pre-built ``world.json``.

The world file holds entity data only (orders, payments, shipments, ...); it carries no labels
or expected answers. Evidence refs start with ``ev_MOCK_`` and are never valid on the real
competition server (``day09 package`` rejects them).
"""

MOCK_REF_PREFIX = "ev_MOCK_"
