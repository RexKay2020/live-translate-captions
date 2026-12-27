"""First-start download for the small installer: overall progress, and one download when two ask."""
import os
import threading
import time

import huggingface_hub

from livesubs import models as M


def _fake_download(calls):
    def fake(repo, local_dir, allow_patterns=None):
        calls.append(repo)
        os.makedirs(local_dir, exist_ok=True)
        for i in range(4):
            with open(os.path.join(local_dir, f"part{i}"), "wb") as f:
                f.write(b"x" * 1024 * 300)
            time.sleep(0.3)
        for name in ("model.bin", "config.json"):
            with open(os.path.join(local_dir, name), "w") as f:
                f.write("{}")
    return fake


def _specs():
    return [M.ModelSpec("a", "test/a", "A (x)", 1, "asr"), M.ModelSpec("b", "test/b", "B (y)", 1, "mt")]


def test_download_models_reports_overall_progress(tmp_path, monkeypatch):
    monkeypatch.setenv("LTC_DATA_DIR", str(tmp_path))
    calls = []
    monkeypatch.setattr(huggingface_hub, "snapshot_download", _fake_download(calls))
    seen = []
    M.download_models(_specs(), fraction=lambda f, t: seen.append((f, t)))
    assert calls == ["test/a", "test/b"]
    fracs = [f for f, _ in seen]
    assert fracs[-1] == 1.0
    assert any(0 < f < 1 for f in fracs)
    assert fracs == sorted(fracs)   # the bar never goes backwards
    assert all(M.find_local(s) for s in _specs())


def test_two_callers_share_one_download(tmp_path, monkeypatch):
    monkeypatch.setenv("LTC_DATA_DIR", str(tmp_path))
    calls = []
    monkeypatch.setattr(huggingface_hub, "snapshot_download", _fake_download(calls))
    spec = _specs()[0]
    out = []
    ts = [threading.Thread(target=lambda: out.append(M.ensure_model(spec))) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert calls == ["test/a"]
    assert out[0] == out[1]


def test_missing_models_lists_auto_speech_and_nllb(tmp_path, monkeypatch):
    monkeypatch.setenv("LTC_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LTC_MODELS_DIR", str(tmp_path / "none"))
    keys = [m.key for m in M.missing_models("cpu")]
    assert keys == ["base", "nllb-600m", "tiny"]
