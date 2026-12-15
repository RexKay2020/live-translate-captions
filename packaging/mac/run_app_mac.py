"""Mac entry point of the packaged app.

Same as run_app.py, but it leaves without Python's usual clean-up once all work is done and
saved: on Intel Macs the speech libraries can crash while they unload at exit, which macOS
would report as the app quitting unexpectedly.
"""
import logging
import multiprocessing
import os
import sys

from livesubs.cli import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    code = main()
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.flush()
        except Exception:
            pass
    logging.shutdown()
    os._exit(code if isinstance(code, int) else 0)
