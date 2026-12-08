"""Match every baked voice line to its subtitle text in Game.locres.

A voice file VO_<kind>_<...>_<Conv>_<nn>_<Speaker>[_ALTxx][_vv] pairs with the locres key <nn>_<Conv>_<Speaker>
(in some ST_* table). Lines with no text (breaths, efforts, enemy noises) stay unmatched: they keep Audio2Emotion.

  python3 -I map_lines.py <bake/en> <en-US.json> <lines.json>
"""
import collections
import json
import pathlib
import re
import sys

bake, loc_p, out_p = sys.argv[1:]
loc = json.load(open(loc_p))
by_nn_spk = collections.defaultdict(list)
for ns, kv in loc.items():
    for k, v in kv.items():
        m = re.match(r"^(\d+)_(.+)_([A-Za-z]+)$", k)
        if m:
            by_nn_spk[(int(m.group(1)), m.group(3).lower())].append((ns, m.group(2), k, v))

lines, unmatched = [], collections.Counter()
for p in sorted(pathlib.Path(bake).rglob("*.npz")):
    stem = re.sub(r"(_ALT\d+)?(_\d+)?$", "", p.stem) if re.search(r"_[A-Za-z]+_\d+$", p.stem) else p.stem
    stem = re.sub(r"_ALT\d+$", "", stem)
    m = re.match(r"^(.*)_(\d+)_([A-Za-z]+)$", stem)
    best = None
    if m:
        prefix, nn, spk = m.group(1), int(m.group(2)), m.group(3).lower()
        for ns, conv, k, v in by_nn_spk.get((nn, spk), []):
            if prefix.lower().endswith(conv.lower()) and (best is None or len(conv) > len(best[1])):
                best = (ns, conv, k, v)
    rel = str(p.relative_to(bake))[:-4]
    if best:
        ns, conv, k, v = best
        lines.append({"file": rel, "ns": ns, "conv": f"{ns}/{conv}", "key": k, "nn": int(m.group(2)),
                      "speaker": m.group(3), "text": v})
    else:
        unmatched[str(p.parent.relative_to(bake)).split("/")[-1]] += 1

json.dump(lines, open(out_p, "w"), ensure_ascii=False, indent=0)
convs = collections.Counter(l["conv"] for l in lines)
kinds = collections.Counter(l["file"].split("/")[4] if l["file"].count("/") > 4 else l["file"].split("/")[0]
                            for l in lines)
print(f"matched {len(lines)} lines in {len(convs)} conversations; unmatched {sum(unmatched.values())}")
print("matched by kind:", kinds.most_common(12))
print("unmatched by folder:", unmatched.most_common(12))
