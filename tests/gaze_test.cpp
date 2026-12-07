// Checks the player's gaze (player/src/gaze_director.hpp and gaze.hpp). No pack needed.
//   gaze_test
#include <cmath>
#include <cstdio>
#include <string>
#include <vector>

#include "gaze.hpp"
#include "gaze_director.hpp"

#define CHECK(what) \
    if (!(what)) return std::printf("line %d: failed: %s\n", __LINE__, #what), 1

using namespace bfa;

const double STEP = 1 / 60.0;
const GazeMoods SAD = {0, 0, 0, 1, 0, 0, 0};

bool near(float a, float b, float allowed = 0.01f)
{
    return std::abs(a - b) <= allowed;
}

Quat about(Vec axis, float degrees)
{
    float half = degrees / DEGREES / 2;
    return {axis.x * std::sin(half), axis.y * std::sin(half), axis.z * std::sin(half), std::cos(half)};
}

// One line: 2 s of nobody speaking, then 9 s of speech with a pause at 4.0-4.6 s whose next words are sad, then
// 6 s of nobody speaking.
struct Run
{
    std::vector<GazeAim> aims; // 60 a second
    bool left_at_pause = false, away_before_pause = false;
    float furthest = 0;
};

// camera: where it is, in degrees to the looker's right of the target and below it; null: not known.
Run run(uint32_t seed, float hold, const GazeAim* camera = nullptr)
{
    const std::vector<GazeBeat> beats = {{0.1f, {1, 0, 0, 0, 0, 0, 0}, kGazeStart, 0.1f, 4.0f}, {4.0f, SAD, kGazePause, 4.6f, 8.5f}};
    GazeView view{{0, 0, 170}, {150, 20, 165}};
    if (camera) view.camera_known = GazePosition(view, *camera, view.camera);
    GazeSettings settings;
    settings.away = GazeAwayFromHold(hold);
    GazeDirector director(seed);
    Run out;
    for (int step = 0; step < 17 * 60; ++step)
    {
        double now = 50 + step * STEP;
        float spoken = float(step * STEP) - 2;
        GazeLine line{7, spoken, 9, &beats};
        bool was_on = out.aims.empty() || out.aims.back().on_target;
        out.aims.push_back(director.Update(now, spoken >= 0 && spoken < 9 ? &line : nullptr, view, settings));
        const GazeAim& aim = out.aims.back();
        if (was_on && !aim.on_target && spoken >= 4.0f && spoken < 4.05f) out.left_at_pause = true;
        if (!aim.on_target && spoken < 4.0f) out.away_before_pause = true;
        out.furthest = std::max(out.furthest, std::hypot(aim.right, aim.down));
    }
    return out;
}

int director()
{
    // The same seed gives the same eyes.
    Run first = run(1234, 1), again = run(1234, 1);
    for (size_t i = 0; i < first.aims.size(); ++i)
        CHECK(first.aims[i].right == again.aims[i].right && first.aims[i].down == again.aims[i].down);

    int left = 0, runs = 300;
    for (int seed = 1; seed <= runs; ++seed)
    {
        Run r = run(seed * 7919, 1);
        // The conversation opens on the target, and the eyes are there for its first three seconds.
        for (int step = 0; step < 3 * 60; ++step) CHECK(r.aims[step].on_target && r.aims[step].right == 0 && r.aims[step].down == 0);
        left += r.left_at_pause;
        size_t away_since = 0;
        for (size_t i = 0; i < r.aims.size(); ++i)
        {
            const GazeAim& aim = r.aims[i];
            // Within what eyes do, and never a jump: a saccade takes a few frames.
            CHECK(std::abs(aim.right) <= kMaxGazeRight + 0.01f && aim.down <= kMaxGazeDown + 0.01f && aim.down >= -kMaxGazeUp - 0.01f);
            if (i) CHECK(std::hypot(aim.right - r.aims[i - 1].right, aim.down - r.aims[i - 1].down) < 16);
            // Every look away comes back, at the latest after the longest thought (5 s).
            if (aim.on_target) away_since = i + 1;
            CHECK(i - std::min(i, away_since) < 5.2 * 60);
        }
        CHECK(r.aims.back().on_target || r.aims.size() - away_since < 1.3 * 60); // only an idle glance may be under way
        if (r.left_at_pause)
        {
            // Well off the target while away, and back on it afterwards.
            size_t pause = size_t((2 + 4.0) * 60);
            float most = 0;
            size_t back = pause + 6;
            for (; back < r.aims.size() && !r.aims[back].on_target; ++back) most = std::max(most, std::hypot(r.aims[back].right, r.aims[back].down));
            CHECK(most > 4 && most < 40);
            CHECK(back < r.aims.size() && back - pause >= size_t(0.6 * 60) - 2);
            size_t settled = std::min(back + 30, r.aims.size() - 1);
            CHECK(r.aims[settled].on_target ? near(r.aims[settled].right, 0, 0.05f) && near(r.aims[settled].down, 0, 0.05f) : true);
        }
        // "Never looks away" does not, at the pause or between lines.
        Run held = run(seed * 7919, 2);
        CHECK(held.furthest == 0);
    }
    // Sad words: the eyes leave at about 85% of such pauses (less the runs in which they were already away).
    CHECK(left > runs * 0.6 && left < runs * 0.95);
    std::printf("director: the eyes left at the sad pause in %d of %d runs; ", left, runs);

    // An aim is a place in the world: on the target, or so many degrees to the looker's right of it and below.
    GazeView view{{0, 0, 170}, {200, 0, 170}};
    float at[3];
    CHECK(GazePosition(view, {0, 0, true}, at) && near(at[0], 200) && near(at[1], 0) && near(at[2], 170));
    CHECK(GazePosition(view, {10, 5, false}, at));
    CHECK(near(std::atan2(at[1], at[0]) * DEGREES, 10, 0.01f) && near(std::atan2(170 - at[2], std::hypot(at[0], at[1])) * DEGREES, 5, 0.01f));
    GazeView nowhere{{0, 0, 170}, {0, 0, 170}};
    CHECK(!GazePosition(nowhere, {}, at));
    return 0;
}

int curves()
{
    const Vec UP{0, 0, 1};
    // A head at eye height 170 that faces +X; its bone has +Z up. Then the same head turned to face elsewhere,
    // tilted, and with a bone whose +X is up (as a MetaHuman's is): the curves must not change.
    struct Case
    {
        Quat turn, bone;
    } cases[] = {
            {{}, {}},
            {about(UP, 90), {}},
            {about(UP, -140) * about({0, 1, 0}, 12), {}},
            {about(UP, 30), about({0, 1, 0}, -90)},
    };
    for (auto& [turn, bone] : cases)
    {
        Quat head = turn * bone;
        Vec centre{20, -40, 170};
        auto world = [&](Vec local) { return centre + turn.rotate(local); }; // local: x ahead, y right, z up
        int up_axis = axis_along(bone, UP);                                  // found on the level head
        HeadFrame frame = head_frame(world({0, -3, 0}), world({0, 3, 0}), head, up_axis);
        CHECK(frame.ok);
        CHECK(near((frame.forward - turn.rotate({1, 0, 0})).length(), 0, 0.001f) && near((frame.up - turn.rotate(UP)).length(), 0, 0.001f));

        auto looking = [&](float right, float up, float distance, int eye) {
            float flat = std::cos(up / DEGREES) * distance;
            Vec point = world({flat * std::cos(right / DEGREES), flat * std::sin(right / DEGREES), std::sin(up / DEGREES) * distance});
            return look_at(frame, world({0, eye ? 3.0f : -3.0f, 0}), point, eye);
        };
        // Straight ahead and far away: nothing. Near: the eyes converge, each turning inward by atan(3 / 60).
        for (int eye = 0; eye < 2; ++eye)
            for (float value : looking(0, 0, 100000, eye)) CHECK(near(value, 0, 0.001f));
        float inward = std::atan2(3.0f, 60.0f) * DEGREES / DEGREES_INWARD;
        CHECK(near(looking(0, 0, 60, 0)[1], inward, 0.001f) && looking(0, 0, 60, 0)[0] == 0); // left eye: to the right
        CHECK(near(looking(0, 0, 60, 1)[0], inward, 0.001f) && looking(0, 0, 60, 1)[1] == 0); // right eye: to the left
        // To the character's right, left, up and down, far away: so many degrees per unit, one curve of each pair.
        for (int eye = 0; eye < 2; ++eye)
        {
            EyeCurves right = looking(15, 0, 100000, eye), left = looking(-12, 0, 100000, eye);
            EyeCurves up = looking(0, 10, 100000, eye), down = looking(0, -20, 100000, eye);
            // Looking right is inward for the left eye (0) and outward for the right one; looking left the reverse.
            CHECK(near(right[1], 15 / (eye ? DEGREES_OUTWARD : DEGREES_INWARD), 0.002f) && right[0] == 0 && near(right[2] + right[3], 0, 0.002f));
            CHECK(near(left[0], 12 / (eye ? DEGREES_INWARD : DEGREES_OUTWARD), 0.002f) && left[1] == 0);
            CHECK(near(up[2], 10 / DEGREES_UP, 0.002f) && up[3] == 0 && near(up[0] + up[1], 0, 0.002f));
            CHECK(near(down[3], 20 / DEGREES_DOWN, 0.002f) && down[2] == 0);
            // Never past 1.
            CHECK(looking(80, 0, 1000, eye)[1] == 1 && looking(0, -70, 1000, eye)[3] == 1);
        }
        // The director's aim, through to the curves: 10 degrees to the right of someone straight ahead, and 5 down.
        Vec target = world({200, 0, 0});
        GazeView view{{centre.x, centre.y, centre.z}, {target.x, target.y, target.z}};
        float at[3];
        CHECK(GazePosition(view, {10, 5, false}, at));
        EyeAngles seen = angles_of(frame, Vec{at[0], at[1], at[2]} - centre);
        if (near(frame.up.z, 1, 0.001f)) CHECK(near(seen.right, 10, 0.05f) && near(seen.up, -5, 0.05f)); // level heads only
        CHECK(seen.right > 5 && seen.up < 0);

        // Calibration: an eye bone turned 20 degrees to the right and 8 up from its rest reads as that, whatever
        // way the bone itself lies, and though the head has moved since.
        Quat lie = about({0.6f, 0, 0.8f}, 70);
        Quat rest_in_head = eye_in_head(head, turn * lie);
        Quat nod = about(turn.rotate({0, 1, 0}), 10) * about(UP, 25);
        Quat head_now = nod * head;
        HeadFrame now = head_frame(nod.rotate(world({0, -3, 0})), nod.rotate(world({0, 3, 0})), head_now, up_axis);
        Quat eye_now = nod * turn * about(UP, 20) * about({0, 1, 0}, -8) * lie;
        EyeAngles turned = eye_turn(now, head_now, rest_in_head, eye_now);
        CHECK(now.ok && near(turned.right, 20, 0.05f) && near(turned.up, 8, 0.05f));
    }
    // Reach: lost past the limit, found again only a little inside it.
    CHECK(within_reach({REACH_SIDE - 1, 0}, true) && !within_reach({REACH_SIDE + 1, 0}, true) && !within_reach({0, -REACH_UP - 1}, true));
    CHECK(!within_reach({REACH_SIDE - 1, 0}, false) && within_reach({REACH_SIDE * REACH_AGAIN - 1, 0}, false));
    // Eyes at the same place, or a head bone that is not a rotation: no frame.
    CHECK(!head_frame({1, 1, 1}, {1, 1, 1}, {}, 4).ok && !head_frame({0, -3, 0}, {0, 3, 0}, {NAN, 0, 0, 1}, 4).ok);
    return 0;
}

// Nobody looks into the camera.
int camera()
{
    auto apart = [](const GazeAim& aim, const GazeAim& from) { return std::hypot(aim.right - from.right, aim.down - from.down); };
    int away = 0, runs = 200;
    for (int seed = 1; seed <= runs; ++seed)
    {
        // A camera over the listener's shoulder, 14 degrees to the looker's right of the listener and a little
        // above: every look away goes to the listener's other side and stays 20 degrees clear of the lens, and
        // on the way there and back the eyes are never nearer the lens than the listener is.
        const GazeAim shoulder{14, -3};
        Run r = run(seed * 7919, 0, &shoulder);
        size_t since = 0;
        for (size_t i = 0; i < r.aims.size(); ++i)
        {
            const GazeAim& aim = r.aims[i];
            CHECK(aim.right < 0.01f && !aim.past_camera);
            CHECK(apart(aim, shoulder) >= apart({}, shoulder) - 0.01f);
            if (aim.on_target) since = i + 1;
            if (i - std::min(i, since) > 12) CHECK(apart(aim, shoulder) >= 20 - 0.01f); // the saccade is over
            away += !aim.on_target;
        }
        // The same conversation with the camera behind the looker goes as with no camera at all.
        const GazeAim behind{170, 0};
        Run plain = run(seed * 7919, 0), unseen = run(seed * 7919, 0, &behind);
        for (size_t i = 0; i < plain.aims.size(); ++i)
            CHECK(plain.aims[i].right == unseen.aims[i].right && plain.aims[i].down == unseen.aims[i].down);
    }
    CHECK(away > runs * 60); // and the eyes do still leave the listener

    // The camera right beside the listener's head, 3 degrees to the right: the eyes rest 5 to the left, on the
    // listener still, so that the eyeline passes the lens 8 degrees off; whatever else, never nearer than that.
    for (int seed = 1; seed <= 50; ++seed)
    {
        const GazeAim beside{3, 0};
        Run r = run(seed * 104729, 1, &beside);
        CHECK(r.aims[0].on_target && r.aims[0].past_camera && near(r.aims[0].right, -5) && near(r.aims[0].down, 0));
        for (const GazeAim& aim : r.aims) CHECK(apart(aim, beside) >= 8 - 0.01f);
    }
    // The camera where the listener's head is (seen through their eyes): just below the lens.
    const GazeAim head{0, 0};
    Run through = run(77, 2, &head);
    for (const GazeAim& aim : through.aims) CHECK(aim.on_target && aim.past_camera && near(aim.right, 0) && near(aim.down, 8));

    // The camera cuts to where the eyes are resting: they go back to the listener at once.
    const std::vector<GazeBeat> beats = {{0.1f, SAD, kGazeStart, 0.1f, 4.0f}, {4.0f, SAD, kGazePause, 4.6f, 8.5f}};
    GazeView view{{0, 0, 170}, {150, 20, 165}};
    GazeSettings settings;
    settings.away = 2;
    int cuts = 0;
    for (uint32_t seed = 1; seed <= 100; ++seed)
    {
        GazeDirector director(seed * 31337);
        view.camera_known = false;
        for (int step = 0; step < 12 * 60; ++step)
        {
            GazeLine line{9, float(step * STEP), 12, &beats};
            GazeAim aim = director.Update(100 + step * STEP, &line, view, settings);
            if (aim.on_target || std::hypot(aim.right, aim.down) < 4) continue;
            CHECK(view.camera_known = GazePosition(view, aim, view.camera));
            CHECK(director.Update(100 + (step + 1) * STEP, &line, view, settings).on_target);
            ++cuts;
            break;
        }
    }
    CHECK(cuts > 50);
    return 0;
}

// A look the game itself gives a line goes before eye contact.
int authored()
{
    // The game's numbers: 0 is "the line has none"; every other is a look, known by name or not.
    CHECK(!authored_look(0));
    CHECK(std::wstring(authored_look(2)) == L"down" && std::wstring(authored_look(9)) == L"around");
    for (int look = 1; look < 256; ++look) CHECK(authored_look(uint8_t(look)));

    // A face in full eye contact whose line looks down: the eyes are the game's within GAZE_YIELD, sooner than when
    // a conversation just ends, and stay so however long the look lasts. Once it is over, eye contact comes back.
    float weight = 1, ended = 1;
    int frames = 0;
    for (; weight > 0; ++frames)
    {
        float before = weight;
        weight = gaze_weight(weight, true, true, float(STEP));
        ended = gaze_weight(ended, false, false, float(STEP));
        CHECK(weight < before && weight < ended);
    }
    CHECK(near(float(frames * STEP), GAZE_YIELD, 0.02f));
    for (int frame = 0; frame < 600; ++frame) CHECK((weight = gaze_weight(weight, true, true, float(STEP))) == 0);
    for (frames = 0; weight < 1; ++frames) weight = gaze_weight(weight, true, false, float(STEP));
    CHECK(near(float(frames * STEP), GAZE_IN, 0.02f));
    // The look holds off eye contact that is about to start, too; and a face outside any conversation stays out.
    CHECK(gaze_weight(0, true, true, 0.1f) == 0 && gaze_weight(0, false, true, 0.1f) == 0 && gaze_weight(0, false, false, 0.1f) == 0);
    CHECK(near(gaze_weight(0.5f, false, false, 0.1f), 0.5f - 0.1f / GAZE_OUT, 0.001f));
    return 0;
}

int main()
{
    if (director() || curves() || camera() || authored()) return 1;
    std::puts("eye curves: ok");
    return 0;
}
