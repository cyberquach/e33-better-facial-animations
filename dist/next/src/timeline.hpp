// What one face shows over time, for the lines it is given. No engine code here; main.cpp puts the result on a face.
//
// A baked line is the speech followed by a short tail in which the mouth settles and the face comes to rest in the
// emotion of the line. A line is played to its end, its last frame is then held for the "linger" time, and after
// that the face goes back to the game's own. Nothing jumps on the way:
//   - a line on a face that shows the game's face blends in over BLEND_IN
//   - a line on a face that still shows the previous one crossfades from wherever that is, over CROSSFADE
//   - a line the player skips eases from wherever it is to its last frame over SKIP_EASE, and lingers from there
//   - after the linger, the game's face comes back over BLEND_OUT
//
// The tongue is a special case: not every line was baked with tongue motion, and a line without it leaves the
// tongue to the game while the rest of the face is the mod's. "tongue" below says how much of the tongue is the
// mod's; it follows the line that is on the face, and moves over CROSSFADE when the next line differs.
#pragma once

#include "pack.hpp"

namespace bfa
{
    // Seconds.
    constexpr float BLEND_IN = 0.1f, CROSSFADE = 0.1f, SKIP_EASE = 0.25f, BLEND_OUT = 1.0f;
    constexpr float SKIP_MARGIN = 0.1f; // a sound stopped this close to the end of the speech was not skipped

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
            ease(time, showing ? CROSSFADE : 0.0f);
            pack = from_pack;
            line = std::move(new_line);
            if (!showing) tongue = line->tongue;
            started = advanced = time;
            resting_from = time + line->seconds;
            skipped = false;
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
            return true;
        }

        // Moves values and weight to this time. False once the face is the game's own again.
        bool advance(double time, float linger)
        {
            if (!line) return false;
            const float step = float(time - advanced);
            advanced = time;

            // Where the line is: playing (speech, then tail), or at its last frame.
            if (skipped || time >= resting_from)
                target = rest;
            else
                pack->sample(*line, float(time - started), target.data());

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
            if (time < resting_from + linger)
                weight = std::min(1.0f, weight + step / BLEND_IN);
            else if ((weight -= step / BLEND_OUT) <= 0)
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
        bool skipped{};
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
