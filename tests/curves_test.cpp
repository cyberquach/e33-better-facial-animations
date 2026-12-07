// Checks what the player does to a face's curves (player/src/curves.hpp). No pack needed.
//   curves_test
#include <cstdio>
#include <cstdlib>
#include <map>
#include <string>

#include "curves.hpp"

#define CHECK(what) \
    if (!(what)) return std::printf("line %d: failed: %s\n", __LINE__, #what), 1

using namespace bfa;

const std::string P = "CTRL_expressions_";

// A pose as the engine holds it: names are numbers the test gives out, one per curve name.
struct Pose
{
    Curves curves{};
    std::map<std::string, uint64_t> names;

    ~Pose() { std::free(curves.elements); }
    uint64_t name(const std::string& curve) { return names.try_emplace(curve, 1000 + names.size()).first->second; }
    void set(const std::string& curve, float value) { add(curves, name(curve), value, std::realloc); }
    // The curve's value; -1 when the pose does not have it.
    float get(const std::string& curve)
    {
        for (int i = 0; i < curves.count; ++i)
            if (curves.elements[i].name == name(curve)) return curves.elements[i].value;
        return -1;
    }
    std::string curve_of(uint64_t name)
    {
        for (auto& [curve, number] : names)
            if (number == name) return curve;
        return "";
    }
};

bool near(float a, float b)
{
    return std::abs(a - b) < 1e-6f;
}

int main()
{
    // By name: only face controls are the mod's, the eye direction never is, a blink only when it is baked.
    CHECK(use_of("SomeOtherCurve", false) == Use::Keep && use_of("SomeOtherCurve", true) == Use::Keep);
    CHECK(use_of(P + "eyeLookUpL", false) == Use::Keep && use_of(P + "eyeLookUpL", true) == Use::Keep);
    CHECK(use_of(P + "eyeBlinkL", false) == Use::Keep && use_of(P + "eyeBlinkL", true) == Use::Blink);
    CHECK(use_of(P + "tongueUp", false) == Use::FadeTongue && use_of(P + "tongueUp", true) == Use::DriveTongue);
    CHECK(use_of(P + "jawOpen", false) == Use::Fade && use_of(P + "jawOpen", true) == Use::Drive);

    // A pack with these curves, a line that has them at these values, and the game's pose under it.
    const char* packed[] = {"jawOpen", "browDownL", "eyeBlinkL", "eyeBlinkR", "tongueUp", "eyeLookUpL", "mouthFunnelUL", "noseWrinkleL"};
    const float values[] = {0.8f, 0.5f, 0.1f, 0.6f, 0.7f, 0.9f, 0.4f, 0.0005f};
    for (float weight : {0.0f, 0.25f, 1.0f})
        for (float tongue : {0.0f, 1.0f})
            for (float strength : {1.0f, 0.5f})
            {
                Pose pose;
                BakedCurves baked;
                for (auto curve : packed) baked.add(P + curve, pose.name(P + curve));
                pose.set(P + "jawOpen", 0.2f);       // driven: blends to the line's
                pose.set(P + "eyeBlinkL", 0.9f);     // the game blinks: the blink stays
                pose.set(P + "eyeBlinkR", 0.0f);     // the line squeezes an eye shut: it shows
                pose.set(P + "eyeLookUpL", 0.3f);    // eye direction: the game's, though the pack has it
                pose.set(P + "mouthPressL", 0.5f);   // a control the line does not have: fades out
                pose.set(P + "tongueOut", 0.5f);     // a tongue control the line does not have
                pose.set(P + "eyeLookDownR", 0.4f);  // eye direction: the game's
                pose.set("BodyCurve", 0.7f);         // not the face's
                const int before = pose.curves.count;
                const float tongue_weight = weight * tongue;
                std::vector<uint8_t> found;
                rewrite(pose.curves, baked, {values, strength, weight, tongue_weight}, found,
                        [&](uint64_t name) { return use_of(pose.curve_of(name), false); }, std::realloc);

                CHECK(plausible(pose.curves));
                CHECK(near(pose.get(P + "jawOpen"), 0.2f + (0.8f * strength - 0.2f) * weight));
                CHECK(near(pose.get(P + "eyeBlinkL"), 0.9f));
                CHECK(near(pose.get(P + "eyeBlinkR"), 0.6f * strength * weight));
                CHECK(pose.get(P + "eyeLookUpL") == 0.3f && pose.get(P + "eyeLookDownR") == 0.4f && pose.get("BodyCurve") == 0.7f);
                CHECK(near(pose.get(P + "mouthPressL"), 0.5f * (1 - weight)));
                CHECK(near(pose.get(P + "tongueOut"), 0.5f * (1 - tongue_weight)));
                // Curves of the line the game's pose left out are added, unless they would be next to nothing.
                CHECK(weight > 0 ? near(pose.get(P + "browDownL"), 0.5f * strength * weight) : pose.get(P + "browDownL") == -1);
                CHECK(weight > 0 ? near(pose.get(P + "mouthFunnelUL"), 0.4f * strength * weight) : pose.get(P + "mouthFunnelUL") == -1);
                CHECK(tongue_weight > 0 ? near(pose.get(P + "tongueUp"), 0.7f * strength * tongue_weight) : pose.get(P + "tongueUp") == -1);
                CHECK(pose.get(P + "noseWrinkleL") == -1);
                CHECK(pose.curves.count == before + (weight > 0 ? 2 : 0) + (tongue_weight > 0 ? 1 : 0));
                if (pose.curves.count > before) CHECK(!pose.curves.sorted);
            }

    // Many added curves: the pose's memory grows as often as it takes, and what was there stays.
    {
        Pose pose;
        BakedCurves baked;
        std::vector<float> line(100, 0.5f);
        for (int i = 0; i < 100; ++i) baked.add(P + "mouth" + std::to_string(i), pose.name(P + "mouth" + std::to_string(i)));
        pose.set("BodyCurve", 0.7f);
        std::vector<uint8_t> found;
        rewrite(pose.curves, baked, {line.data(), 1, 1, 1}, found, [](uint64_t) { return Use::Keep; }, std::realloc);
        CHECK(pose.curves.count == 101 && pose.curves.capacity >= 101 && plausible(pose.curves) && pose.get("BodyCurve") == 0.7f);
        for (int i = 0; i < 100; ++i) CHECK(pose.get(P + "mouth" + std::to_string(i)) == 0.5f);
        // No memory to be had: the pose stays as it is.
        Curves full = pose.curves;
        full.capacity = full.count;
        add(full, 1, 1.0f, [](void*, size_t) -> void* { return nullptr; });
        CHECK(full.count == 101 && full.elements == pose.curves.elements);
    }

    // Eye contact: the game's eye direction blends to the mod's; curves the pose lacks are added.
    for (float weight : {0.0f, 0.5f, 1.0f})
    {
        Pose pose;
        EyeNames names;
        for (int i = 0; i < 8; ++i) names[i] = pose.name("eye" + std::to_string(i));
        const EyeValues gaze = {0.6f, 0, 0, 0.2f, 0, 0.4f, 0, 0.0001f};
        pose.set("eye0", 0.1f);
        pose.set("eye1", 0.8f);
        pose.set(P + "jawOpen", 0.3f);
        rewrite_eyes(pose.curves, names, gaze, weight, std::realloc);
        CHECK(near(pose.get("eye0"), 0.1f + 0.5f * weight) && near(pose.get("eye1"), 0.8f * (1 - weight)) && pose.get(P + "jawOpen") == 0.3f);
        CHECK(weight > 0 ? near(pose.get("eye3"), 0.2f * weight) && near(pose.get("eye5"), 0.4f * weight) : pose.get("eye3") == -1);
        CHECK(pose.get("eye2") == -1 && pose.get("eye7") == -1 && pose.curves.count == (weight > 0 ? 5 : 3));
    }

    // Memory that cannot be a pose's curves.
    CurveElement one{};
    CHECK(plausible({nullptr, 0, 0, true}) && plausible({&one, 1, 1, true}));
    CHECK(!plausible({&one, -1, 1, true}) && !plausible({&one, 2, 1, true}) && !plausible({nullptr, 1, 1, true}) && !plausible({&one, 1, 5000, true}));
    return std::puts("ok"), 0;
}
