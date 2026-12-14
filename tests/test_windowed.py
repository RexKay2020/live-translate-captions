"""The windowed .exe has no console (sys.stdout/stderr are None); downloads must still work."""

import subprocess
import sys


def test_progress_bars_do_not_crash_without_console():
    code = (
        "import sys; sys.stdout = None; sys.stderr = None\n"
        "import livesubs\n"
        "from tqdm.auto import tqdm\n"
        "for _ in tqdm(range(3)): pass\n"
        "from huggingface_hub.utils import tqdm as hf_tqdm\n"
        "for _ in hf_tqdm(range(3)): pass\n"
        "sys.stdout.write('x'); sys.stderr.write('y')\n"
        "raise SystemExit(7)\n"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True)
    assert r.returncode == 7, r.stderr.decode(errors="replace")
