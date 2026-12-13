import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("LTC_DATA_DIR", tempfile.mkdtemp(prefix="ltc-test-"))
