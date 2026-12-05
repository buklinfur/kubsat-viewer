"""Decoders layer: answers "what are these bytes?" and turns them into a JPEG.

Invariants: no Qt; depends only on ``core``. A decoder never raises on bad data - it
returns whatever it could recover plus warnings. Sources pick a decoder through
``decoders.registry`` and never parse formats themselves.
"""
