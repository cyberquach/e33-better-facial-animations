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

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from keys import split_key  # noqa: E402

bake, loc_p, out_p = sys.argv[1:]
loc = json.load(open(loc_p))
by_nn = collections.defaultdict(list)  # number -> (table, conversation, speaker, key, text)
for ns, kv in loc.items():
    for k, v in kv.items():
        m = None if re.search(r"_ALT\d+$", k) else split_key(k)
        if m:
            by_nn[m[0]].append((ns, m[1], m[2], k, v))

lines, unmatched = [], collections.Counter()
for p in sorted(pathlib.Path(bake).rglob("*.npz")):
    stem = re.sub(r"(_ALT\d+)?(_\d+)?$", "", p.stem) if re.search(r"_[A-Za-z]+_\d+$", p.stem) else p.stem
    stem = re.sub(r"_ALT\d+$", "", stem)
    best = None
    m = re.match(r"^(.*)_([A-Z]?)(\d+)_([A-Za-z]+)$", stem)
    if m:  # ..._<Conversation>_[A]<nn>_<Speaker>
        prefix, branch, nn, spk = m.group(1).lower(), m.group(2), int(m.group(3)), m.group(4)
        for ns, conv, who, k, v in by_nn.get(nn, []):
            named = conv[:-1] if branch and conv.endswith(branch) else conv
            if (not k.startswith("ST_D_") and who.lower() == spk.lower() and bool(branch) == (named != conv)
                    and prefix.endswith(named.lower()) and (best is None or len(conv) > len(best[1]))):
                best = (ns, conv, k, v, nn, spk)
    if not best and p.stem.startswith("VO_DS_"):  # a text-box dialogue's line: ..._<Conversation>_<nn>[_<Speaker>]
        m = re.match(r"^(.*?)_(\d+)(?:_([A-Za-z]+))?$", stem)
        fits = [(ns, conv, k, v, nn, m.group(3) or who) for nn in ([int(m.group(2))] if m else [])
                for ns, conv, who, k, v in by_nn.get(nn, [])
                if k.startswith("ST_D_") and ("_" + m.group(1).lower()).endswith("_" + conv.lower())]
        longest = max((len(f[1]) for f in fits), default=0)
        fits = [f for f in fits if len(f[1]) == longest]
        best = fits[0] if len(fits) == 1 else None
    rel = str(p.relative_to(bake))[:-4]
    if best:
        ns, conv, k, v, nn, spk = best
        lines.append({"file": rel, "ns": ns, "conv": f"{ns}/{conv}", "key": k, "nn": nn, "speaker": spk, "text": v})
    else:
        unmatched[str(p.parent.relative_to(bake)).split("/")[-1]] += 1

json.dump(lines, open(out_p, "w"), ensure_ascii=False, indent=0)
convs = collections.Counter(l["conv"] for l in lines)
kinds = collections.Counter(l["file"].split("/")[4] if l["file"].count("/") > 4 else l["file"].split("/")[0]
                            for l in lines)
print(f"matched {len(lines)} lines in {len(convs)} conversations; unmatched {sum(unmatched.values())}")
print("matched by kind:", kinds.most_common(12))
print("unmatched by folder:", unmatched.most_common(12))
