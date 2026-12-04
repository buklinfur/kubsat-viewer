"""Modes layer: view-mode plugins (photo, later telemetry and logs) and their registry.

Invariants: a mode keeps no session state of its own; it reads ``SessionStore`` and reacts
to ``StoreBridge`` signals. Adding a mode means a new subpackage plus one registry line.
"""
