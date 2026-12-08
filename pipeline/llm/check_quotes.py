"""Check every quotation Qwen cited in its readings against the game script.

  python3 -I check_quotes.py <script.txt> <conv_out dir>  -> prints counts and the quotes not found
"""
import glob
import json
import re
import sys

norm = lambda s: re.sub(r"\s+", " ", s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
                        .replace("…", "...").replace("–", "-").replace("—", "-")).strip().lower()
script = norm(open(sys.argv[1]).read())
found = missing = 0
bad = []
for f in sorted(glob.glob(sys.argv[2] + "/*.json")):
    if f.endswith(".raw.json"):
        continue
    d = json.load(open(f))
    texts = [d.get("story_moment", ""), d.get("relationship", "")]
    for ln in d["lines"]:
        texts += [ln.get("reasoning", ""), ln.get("undertone", ""), ln.get("surface", "")]
        texts += [p.get("note", "") for p in ln.get("phrases", [])]
    for t in texts:
        # quotes in '...' or "..." or curly quotes, at least 3 words
        for q in re.findall(r"[‘'“\"]([^‘’'“”\"]{8,}?)[’'”\"](?=[\s,.;:)!?—-]|$)", t):
            if len(q.split()) < 3:
                continue
            core = norm(q).strip(" .,!?")
            if core in script:
                found += 1
            else:
                missing += 1
                bad.append((d["conversation"], q))
print(f"quotes checked: {found + missing}, found verbatim: {found}, not found: {missing}")
for c, q in bad:
    print(f"  {c}: {q}")
