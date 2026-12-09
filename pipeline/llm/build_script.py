"""Game.locres JSON -> one plain-text script: story cutscenes in act order, then every voiced dialogue sequence.

  python3 -I build_script.py <en-US.json> <script.txt>
"""
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from keys import split_key  # noqa: E402

d = json.load(open(sys.argv[1]))
out = []


def actkey(ns):
    m = re.match(r"ST_CS_(\d+)_(\d+)_(\d+)", ns)
    return tuple(int(x) for x in m.groups()) + (ns,) if m else (99, 99, 99, ns)


def clean(t):
    return t.replace("\r", " ").replace("\n", " ").strip()


out.append("=== PART 1: MAIN STORY CUTSCENES, IN STORY ORDER ===")
out.append("Each cutscene line is numbered; cite it as <cutscene id>#<number>, e.g. 1_6_3_ScielTheWarrior#5.")
for ns in sorted((k for k in d if k.startswith("ST_CS_")), key=actkey):
    title = re.sub(r"^ST_CS_[\d_]+?_(?=[A-Za-z])", "", ns)
    out.append(f"\n## Cutscene {ns[6:]}")
    rows = []
    for k, v in d[ns].items():
        m = re.match(r"^(\d+)(?:_\d+)?_([A-Za-z][\w]*)$", k)
        if m:
            rows.append((int(m.group(1)), k, m.group(2), v))
        else:
            rows.append((10**6, k, "?", v))
    for i, (_, k, who, v) in enumerate(sorted(rows), 1):
        out.append(f"{i} {who}: {clean(v)}")

out.append("\n=== PART 2: VOICED DIALOGUE SEQUENCES (camp talks, relationship scenes, area conversations) ===")
out.append("Each block is one conversation. Conversation ids: Camp* = at the expedition camp; Rd<Name>Sc<N> = "
           "relationship scene N with that companion (N rises as the bond deepens). Line ids are <conversation>_<nn>.")
for ns in sorted(k for k in d if k.startswith("ST_DS_")):
    convs = {}
    for k, v in d[ns].items():
        if not split_key(k):
            convs.setdefault("misc", []).append((0, "?", v))
            continue
        n, conv, who = split_key(k)
        convs.setdefault(conv, []).append((n, who, v))
    out.append(f"\n# {ns[3:]}")
    for conv in sorted(convs):
        out.append(f"\n## {conv}")
        for n, who, v in sorted(convs[conv]):
            out.append(f"[{conv}_{n:02d}] {who}: {clean(v)}")

open(sys.argv[2], "w").write("\n".join(out) + "\n")
print(len("\n".join(out)), "chars")
