"""Sources layer: the ``Source`` protocol, the source registry and implementations.

Invariants: no Qt; depends only on ``core``. A source never returns a list of items,
it reports everything through ``emit(event)`` so that batch and live sources look the same.
"""
