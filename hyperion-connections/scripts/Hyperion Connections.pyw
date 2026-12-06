"""Double-click launcher for the Hyperion connection manager window.
Windows: .pyw opens with pythonw (no console window). macOS: open with "Python Launcher", or run  python3 hyperion_conn.py gui."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from hyperion_conn_gui import run_gui  # noqa: E402

run_gui()
