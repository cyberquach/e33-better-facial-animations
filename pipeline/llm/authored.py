"""The face the game's own animators gave each dialogue line: expression, strength and eye direction.

A dialogue blueprint builds each line from a "Make S_Dialogue_AnimationParameters" node. Cooked, that is one
assignment per member the animator changed (members left alone keep the struct's defaults: Neutral, strength 0.2, no
look), which this reads straight from the bytecode. Lines whose parameters are a plain literal are all the default.

  retoc to-legacy --no-shaders --no-script-objects -f /Narrative/ <game>/Sandfall/Content/Paks <folder>
  python3 -I authored.py <folder> <authored.json>

Writes {table: {line key: {"expression", "strength", "eyes", "blueprint"}}} for every line that has an expression
other than Neutral or a look; "eyes" only when the animator set one. overtone_run.py --authored gives it to the LLM.
"""
import collections
import json
import pathlib
import re
import struct
import sys

# E_Expressions_Metahuman, value -> display name (read from the cooked enum; 31 is its MAX).
EXPRESSIONS = ("Neutral", "Amusement", "Anger", "Anxiety", "Aversion", "Concern", "Dejection", "Disdain", "Disgust",
               "Fear", "Grief", "Indignation", "Joy", "Laughter", "Melancholy", "Rage", "Revulsion", "Satisfaction",
               "Sterness", "Terror", "Concer", "Slight Shock", "Watching", "Sad", "Eyes Closed", "Confuse", "Crying",
               "Determination", "Eyes Open", "EyebrowsUp", "EyebrowsDown")
# E_Facial_LookAt, value -> where the eyes go (0: no look).
LOOKS = (None, "up", "down", "right", "left", "up-right", "up-left", "down-right", "down-left", "looking around")
DEFAULT_STRENGTH = 0.2  # S_Dialogue_AnimationParameters' default FacialExpressionStrength
PARAMS, LINE = "K2Node_MakeStruct_S_Dialogue_AnimationParameters", "K2Node_MakeStruct_FRichDialogueLine"

# EX_Let <property> EX_StructMemberContext <member> EX_LocalVariable <variable>, then the value's expression.
# A property is a field path: one name (index, number) and its owner.
ASSIGN = re.compile(rb"\x0f\x01\x00\x00\x00(.{8}).{4}\x42\x01\x00\x00\x00(.{8}).{4}\x00\x01\x00\x00\x00(.{4})(.{4}).{4}", re.S)
# EX_TextConst from a string table: the table object, then EX_StringConst table id and EX_StringConst key.
TABLE_TEXT = re.compile(rb"\x29\x04.{4}\x1f([^\x00]*)\x00\x1f([^\x00]*)\x00", re.S)


def names(uasset):
    """The name table of a legacy .uasset (UE 5.4)."""
    d = uasset.read_bytes()
    n, = struct.unpack_from("<i", d, 0x20)  # the package name, then flags, name count, name offset
    _flags, count, p = struct.unpack_from("<Iii", d, 0x24 + n)
    out = []
    for _ in range(count):
        n, = struct.unpack_from("<i", d, p)
        if n > 0:
            out.append(d[p + 4:p + 4 + n - 1].decode("latin1"))
            p += 4 + n + 4
        else:
            out.append(d[p + 4:p + 4 - 2 * n - 2].decode("utf-16-le"))
            p += 4 - 2 * n + 4
    return out


def lines(base):
    """-> [(table, key, {member: value})] for the lines of one blueprint (path without extension) that are built
    from an animation-parameters node."""
    name = names(base.with_suffix(".uasset"))
    if PARAMS not in name:
        return []
    d = base.with_suffix(".uexp").read_bytes()
    params, rich = collections.defaultdict(dict), collections.OrderedDict()
    for m in ASSIGN.finditer(d):
        member, _ = struct.unpack("<ii", m.group(1))
        var, = struct.unpack("<i", m.group(3))
        node, = struct.unpack("<i", m.group(4))
        if m.group(1) != m.group(2) or not (0 <= member < len(name) and 0 <= var < len(name)):
            continue
        what, p = name[member].rsplit("_", 2)[0], m.end()
        if name[var] == PARAMS:
            if d[p] == 0x24:  # EX_ByteConst
                params[node][what] = d[p + 1]
            elif d[p] == 0x37:  # EX_DoubleConst
                params[node][what] = round(struct.unpack_from("<d", d, p + 1)[0], 3)
        elif name[var] == LINE:
            line = rich.setdefault(node, {})
            if what == "LineText":
                t = TABLE_TEXT.match(d, p)
                if t:
                    line["text"] = (t.group(1).decode().rsplit(".", 1)[-1], t.group(2).decode())
            elif what == "AnimationParameters" and d[p] == 0x00:  # EX_LocalVariable: a parameters node
                v, n = struct.unpack_from("<ii", d, p + 5)
                if 0 <= v < len(name) and name[v] == PARAMS:
                    line["params"] = n
    return [(*line["text"], params[line["params"]]) for line in rich.values() if "text" in line and "params" in line]


def main():
    root, out = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
    found, blueprints, clash = collections.defaultdict(dict), 0, 0
    counts = collections.Counter()
    for uasset in sorted(root.rglob("*.uasset")):
        if not uasset.with_suffix(".uexp").exists():
            continue
        try:
            got = lines(uasset.with_suffix(""))
        except (struct.error, IndexError, UnicodeDecodeError):
            continue
        blueprints += bool(got)
        for table, key, p in got:
            expression, look = p.get("FacialExpression", 0), p.get("EyesLookAtDirection", 0)
            if not (0 < expression < len(EXPRESSIONS)) and not (0 < look < len(LOOKS)):
                continue
            entry = {"expression": EXPRESSIONS[expression] if expression < len(EXPRESSIONS) else "Neutral",
                     "strength": p.get("FacialExpressionStrength", DEFAULT_STRENGTH)}
            if 0 < look < len(LOOKS):
                entry["eyes"] = LOOKS[look]
            entry["blueprint"] = uasset.stem
            old = found[table].get(key)
            if old and {k: v for k, v in old.items() if k != "blueprint"} != {k: v for k, v in entry.items() if k != "blueprint"}:
                clash += 1  # the same line built twice, differently (two branches): the first stays
                continue
            found[table][key] = entry
            counts[entry["expression"]] += not old
    out.write_text(json.dumps(found, ensure_ascii=False, indent=1, sort_keys=True))
    print(f"{sum(len(v) for v in found.values())} lines with a face of their own in {len(found)} tables "
          f"({blueprints} blueprints build lines from a parameters node; {clash} lines built twice, differently)")
    print("by expression:", counts.most_common())


if __name__ == "__main__":
    main()
