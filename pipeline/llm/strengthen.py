"""Sets how strong the LLM's answers are on the lines the game's animators posed, without asking the LLM again.

    python3 -I strengthen.py <run> <out run> --authored ../../llm/authored.json [--mean 0.70 | --median 0.50] [--under 0.35]

Copies overtone_run.py's output folder <run> to <out run>. On every line with an expression of the animators' other
than Neutral, all the LLM's weights ("overtone", each phrase's, "after") are multiplied by one gain and held at 1; the
gain is the one that brings the mean of those lines' strongest channel to --mean, or their median to --median,
up or down (without either: no gain). Other lines are copied as they are.

A smile and a sorrow at the same strength cancel on the face. So on those lines the channels of the other kind than
the strongest one (smiling: joy, cheekiness; dark: sadness, grief, fear, anger, disgust, pain) are also held to
--under times the strongest, and are named in "damp_hard", which makes llm_variant.py keep only a little of
Audio2Emotion's track on them.
"""
import argparse, json, pathlib, re, statistics

CH = ("amazement", "anger", "cheekiness", "disgust", "fear", "grief", "joy", "outofbreath", "pain", "sadness")
ap = argparse.ArgumentParser()
ap.add_argument("run", type=pathlib.Path)
ap.add_argument("out", type=pathlib.Path)
ap.add_argument("--authored", type=pathlib.Path, required=True)
target = ap.add_mutually_exclusive_group()
target.add_argument("--mean", type=float)
target.add_argument("--median", type=float)
ap.add_argument("--under", type=float, default=0.35)
a = ap.parse_args()

posed = set()  # (table, line id as overtone_run.py names it)
for table, lines in json.load(open(a.authored)).items():
    for key, game in lines.items():
        m = re.match(r"(\d+)_(.+)_([^_]+)$", key)
        if m and game["expression"] != "Neutral":
            posed |= {(table, f"{m[2]}_{int(m[1]):02d}"), (table, f"{m[2]}_{int(m[1]):02d}_{m[3]}")}

files = {f: json.loads(f.read_text()) for f in sorted(a.run.rglob("*.json"))}
weights = lambda o: {c: v for c, v in o.items() if c in CH and isinstance(v, (int, float))} if isinstance(o, dict) else {}
mine = [l for f, j in files.items() if isinstance(j, dict) for l in j.get("lines", [])
        if (f.relative_to(a.run).parts[0], l.get("id")) in posed and weights(l.get("overtone"))]
peaks = [max(weights(l["overtone"]).values()) for l in mine]
middle, wanted = (statistics.median, a.median) if a.median else (statistics.mean, a.mean)
level = lambda g: middle([min(1, p * g) for p in peaks])
low, high = 0.0, 20.0
for _ in range(60 if wanted else 0):
    mid = (low + high) / 2
    low, high = (mid, high) if level(mid) < wanted else (low, mid)
gain = high if wanted else 1.0


KINDS = ({"joy", "cheekiness"}, {"sadness", "grief", "fear", "anger", "disgust", "pain"})


def against(o):  # the channels of the other kind than the strongest
    w = weights(o)
    top = max(w, key=w.get) if w else None
    return next((KINDS[1 - k] for k in (0, 1) if top in KINDS[k]), set())


def stronger(o):
    w = weights(o)
    other, most = against(o), max(w.values(), default=0) * gain
    for c, v in w.items():
        o[c] = round(min(1, v * gain, a.under * most if c in other else 1), 3)


for l in mine:
    l["damp_hard"] = sorted(against(l["overtone"]))
    stronger(l["overtone"])
    stronger(l.get("after"))
    for p in l.get("phrases") or []:
        if isinstance(p, dict): stronger(p.get("overtone"))
for f, j in files.items():
    to = a.out / f.relative_to(a.run)
    to.parent.mkdir(parents=True, exist_ok=True)
    to.write_text(json.dumps(j, ensure_ascii=False, indent=1))
print(f"{len(mine)} posed lines: strongest channel's {middle.__name__} {level(1):.3f} -> {level(gain):.3f} "
      f"(gain {gain:.3f}, {sum(p * gain >= 1 for p in peaks)} lines at 1)")
