// Checks how the player reads config.ini (player/src/config.hpp).
//   config_test <the config.ini that ships with the mod>
#include <cstdio>
#include <sstream>

#include "config.hpp"

#define CHECK(what) \
    if (!(what)) return std::printf("line %d: failed: %s\n", __LINE__, #what), 1

struct Read
{
    bfa::Config config;
    std::vector<std::string> unusable;
};

Read read(const std::string& text)
{
    Read out;
    std::istringstream file(text);
    out.unusable = out.config.read(file);
    return out;
}

int main(int, char** argv)
{
    const bfa::Config defaults;

    // The file the mod ships with is read whole, and says what the code's defaults say.
    {
        bfa::Config shipped;
        shipped.enabled = shipped.gaze = false;
        shipped.strength = shipped.linger = shipped.mouth_rest = shipped.upper_lip_max = shipped.gaze_hold = -1;
        shipped.debug = shipped.gaze_calibrate = true;
        CHECK(shipped.read(std::filesystem::path(argv[1])).empty());
        CHECK(shipped.enabled && shipped.gaze && !shipped.debug && !shipped.gaze_calibrate);
        CHECK(shipped.strength == defaults.strength && shipped.linger == defaults.linger && shipped.mouth_rest == defaults.mouth_rest);
        CHECK(shipped.upper_lip_max == defaults.upper_lip_max && shipped.gaze_hold == defaults.gaze_hold);
    }

    // Values as people write them: spaces, comments after the value, any letter case, Windows line ends, a
    // byte-order mark.
    {
        Read got = read("\xEF\xBB\xBF" "enabled = False ; off for now\r\n  strength=0.5   # subtle\r\nDebug = true\ndebug = YES\n"
                        "gaze = off\n\n; a comment\n# another\ngaze_calibrate = 1\nlinger = 2\nmouth_rest = .25\nupper_lip_max = 1e-1\n");
        CHECK(got.unusable.size() == 1 && got.unusable[0] == "Debug = true"); // names are as documented: lower case
        CHECK(!got.config.enabled && got.config.debug && !got.config.gaze && got.config.gaze_calibrate);
        CHECK(got.config.strength == 0.5f && got.config.linger == 2 && got.config.mouth_rest == 0.25f && got.config.upper_lip_max == 0.1f);
        CHECK(got.config.gaze_hold == defaults.gaze_hold);
    }

    // Numbers outside their range become the nearest value inside it.
    {
        Read got = read("strength = 9\nlinger = -3\nmouth_rest = 100\nupper_lip_max = 2\ngaze_hold = 2.5\n");
        CHECK(got.unusable.empty());
        CHECK(got.config.strength == 2 && got.config.linger == 0 && got.config.mouth_rest == 5 && got.config.upper_lip_max == 1 && got.config.gaze_hold == 2);
    }

    // What cannot be used changes nothing and is reported: a mistyped setting keeps its default.
    {
        Read got = read("enabled = maybe\nstrength = abc\nlinger = 1,5\nmouth_rest =\ngaze_hold = nan\nupper_lip_max = inf\n"
                        "strenght = 1.5\njust words\ndebug\ngaze = truee\nstrength = 1.5x\n");
        CHECK(got.unusable.size() == 11);
        CHECK(got.config.enabled && got.config.gaze && !got.config.debug);
        CHECK(got.config.strength == defaults.strength && got.config.linger == defaults.linger && got.config.mouth_rest == defaults.mouth_rest);
        CHECK(got.config.gaze_hold == defaults.gaze_hold && got.config.upper_lip_max == defaults.upper_lip_max);
    }

    // No file: the defaults, and a word about it.
    {
        bfa::Config none;
        CHECK(none.read(std::filesystem::path("no such folder/config.ini")).size() == 1 && none.enabled && none.strength == defaults.strength);
    }
    return std::puts("ok"), 0;
}
