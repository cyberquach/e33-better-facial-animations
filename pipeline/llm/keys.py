"""How the game's text tables name a spoken line, for build_script.py, map_lines.py and overtone_run.py.

  <nn>_<Conversation>_<Speaker>        most voiced lines (ST_DS_*, ST_BK_*, ST_BL_Entries, ...)
  A<nn>_<Conversation>_<Speaker>       a second branch of a conversation: its own conversation, "<Conversation>A"
  ST_D_<Table>_<Conversation>_<nn>     the few voiced lines of the text-box dialogues; the speaker is not named
"""
import re


def split_key(key):
    """-> (number, conversation, speaker) or None."""
    m = re.match(r"^([A-Z]?)(\d+)_(.+?)_([A-Za-z]+)(?:_ALT\d+)?$", key)
    if m:
        return int(m.group(2)), m.group(3) + m.group(1), m.group(4)
    m = re.match(r"^ST_D_[A-Za-z0-9]+_(.+)_(\d+)$", key)
    if m:
        return int(m.group(2)), m.group(1), m.group(1).split("_")[-1]
    return None
