"""Check from the GUI test's result that the caption bar can be stretched wider (slider and edge)."""
import json
import sys

r = json.load(open(sys.argv[1], encoding="utf-8-sig"))
w = r.get("caption_bar_width") or {}
print("caption bar width:", w)
ok = (abs(w.get("after_slider_0.6_then_left_edge_drag", 0) - 0.9) < 0.05
      and abs(w.get("slider_follows", 0) - w.get("after_slider_0.6_then_left_edge_drag", 1)) < 0.02
      and w.get("after_slider_0.95", 0) > 0.9)
print("PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
