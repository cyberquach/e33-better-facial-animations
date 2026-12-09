// Checks the player's line timeline (player/src/timeline.hpp) on two lines of a pack, at 60 steps a second.
//   timeline_test <pack file> <key of a line> <key of another line>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <string>

#include "timeline.hpp"

#define CHECK(what) \
    if (!(what)) return std::printf("line %d: failed: %s\n", __LINE__, #what), 1

using Values = std::vector<float>;
const float LINGER = 2.0f, STEP = 1 / 60.0f;

float apart(const Values& a, const Values& b)
{
    float most = 0;
    for (size_t i = 0; i < a.size(); ++i) most = std::max(most, std::abs(a[i] - b[i]));
    return most;
}

Values sampled(const bfa::Pack& pack, const bfa::Line& line, float seconds)
{
    Values values(pack.curves.size());
    pack.sample(line, seconds, values.data());
    return values;
}

// What the face shows `at` seconds into the line, `since` seconds after its speech ended (or was skipped): the
// line's sample (its last frame past its end), the upper lip's lift capped, with the curves that open the mouth on
// their way to 0.
Values capped(const bfa::Pack& pack, Values values, float most = bfa::UPPER_LIP_MAX)
{
    for (size_t i = 0; i < values.size(); ++i)
        if (bfa::is_upper_lip_raise(pack.curves[i])) values[i] = bfa::lip_capped(values[i], most);
    return values;
}

Values shown(const bfa::Pack& pack, const bfa::Line& line, float at, float since, float mouth_rest = bfa::MOUTH_REST)
{
    Values values = capped(pack, sampled(pack, line, std::min(at, line.seconds)));
    if (since <= 0) return values;
    float left = mouth_rest > 0 ? std::clamp(1 - since / mouth_rest, 0.0f, 1.0f) : 0.0f;
    left = left * left * (3 - 2 * left);
    for (size_t i = 0; i < values.size(); ++i)
        if (bfa::opens_mouth(pack.curves[i])) values[i] *= left;
    return values;
}

int main(int, char** argv)
{
    auto pack = bfa::Pack::open(argv[1]);
    CHECK(pack);
    auto first = pack->line(argv[2]), second = pack->line(argv[3]);
    CHECK(first && second && first->seconds > 1 && second->seconds > 1 && first->speech_seconds > 0.4);
    CHECK(first->speech_seconds > 0 && first->speech_seconds <= first->seconds);
    const Values rest = shown(*pack, *first, first->seconds, 1e6f); // the last frame, mouth shut
    const float speech = first->speech_seconds;
    bfa::Timeline face;
    double time = 100;

    // A line from the game's face: blends in, follows the line, holds its last frame, blends out.
    face.start(pack.get(), pack->line(argv[2]), time);
    CHECK(face.weight == 0);
    for (; time < 100 + first->seconds - STEP; time += STEP)
    {
        CHECK(face.advance(time, LINGER));
        CHECK(apart(face.values, shown(*pack, *first, float(time - 100), float(time - 100) - speech)) < 1e-4f);
        CHECK(face.weight == 1 || time < 100 + bfa::BLEND_IN + STEP);
    }
    CHECK(time > 100 + bfa::BLEND_IN + STEP);
    for (time += 2 * STEP; time < 100 + first->seconds + LINGER - STEP; time += STEP)
    {
        CHECK(face.advance(time, LINGER));
        CHECK(face.weight == 1 && apart(face.values, rest) == 0);
    }
    float before = 1;
    for (time += 2 * STEP; face.advance(time, LINGER); time += STEP)
    {
        CHECK(face.weight < before && before - face.weight < 4 * STEP / bfa::BLEND_OUT && apart(face.values, rest) == 0);
        before = face.weight;
    }
    CHECK(std::abs(time - (100 + first->seconds + LINGER + bfa::BLEND_OUT)) < 4 * STEP);
    CHECK(!face.playing() && !face.advance(time + 1, LINGER) && !face.skip(time));

    // A line skipped during the speech: eases from where it is to the last frame, then lingers and blends out.
    time = 200;
    face.start(pack.get(), pack->line(argv[2]), time);
    for (; time < 200 + 0.4 * first->speech_seconds; time += STEP) face.advance(time, LINGER);
    Values at_skip = face.values;
    CHECK(face.skip(time) && !face.skip(time));
    const double skipped = time;
    face.advance(time, LINGER);
    CHECK(apart(face.values, at_skip) < 1e-4f); // no jump
    for (time += STEP; time < skipped + bfa::SKIP_EASE; time += STEP)
    {
        Values was = face.values;
        face.advance(time, LINGER);
        const float span = apart(at_skip, rest) + apart(sampled(*pack, *first, first->seconds), rest);
        CHECK(apart(face.values, was) <= span * 1.5f * STEP / std::min(bfa::SKIP_EASE, bfa::MOUTH_REST) + 1e-4f); // smooth
    }
    for (; time < skipped + bfa::SKIP_EASE + LINGER - STEP; time += STEP)
    {
        CHECK(face.advance(time, LINGER));
        CHECK(face.weight == 1 && apart(face.values, shown(*pack, *first, first->seconds, float(time - skipped))) < 1e-4f);
    }
    for (; face.advance(time, LINGER); time += STEP) {}
    CHECK(std::abs(time - (skipped + bfa::SKIP_EASE + LINGER + bfa::BLEND_OUT)) < 4 * STEP);

    // A sound stopped after the speech is not a skip: the tail still plays.
    time = 300;
    face.start(pack.get(), pack->line(argv[2]), time);
    for (; time < 300 + first->speech_seconds; time += STEP) face.advance(time, LINGER);
    CHECK(!face.skip(time));
    for (; time < 300 + first->seconds - STEP; time += STEP)
    {
        face.advance(time, LINGER);
        CHECK(apart(face.values, shown(*pack, *first, float(time - 300), float(time - 300) - speech)) < 1e-4f);
    }

    // A new line while the last one lingers, and one while it blends out: crossfades from where the face is.
    for (double wait : {first->seconds + 1.0, first->seconds + LINGER + 0.5 * bfa::BLEND_OUT})
    {
        time = 400;
        face = {};
        face.start(pack.get(), pack->line(argv[2]), time);
        for (; time < 400 + wait; time += STEP) CHECK(face.advance(time, LINGER));
        const float weight = face.weight;
        CHECK(apart(face.values, rest) == 0 && (weight == 1) == (wait < first->seconds + LINGER));
        const double changed = time;
        face.start(pack.get(), pack->line(argv[3]), time);
        face.advance(time, LINGER);
        CHECK(apart(face.values, rest) < 1e-4f && face.weight == weight); // no jump
        for (time += STEP; time < changed + bfa::CROSSFADE; time += STEP)
        {
            float was = face.weight;
            face.advance(time, LINGER);
            CHECK(face.weight >= was);
        }
        face.advance(time + STEP, LINGER);
        const float into = float(time + STEP - changed);
        CHECK(apart(face.values, shown(*pack, *second, into, into - second->speech_seconds)) < 1e-4f);
        CHECK(face.weight == 1 || weight < 0.3f);
    }

    // The tongue: the mod's on a line that has one, the game's on a line that has none; it changes hands only
    // when the line changes, over the crossfade, and stays put through tail, linger and blend-out.
    for (bool has : {true, false})
    {
        auto with = pack->line(argv[2]), without = pack->line(argv[3]);
        with->tongue = true;
        without->tongue = false;
        time = 600;
        face = {};
        const float seconds = (has ? with : without)->seconds;
        face.start(pack.get(), std::move(has ? with : without), time);
        CHECK(face.tongue == (has ? 1 : 0)); // from the game's face: no fade of its own
        for (; time < 600 + seconds + LINGER + 0.5 * bfa::BLEND_OUT; time += STEP)
        {
            CHECK(face.advance(time, LINGER));
            CHECK(face.tongue == (has ? 1 : 0));
        }
        const double changed = time;
        face.start(pack.get(), std::move(has ? without : with), time);
        float before_change = face.tongue;
        for (; time < changed + bfa::CROSSFADE + 2 * STEP; time += STEP)
        {
            face.advance(time, LINGER);
            CHECK(std::abs(face.tongue - before_change) <= STEP / bfa::CROSSFADE + 1e-4f); // no jump
            before_change = face.tongue;
        }
        CHECK(face.tongue == (has ? 0 : 1));
        for (; face.advance(time, LINGER); time += STEP) CHECK(face.tongue == (has ? 0 : 1));
    }

    // The mouth shuts after the speech; the rest of the face, and what shapes a shut mouth, plays the tail and lingers.
    for (float mouth_rest : {bfa::MOUTH_REST, 0.0f, 1.0f})
    {
        time = 700;
        face = {};
        face.start(pack.get(), pack->line(argv[2]), time);
        float most_kept = 0;
        for (; time < 700 + first->seconds + LINGER - STEP; time += STEP)
        {
            CHECK(face.advance(time, LINGER, mouth_rest));
            const float at = float(time - 700);
            const Values line = capped(*pack, sampled(*pack, *first, std::min(at, first->seconds)));
            for (size_t i = 0; i < line.size(); ++i)
            {
                const bool mouth = bfa::opens_mouth(pack->curves[i]);
                // (half a step short of the speech's end: at the very step it ends, rounding decides which side it is)
                if (!mouth || at <= speech - STEP / 2) CHECK(std::abs(face.values[i] - line[i]) < 1e-4f); // as baked
                if (mouth && at >= speech + mouth_rest + STEP) CHECK(face.values[i] == 0);    // shut
                if (!mouth && at > speech) most_kept = std::max(most_kept, std::abs(line[i]));
            }
        }
        CHECK(most_kept > 0.05f); // the tail and linger do carry an expression outside the mouth
    }

    // The upper lip's lift: as baked below the knee, never above the cap, and no lower for a higher baked value.
    for (float most : {bfa::UPPER_LIP_MAX, 0.3f, 1.0f})
    {
        float before = 0;
        for (float value = 0; value <= 1.5f; value += 0.001f)
        {
            const float got = bfa::lip_capped(value, most);
            if (value <= most * bfa::UPPER_LIP_KNEE) CHECK(got == value);
            CHECK(got <= most && got >= before);
            CHECK(got - before <= 0.001f + 1e-6f); // no jump at the knee
            before = got;
        }
        CHECK(bfa::lip_capped(10, most) > most * 0.99f); // the cap is reached in the limit
    }
    CHECK(bfa::lip_capped(0.5f, 0) == 0);
    {
        int lips = 0;
        for (auto& curve : pack->curves) lips += bfa::is_upper_lip_raise(curve);
        CHECK(lips == 2);
        time = 800;
        face = {};
        face.start(pack.get(), pack->line(argv[2]), time);
        float highest = 0;
        for (; face.advance(time, 0, bfa::MOUTH_REST, 0.1f); time += STEP)
            for (size_t i = 0; i < face.values.size(); ++i)
                if (bfa::is_upper_lip_raise(pack->curves[i])) highest = std::max(highest, face.values[i]);
        CHECK(highest > 0.05f && highest <= 0.1f); // the line lifts the lip, and the player holds it under the cap
    }

    // No linger: the game's face starts coming back as soon as the line is over.
    time = 500;
    face = {};
    face.start(pack.get(), pack->line(argv[2]), time);
    for (; face.advance(time, 0); time += STEP) {}
    CHECK(std::abs(time - (500 + first->seconds + bfa::BLEND_OUT)) < 4 * STEP);

    // The game gives the face an expression of its own. During the speech nothing changes (it is the line's own);
    // after it, the face stops lingering and is the game's again within GIVE_WAY, without a jump in what it shows.
    time = 900;
    face = {};
    face.start(pack.get(), pack->line(argv[2]), time);
    for (; time < 900 + 0.5 * first->speech_seconds; time += STEP) face.advance(time, LINGER);
    CHECK(!face.give_way(time));
    for (; time < 900 + first->seconds + 0.25 * LINGER; time += STEP) CHECK(face.advance(time, LINGER) && (face.weight == 1 || time < 901));
    CHECK(face.give_way(time) && !face.give_way(time));
    const double gave_way = time;
    for (float before = face.weight; face.advance(time, LINGER); time += STEP)
    {
        CHECK(face.weight <= before && before - face.weight < 4 * STEP / bfa::GIVE_WAY && apart(face.values, rest) == 0);
        before = face.weight;
    }
    CHECK(std::abs(time - (gave_way + bfa::GIVE_WAY)) < 4 * STEP);
    CHECK(time < 900 + first->seconds + LINGER); // sooner than the linger would have let go
    face.start(pack.get(), pack->line(argv[2]), time); // the next line lingers as usual
    for (; face.advance(time, LINGER); time += STEP) {}
    CHECK(std::abs(time - (gave_way + bfa::GIVE_WAY + first->seconds + LINGER + bfa::BLEND_OUT)) < 6 * STEP);

    // Which mouth curves go to 0 after the speech: the ones that open it. A smile or a frown with the lips shut stays.
    for (auto opening : {"jawOpen", "jawLeft", "mouthUpperLipRaiseL", "mouthLowerLipDepressR", "mouthFunnelDL", "mouthLipsPurseUR",
                         "mouthLipsTowardsUL", "mouthLeft", "tongueOut", "tongueTipUp"})
        CHECK(bfa::opens_mouth(std::string("CTRL_expressions_") + opening));
    for (auto staying : {"mouthCornerPullL", "mouthCornerDepressR", "mouthDimpleL", "mouthStretchR", "mouthPressUL", "mouthLipsTogetherDR",
                         "mouthUpperLipRollInL", "mouthLowerLipRollInR", "jawChinRaiseDL", "browDownL", "eyeBlinkL"})
        CHECK(!bfa::opens_mouth(std::string("CTRL_expressions_") + staying));
    CHECK(!bfa::opens_mouth("jawOpen"));
    return std::puts("ok"), 0;
}
