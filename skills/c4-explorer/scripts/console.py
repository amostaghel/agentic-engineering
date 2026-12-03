"""Make printing safe on consoles that default to a legacy code page (common on Windows).

Importing this module switches stdout and stderr to UTF-8 and replaces anything that still cannot be shown,
so a summary line with a character like the multiplication sign never crashes a script after the work is done.
"""
import sys

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass
