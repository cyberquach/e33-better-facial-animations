// What one face shows over time, for the lines it is given. No engine code here; main.cpp puts the result on a face.
//
// A baked line is the speech followed by a short tail in which the mouth settles and the face comes to rest in the
// emotion of the line. A line is played to its end, its last frame is then held for the "linger" time, and after
// that the face goes back to the game's own. Nothing jumps on the way:
//   - a line on a face that shows the game's face blends in over BLEND_IN
//   - a line on a face that still shows the previous one crossfades from wherever that is, over CROSSFADE
//   - a line the player skips eases from wherever it is to its last frame over SKIP_EASE, and lingers from there
//   - after the linger, the game's face comes back over BLEND_OUT
//   - a face the game itself gives an expression once the speech is over (its animators' pose for a line with no
//     voice, "…") gives way at once, over GIVE_WAY: that pose is theirs to show, and the linger would cover it
//
// The mouth shuts when the speech is over, and keeps the line's emotion: from the end of the speech (or a skip) the
// curves that open it or shape a sound (opens_mouth: the jaw's drop and slide, the lips' lift, drop, funnel and
// purse, the tongue) go to 0 over "mouth_rest" seconds. The ones that shape a shut mouth (its corners pulled or
// turned down, dimples, pressed or rolled lips, the chin) play the tail and linger with the eyes, brows and cheeks:
// a smile stays a smile, with the lips together. A mouth held open after its last word looks wrong, and so does
// one that drops its expression (as all of it did up to 4.1) while the rest of the face keeps it.
//
// The upper lip's lift (mouthUpperLipRaiseL/R) is soft-capped at "upper_lip_max": a few lines, in some mixes of
// emotion and speech, raise it far enough to bare the teeth. Lift up to UPPER_LIP_KNEE of the cap plays as baked;
// above that it bends smoothly (same slope at the knee) towards the cap, which it never passes.
//
// The tongue is a special case: not every line was baked with tongue motion, and a line without it leaves the
// tongue to the game while the rest of the face is the mod's. "tongue" below says how much of the tongue is the
// mod's; it follows the line that is on the face, and moves over CROSSFADE when the next line differs.
#pragma once

#include <cmath>

#include "pack.hpp"

namespace bfa
{
    // Seconds.
    constexpr float BLEND_IN = 0.1f, CROSSFADE = 0.1f, SKIP_EASE = 0.25f, BLEND_OUT = 1.0f, GIVE_WAY = 0.4f;
    constexpr float SKIP_MARGIN = 0.1f; // a sound stopped this close to the end of the speech was not skipped
    constexpr float MOUTH_REST = 0.3f;  // seconds the mouth takes to shut after the speech (config: mouth_rest)
    // Highest lift of the upper lip (config: upper_lip_max). The packs already stop at 0.67; this is a third less,
    // because at 0.67 some lines still bare the teeth.
    constexpr float UPPER_LIP_MAX = 0.45f;
    constexpr float UPPER_LIP_KNEE = 0.65f; // fraction of the cap below which the lift is left as baked

    inline bool is_upper_lip_raise(std::string_view curve) { return curve.starts_with("CTRL_expressions_mouthUpperLipRaise"); }

    // A lift value with the soft cap applied: unchanged up to the knee, then towards `most` without reaching it.
    inline float lip_capped(float value, float most)
    {
        const float knee = most * UPPER_LIP_KNEE, room = most - knee;
        if (value <= knee) return value;
        return room > 0 ? knee + room * std::tanh((value - knee) / room) : knee;
    }

    // The curves that open the mouth or shape a sound: they go to 0 when the speech ends. The other mouth curves
    // (CornerPull, CornerDepress, Dimple, Stretch, Press, LipsTogether, the lips' RollIn, jawChinRaise) shape a
    // mouth that is shut, and stay.
    inline bool opens_mouth(std::string_view curve)
    {
        constexpr std::string_view prefix = "CTRL_expressions_";
        if (!curve.starts_with(prefix)) return false;
        curve.remove_prefix(prefix.size());
        for (std::string_view opening : {"jawOpen", "jawFwd", "jawLeft", "jawRight", "mouthUpperLipRaise", "mouthLowerLipDepress",
                                         "mouthFunnel", "mouthLipsPurse", "mouthLipsTowards", "mouthLipsBlow", "mouthCheekBlow",
                                         "mouthLeft", "mouthRight", "tongue"})
            if (curve.starts_with(opening)) return true;
        return false;
    }

    class Timeline
    {
      public:
        std::vector<float> values; // the pack's curves on the face now
        float weight{};            // how much of them shows: 0 = the game's face, 1 = the baked face
        float tongue{};            // how much of that goes for the tongue curves too: 0 = the game's tongue

        bool playing() const { return line != nullptr; }

        // Gives the face a line, at this time (seconds on any steady clock).
        void start(const Pack* from_pack, std::unique_ptr<Line> new_line, double time)
        {
            // A line from another pack has other curves: no crossfade. That does not happen within a conversation.
            bool showing = line && weight > 0 && pack == from_pack;
            if (!showing)
            {
                weight = 0;
                values.assign(from_pack->curves.size(), 0.0f);
            }
            if (from_pack != pack || mouth.size() != from_pack->curves.size())
            {
                mouth.clear();
                lip.clear();
                for (auto& curve : from_pack->curves)
                {
                    mouth.push_back(opens_mouth(curve));
                    lip.push_back(is_upper_lip_raise(curve));
                }
            }
            ease(time, showing ? CROSSFADE : 0.0f);
            pack = from_pack;
            line = std::move(new_line);
            if (!showing) tongue = line->tongue;
            started = advanced = time;
            resting_from = time + line->seconds;
            mouth_from = time + line->speech_seconds;
            skipped = gave_way = false;
            target.resize(values.size());
            rest.resize(values.size());
            pack->sample(*line, line->seconds, rest.data());
        }

        // The line's sound was stopped. During the speech that is the player skipping the line (true); after it,
        // it is the game tidying up, and changes nothing.
        bool skip(double time)
        {
            if (!line || skipped || time - started >= line->speech_seconds - SKIP_MARGIN) return false;
            skipped = true;
            ease(time, SKIP_EASE);
            resting_from = time + SKIP_EASE;
            mouth_from = std::min(mouth_from, time);
            return true;
        }

        // The game has given this face an expression of its own. Once the speech is over the face goes back to the
        // game's from here (true); during the speech the line stays, since that expression is the line's own.
        bool give_way(double time)
        {
            if (!line || gave_way || time < mouth_from) return false;
            return gave_way = true;
        }

        // Moves values and weight to this time. False once the face is the game's own again.
        bool advance(double time, float linger, float mouth_rest = MOUTH_REST, float upper_lip_max = UPPER_LIP_MAX)
        {
            if (!line) return false;
            const float step = float(time - advanced);
            advanced = time;

            // Where the line is: playing (speech, then tail), or at its last frame.
            if (skipped || time >= resting_from)
                target = rest;
            else
                pack->sample(*line, float(time - started), target.data());
            for (size_t i = 0; i < target.size(); ++i)
                if (lip[i]) target[i] = lip_capped(target[i], upper_lip_max);
            if (time > mouth_from) // the speech is over: the mouth on its way shut, or there
            {
                float left = mouth_rest > 0 ? std::clamp(1 - float(time - mouth_from) / mouth_rest, 0.0f, 1.0f) : 0.0f;
                left = left * left * (3 - 2 * left);
                for (size_t i = 0; i < target.size(); ++i)
                    if (mouth[i]) target[i] *= left;
            }

            // Where the face is: on the line, or on its way there from where it was.
            float eased = ease_seconds > 0 ? float(time - ease_started) / ease_seconds : 1.0f;
            if (eased >= 1)
                values = target;
            else
                for (size_t i = 0; i < values.size(); ++i)
                    values[i] = ease_from[i] + (target[i] - ease_from[i]) * eased * eased * (3 - 2 * eased);

            // Whose tongue it is: the line's if it has one. Only a change of line changes that.
            const float tongue_step = step / CROSSFADE;
            tongue = line->tongue ? std::min(1.0f, tongue + tongue_step) : std::max(0.0f, tongue - tongue_step);

            // How much of it shows: all of it until the linger is over, then less and less.
            if (!gave_way && time < resting_from + linger)
                weight = std::min(1.0f, weight + step / BLEND_IN);
            else if ((weight -= step / (gave_way ? GIVE_WAY : BLEND_OUT)) <= 0)
            {
                weight = 0;
                line.reset();
            }
            return line != nullptr;
        }

      private:
        const Pack* pack{};
        std::unique_ptr<Line> line; // null between lines
        double started{}, advanced{};
        double resting_from{};      // when the line's last frame is reached and the linger begins
        double mouth_from{};        // when the speech ended (or was skipped): the mouth shuts from there
        std::vector<bool> mouth;    // per curve of the pack: opens the mouth
        std::vector<bool> lip;      // per curve of the pack: lifts the upper lip
        bool skipped{};
        bool gave_way{};            // the game put an expression of its own on the face after the speech
        std::vector<float> rest;    // the line's last frame
        std::vector<float> target;  // where the line itself is now
        std::vector<float> ease_from; // an ease in progress: the values when it began, ...
        double ease_started{};        // ... when that was, ...
        float ease_seconds{};         // ... and how long it takes (0 = none)

        void ease(double time, float seconds)
        {
            ease_from = values;
            ease_started = time;
            ease_seconds = seconds;
        }
    };
}
