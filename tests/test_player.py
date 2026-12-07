"""The parts of the player that need no pack: each is a C++ program built from player/src for this machine.

Not covered here, because it only exists inside the game: finding a face and hooking its node, and who looks at whom
in a conversation (player/src/main.cpp).
"""
from conftest import ROOT, run


def test_curves(native):
    """What a line and eye contact do to a face's curves (curves.hpp)."""
    assert run(native("curves_test")).strip() == "ok"


def test_config(native):
    """How config.ini is read, and that the one the mod ships with says what the code's defaults say (config.hpp)."""
    assert run(native("config_test"), ROOT / "player/BetterFacialAnimations/config.ini").strip() == "ok"


def test_gaze(native):
    """Where the eyes go and when, and the eye curves for it (gaze_director.hpp, gaze.hpp)."""
    assert run(native("gaze_test")).strip().endswith("eye curves: ok")
