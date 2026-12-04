"""Application layer: glue between the pure core and Qt.

Bridges store changes to Qt signals, runs sources in worker threads, loads images
off the GUI thread and keeps user settings. Depends on ``sources`` and ``core`` only.
"""
