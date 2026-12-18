"""Console-free launcher used by start.bat and the autostart entry."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from battery_tracker.__main__ import main  # noqa: E402

sys.exit(main([]))
