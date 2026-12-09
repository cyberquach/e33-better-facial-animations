"""A second pass over the LLM's answers, by hand (or by another reader): sheets to review, and the corrections applied.

    python3 -I review.py sheet <run> <folder> --speaker Verso --tables ST_DS_Camp 'ST_DS_Rd*' \
        [--prosody prosody_en.json --lines lines.json]
    python3 -I review.py apply <run> <out run> <corrections.json>... [--other-language]

sheet writes one text file per table: every conversation with a line of the speaker, all its lines in order, and for
the speaker's directed lines the animators' pose, Audio2Emotion's reading per half second, with --prosody the pitch
(semitones from the speaker's usual) and loudness (dB from their usual) per half second from prosody.py, and the
answer as it is.

apply copies <run> to <out run> with the corrections put in. A corrections file is
  {"<table>/<conversation>": {"<line id>": {"read": "...", "overtone": {...}, "phrases": [{"text", "overtone"}], "after": {...}}}}
and replaces those entries of the line; what it leaves out stays. The phrases' texts must make up the line (letters
only are compared). --other-language: <run> is of another language than the corrections were written on: a line
that has as many phrases there as its correction keeps its own texts and takes the weights in order, another takes
the correction's texts unchecked (llm_variant.py lays phrases over the speech by their length).

--pose-floor F (apply): a correction may not read the animators' pose off the face. On a line they posed, the pose's
own channel stays at F x the pose's strength at least (0.6 at most), in the line's weights, in each phrase in
proportion to how strong that phrase is, and at 0.8 of it in "after". A pose of 0.2, their default, is then a tint
under whatever the reader chose, and one they set to 0.6 stays plainly on the face. Surprise poses count 0.4 of that
(raised brows were what looked comical) and Concern, which is as much worry as a knitted brow, 0.6. Where the reader
leads with the opposite kind (a smile over a dark pose or the reverse) the floor is at most 0.4 of that lead, since
the two at like strength cancel on the face.
"""
import argparse, fnmatch, json, pathlib, re, sys

CH = ("amazement", "anger", "cheekiness", "disgust", "fear", "grief", "joy", "outofbreath", "pain", "sadness")
short = lambda o: " ".join(f"{c[:5]} {v:.2f}".replace("0.", ".") for c, v in sorted((o or {}).items(), key=lambda x: -x[1])) or "neutral"
letters = lambda t: re.sub(r"\W", "", t).lower()


POSES = {**dict.fromkeys(("Amusement", "Joy", "Laughter", "Satisfaction"), (("cheekiness", "joy"), 1.0)),
         **dict.fromkeys(("Sterness", "Determination", "Indignation", "Anger", "Rage", "EyebrowsDown"), (("anger",), 1.0)),
         "Concern": (("anger",), 0.6),
         **dict.fromkeys(("Melancholy", "Sad", "Dejection", "Grief", "Crying"), (("sadness", "grief"), 1.0)),
         **dict.fromkeys(("Anxiety", "Fear", "Terror"), (("fear",), 1.0)),
         **dict.fromkeys(("Slight Shock", "Confuse", "EyebrowsUp"), (("amazement",), 0.4)),
         **dict.fromkeys(("Aversion", "Disdain", "Disgust", "Revulsion"), (("disgust",), 1.0))}


def floored(line, game, factor):
    """The line with its pose's channel kept at the floor; True if anything was raised."""
    channels, share = POSES.get(game["expression"], ((), 0))
    floor = min(0.6, factor * share * game["strength"])
    top = max(line["overtone"].values(), default=0)
    if not channels or not top:
        return False
    raised = False
    parts = [(line["overtone"], 1.0), (line.get("after") or {}, 0.8)] if line.get("after") else [(line["overtone"], 1.0)]
    parts += [(p["overtone"], min(1, max(p["overtone"].values(), default=0) / top)) for p in line.get("phrases") or [] if p.get("overtone")]
    smile, dark = {"joy", "cheekiness"}, {"sadness", "grief", "fear", "anger", "disgust", "pain"}
    for weights, part in parts:
        lead = max(weights, key=weights.get, default=None)
        opposed = lead and ((lead in smile and channels[0] in dark) or (lead in dark and channels[0] in smile))
        least = min(floor * part, 0.4 * weights[lead]) if opposed else floor * part
        if max((weights.get(c, 0) for c in channels), default=0) < least - 0.005:
            weights[channels[0]] = round(least, 2)
            raised = True
    return raised


def sheet(a):
    a.out.mkdir(parents=True, exist_ok=True)
    count = 0
    prosody = json.loads(a.prosody.read_text()) if a.prosody else {}
    wav = {(l["conv"], l["nn"], l["speaker"]): l["file"] for l in json.loads(a.lines.read_text())} if a.prosody else {}
    signed = lambda v: " ".join("." if x is None else f"{x:+.0f}" for x in v)
    for table in sorted(p for p in a.run.iterdir() if p.is_dir() and any(fnmatch.fnmatch(p.name, t) for t in a.tables)):
        rows = []
        for f in sorted(table.glob("*.json")):
            d = json.loads(f.read_text())
            answers = {l.get("id"): l for l in d["lines"]}
            request = d["_meta"]["request"]["lines"]
            if not any(r["speaker"] == a.speaker and r["id"] in answers for r in request):
                continue
            rows.append(f"\n## {table.name}/{f.stem}: {d.get('placement', '')}")
            for r in request:
                game = r.get("game")
                pose = f" <{game['expression']} {game['strength']:g}{' eyes ' + game['eyes'] if game.get('eyes') else ''}>" if game else ""
                mine = r["speaker"] == a.speaker and r["id"] in answers
                rows.append(f"{'*' if mine else ' '}[{r['id']}] {r['speaker']}{pose}: {r['text']}")
                l = answers.get(r["id"])
                if mine:
                    count += 1
                    rows.append(f"    voice {r.get('seconds', 0):g}s: {r.get('audio_per_half_second', '')}")
                    number = re.match(r"\d+", r["id"].removeprefix(f.stem + "_"))
                    p = prosody.get(wav.get((f"{table.name}/{f.stem}", int(number[0]) if number else -1, a.speaker)))
                    if p:
                        rows.append(f"    pitch: {signed(p['pitch'])} (range {p['range']}) | loud: {signed(p['loud'])}")
                    rows.append(f"    now: {short(l['overtone'])} | after: {short(l.get('after'))} | {l.get('read', '')}")
                    phrases = l.get("phrases") or []
                    if len(phrases) > 1:
                        rows += [f"      \"{p.get('text', '')}\" {short(p.get('overtone'))}" for p in phrases]
                elif l:
                    rows.append(f"    ({short(l['overtone'])})")
        (a.out / f"{table.name}.txt").write_text("\n".join(rows) + "\n")
    print(f"{count} lines of {a.speaker} to review, in {a.out}")


def apply(a):
    fixes = {}
    for f in a.corrections:
        for conv, lines in json.loads(f.read_text()).items():
            fixes.setdefault(conv, {}).update(lines)
    done, kept, problems = 0, 0, []
    for f in sorted(a.run.rglob("*.json")):
        d = json.loads(f.read_text())
        conv = f"{f.parent.name}/{f.stem}"
        texts = {r["id"]: r["text"] for r in d.get("_meta", {}).get("request", {}).get("lines", [])}
        poses = {r["id"]: r.get("game") for r in d.get("_meta", {}).get("request", {}).get("lines", [])}
        for l in d.get("lines", []) if isinstance(d, dict) else []:
            fix = fixes.get(conv, {}).get(l.get("id"))
            if not fix:
                continue
            for part in [fix.get("overtone"), fix.get("after")] + [p.get("overtone") for p in fix.get("phrases") or []]:
                for c, v in (part or {}).items():
                    if c not in CH or not 0 <= v <= 1:
                        problems.append(f"{conv} {l['id']}: {c} {v}")
            if fix.get("phrases") and not a.other_language and letters("".join(p["text"] for p in fix["phrases"])) != letters(texts.get(l["id"], "")):
                problems.append(f"{conv} {l['id']}: the phrases are not the line's words")
            own = [p for p in l.get("phrases") or [] if p.get("text", "").strip()]
            l.update({k: fix[k] for k in ("read", "overtone", "phrases", "after") if k in fix})
            if a.other_language and len(fix.get("phrases") or []) == len(own) > 1:
                l["phrases"] = [{"text": p["text"], "overtone": q["overtone"]} for p, q in zip(own, fix["phrases"])]
            if "overtone" in fix and "phrases" not in fix:
                l["phrases"] = [{"text": texts.get(l["id"], "x"), "overtone": fix["overtone"]}]
            l["reviewed"] = True
            done += 1
            if a.pose_floor and poses.get(l["id"]):
                kept += floored(l, poses[l["id"]], a.pose_floor)
        to = a.out / f.relative_to(a.run)
        to.parent.mkdir(parents=True, exist_ok=True)
        to.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    wanted = sum(len(v) for v in fixes.values())
    print(f"{done} of {wanted} corrections put in, the pose's channel kept on {kept}")
    for p in problems:
        print("problem:", p, file=sys.stderr)
    sys.exit(1 if problems or done != wanted else 0)


ap = argparse.ArgumentParser()
sub = ap.add_subparsers(dest="what", required=True)
s = sub.add_parser("sheet")
s.add_argument("run", type=pathlib.Path)
s.add_argument("out", type=pathlib.Path)
s.add_argument("--speaker", required=True)
s.add_argument("--tables", nargs="+", default=["*"])
s.add_argument("--prosody", type=pathlib.Path)
s.add_argument("--lines", type=pathlib.Path)
s = sub.add_parser("apply")
s.add_argument("run", type=pathlib.Path)
s.add_argument("out", type=pathlib.Path)
s.add_argument("corrections", type=pathlib.Path, nargs="+")
s.add_argument("--other-language", action="store_true")
s.add_argument("--pose-floor", type=float, default=0)
a = ap.parse_args()
{"sheet": sheet, "apply": apply}[a.what](a)
