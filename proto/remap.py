"""Add MetaHuman CTRL curve tracks to bfa_e33.py outputs, from the game's mh_arkit_mapping_pose dump (BFARecon, Ctrl+R).

  python remap.py <mh_arkit_mapping_pose.json> <bfa_e33 output dir>

Each line's 'metahuman' = CTRL_expressions_* curves from bfa_e33.to_metahuman (pose table blend + mouthClose).
"""
import json
import pathlib
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from bfa_e33 import load_mapping, to_metahuman  # noqa: E402


def main():
    mapping = load_mapping(sys.argv[1])
    if mapping is None:
        sys.exit(f"no mapping at {sys.argv[1]}")
    raw = mapping["raw"]
    print(f"{raw['asset']}: {len(mapping['poses'])} poses, {len(mapping['curves'])} CTRL curves kept "
          f"of {len(raw['curves'])}, additive={raw.get('additive')}, base={raw.get('base_pose_index')}")
    n = 0
    for p in sorted(pathlib.Path(sys.argv[2]).glob("*.json")):
        if p.name == "summary.json":
            continue
        rec = json.loads(p.read_text())
        ctrl, missing = to_metahuman(mapping, rec["arkit_names"], np.array(rec["arkit"]))
        rec["metahuman_curves"] = mapping["curves"]
        rec["metahuman"] = np.round(ctrl, 4).tolist()
        rec["arkit_without_mapping"] = missing
        p.write_text(json.dumps(rec))
        n += 1
    print(f"remapped {n} lines; ARKit poses with no mapping row: {missing if n else '-'}")


if __name__ == "__main__":
    main()
