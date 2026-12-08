"""Compare two overtone runs line by line (v1 high-effort conv_out vs a v2 run dir), and summarise a v2 run.

  python3 -I compare.py <conv_out> <run_dir> [speaker]
"""
import glob
import json
import pathlib
import statistics as st
import sys

CH = ("amazement", "anger", "cheekiness", "disgust", "fear", "grief", "joy", "outofbreath", "pain", "sadness")
old_dir, new_dir = sys.argv[1:3]
speaker = sys.argv[3] if len(sys.argv) > 3 else "Sciel"

old = {}
for f in glob.glob(old_dir + "/*.json"):
    if f.endswith(".raw.json"):
        continue
    for l in json.load(open(f))["lines"]:
        old[l["line_id"]] = l
new, spk, a2e, metas = {}, {}, {}, []
for f in glob.glob(new_dir + "/*/*.json"):
    d = json.load(open(f))
    metas.append(d["_meta"])
    req = {l["id"]: l for l in d["_meta"]["request"]["lines"]}
    for l in d["lines"]:
        new[l["id"]] = l
        spk[l["id"]] = req.get(l["id"], {}).get("speaker")
        a2e[l["id"]] = req.get(l["id"], {}).get("audio_mean") or {}


def vec(o):
    return [float(o.get(c, 0)) for c in CH]


def top(o):
    v = vec(o)
    return CH[max(range(10), key=v.__getitem__)] if max(v) > 0 else "neutral"


both = [k for k in new if k in old]
agree = sum(top(old[k]["overtone"]) == top(new[k]["overtone"]) for k in both)
cheek = sum((old[k]["overtone"].get("cheekiness", 0) >= 0.25) == (new[k]["overtone"].get("cheekiness", 0) >= 0.25)
            for k in both)
mad = st.mean(st.mean(abs(x - y) for x, y in zip(vec(old[k]["overtone"]), vec(new[k]["overtone"]))) for k in both)
print(f"lines in both runs: {len(both)}; same top channel {agree}/{len(both)}; same cheeky/not call {cheek}/{len(both)};"
      f" mean abs weight difference {mad:.3f}")
for k in sorted(both):
    print(f"  {k}: old {top(old[k]['overtone'])} {dict((c, v) for c, v in old[k]['overtone'].items() if v >= .1)}"
          f"  new {top(new[k]['overtone'])} {new[k]['overtone']}")

ev = [e for l in new.values() for e in l.get("evidence") or []]
bad = [e for l in new.values() for e in l.get("bad_evidence") or []]
tops = {}
for k, l in new.items():
    tops.setdefault(top(l["overtone"]), 0)
    tops[top(l["overtone"])] += 1
a2e_top = {}
for k, m in a2e.items():
    t = max(m, key=m.get) if m else "none"
    a2e_top[t] = a2e_top.get(t, 0) + 1
print(f"\nv2 run: {len(new)} lines in {len(metas)} conversations; evidence ids {len(ev)}, not in script {len(bad)} {bad[:6]}")
print("  top channel (Qwen):", sorted(tops.items(), key=lambda x: -x[1]))
print("  top class (audio): ", sorted(a2e_top.items(), key=lambda x: -x[1]))
print("  mean audio_trust", round(st.mean(l.get("audio_trust", 0) for l in new.values()), 2),
      "| problems", sum(len(m["problems"]) for m in metas),
      "| seconds", round(sum(m["seconds"] for m in metas)), "| tokens written", sum(m["gen_n"] or 0 for m in metas),
      "| per line", round(sum(m["gen_n"] or 0 for m in metas) / max(len(new), 1)))
