// Where someone in a conversation looks: at the one they are talking with, except for looks away that are placed
// like an actor's: into a pause between phrases (a glance that is back as the words resume, or a thought that is
// held into the next phrase), at the start of a line, and on a large change of emotion. The line's emotion sets how
// likely each is and where it goes.
//
// Ported from Better Facial Animations for Skyrim (include/a2f/animation/gaze_director.h and
// src/animation/gaze_director.cc), with its numbers as they are there. Left out: turning the head, looking at
// objects in the world, and finding a line's beats (done when the lines are baked; see pipeline/beats.py).
// No engine code here. Positions are Unreal's: centimetres, Z up, and facing +X the right is +Y.
#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <iterator>
#include <vector>

namespace bfa
{
    enum GazeMood
    {
        kGazeNeutral,
        kGazeAngry,
        kGazeHappy,
        kGazeSad, // sadness, grief, pain: also shame and embarrassment
        kGazeAfraid,
        kGazeSurprised,
        kGazeDisgusted,
        kNumGazeMoods
    };
    using GazeMoods = std::array<float, kNumGazeMoods>;

    enum GazeBeatKind : uint8_t
    {
        kGazeStart, // the line's first words
        kGazePause, // a silence between phrases
        kGazeTurn,  // a large change of emotion within a phrase
    };

    // A moment the gaze may shift at. Times are seconds into the line.
    struct GazeBeat
    {
        float time;      // a pause: where the silence begins
        GazeMoods moods; // of the words that follow
        GazeBeatKind kind = kGazeStart;
        float resume = 0;     // where the words begin again (otherwise: time)
        float phrase_end = 0; // where those words next stop
    };

    constexpr GazeMoods kGazeTargetOdds = {0.7f, 0.9f, 0.55f, 0.15f, 0.41f, 0.87f, 0.46f};
    // The away multiplier for a "holds your eye" setting of 0..2: 1 leaves the per-mood odds as they are, 2 never
    // looks away, 0 looks away twice as often.
    constexpr float GazeAwayFromHold(float hold)
    {
        return hold == hold ? (hold < 0 ? 2.f : hold > 2 ? 0.f : 2 - hold) : 1.f;
    }
    struct GazeSettings
    {
        // The chance, per mood, that a beat leaves the eyes on the target. A line's start looks away half as often
        // as a pause does.
        GazeMoods target_odds = kGazeTargetOdds;
        // Multiplies the chance of every look away, and the rate of idle glances; 0: the eyes never leave the target.
        float away = 1;
        // After the eyes come back to the target, they stay this long at least.
        float rest_seconds = 3;
        // A conversation opens on the target: no look away in its first seconds. It starts with the first Update
        // after construction or Reset.
        float settle_seconds = 3;
        // Typical seconds between idle glances past the target's head, outside the beats, at away 1; 0 none.
        float glance_seconds = 16;
    };

    // The looker's eyes and the target's, world positions; and the camera's, when it is known. Nobody looks into
    // the camera: looks away keep clear of its direction and go to the target's other side, and with the camera
    // beside the target's head the eyes rest a little to the head's other side.
    struct GazeView
    {
        float eye[3];
        float target[3];
        float camera[3] = {};
        bool camera_known = false;
    };

    // The line being spoken: any value that differs between lines, seconds into it, its length, and its beats (may
    // be null).
    struct GazeLine
    {
        uint64_t id;
        float time, duration;
        const std::vector<GazeBeat>* beats;
    };

    // Where the eyes are, in degrees from the direction of the target (right and down positive).
    struct GazeAim
    {
        float right = 0, down = 0;
        bool on_target = true;
        bool past_camera = false; // on the target, but moved to its side: the camera is right beside it
    };

    constexpr float kMaxGazeRight = 30, kMaxGazeDown = 24, kMaxGazeUp = 14;

    namespace gaze_detail
    {
        constexpr float kDegrees = 57.29578f;
        constexpr GazeMoods kNeutralMoods = {1, 0, 0, 0, 0, 0, 0};

        // Where a look away from the target goes, by mood: down, to the side, just past the target's head, past it
        // and lower, up. (Skyrim's sixth, "at any object", is left out; the others keep their shares.)
        enum Where { kDown, kSide, kPast, kLowPast, kUp, kNumWheres };
        constexpr float kWhere[kNumGazeMoods][kNumWheres] = {
                {0.10f, 0.15f, 0.30f, 0.15f, 0.10f}, // neutral
                {0.05f, 0.15f, 0.15f, 0.55f, 0.00f}, // angry: frustration
                {0.10f, 0.20f, 0.25f, 0.05f, 0.15f}, // happy
                {0.50f, 0.10f, 0.05f, 0.25f, 0.00f}, // sad
                {0.20f, 0.35f, 0.10f, 0.10f, 0.00f}, // afraid
                {0.05f, 0.20f, 0.30f, 0.05f, 0.15f}, // surprised
                {0.20f, 0.40f, 0.05f, 0.25f, 0.00f}, // disgusted
        };
        constexpr float kGlanceWhere[kNumWheres] = {0, 0, 0.8f, 0.2f, 0};
        // Those directions, in degrees: to either side, and down; and how far off a look in one rests, in distances
        // to the target.
        constexpr struct Zone
        {
            float side_lo, side_hi, down_lo, down_hi, depth;
        } kZones[kNumWheres] = {
                {4, 16, 16, kMaxGazeDown, 1.5f},  // down
                {16, kMaxGazeRight, -4, 8, 1.5f}, // side
                {5, 11, -4, 3, 2},                // past
                {4, 12, 6, 15, 2},                // past and lower
                {6, 18, -kMaxGazeUp, -8, 1.5f},   // up
        };
        // The chance, by mood, that a look away in a pause is a thought, held into the next phrase, and not a
        // glance that is back as the words resume.
        constexpr GazeMoods kThought = {0.5f, 0.25f, 0.4f, 0.75f, 0.25f, 0.3f, 0.5f};

        // Looks away keep this far, in degrees, from the direction of the camera; the eyes on the target, the second.
        constexpr float kCameraDegrees = 20, kCameraTargetDegrees = 8;
        constexpr int kCameraTries = 8;
        constexpr float kLineEndSeconds = 0.45f; // the gaze comes back to the listener
        constexpr float kMoodMemorySeconds = 2;  // after the line
        // A beat met this long after its moment gives its moods and no shift of gaze: a face may join a line late.
        constexpr float kBeatLateSeconds = 0.5f;

        inline float Smoothstep(float t)
        {
            t = std::clamp(t, 0.f, 1.f);
            return t * t * (3 - 2 * t);
        }

        // The looker's horizontal frame toward the target.
        struct Frame
        {
            bool ok = false;
            float forward[2], side[2]; // side: the looker's right
            float target_down, distance;
            // The camera's angles from the target's direction, when it is in front of the looker.
            bool camera = false;
            float camera_right = 0, camera_down = 0;
            bool NearCamera(float right, float down, float degrees) const
            {
                return camera && std::hypot(right - camera_right, down - camera_down) < degrees;
            }
        };

        inline bool Finite(const float* position)
        {
            return std::isfinite(position[0]) && std::isfinite(position[1]) && std::isfinite(position[2]);
        }

        // The position's angles from the target's direction, and its distance.
        inline float Angles(const Frame& frame, const float* eye, const float* position, float& right, float& down)
        {
            const float d[3] = {position[0] - eye[0], position[1] - eye[1], position[2] - eye[2]};
            const float forward = d[0] * frame.forward[0] + d[1] * frame.forward[1];
            const float side = d[0] * frame.side[0] + d[1] * frame.side[1];
            const float flat = std::hypot(forward, side);
            right = std::atan2(side, forward) * kDegrees;
            down = -std::atan2(d[2], flat) * kDegrees - frame.target_down;
            return std::hypot(flat, d[2]);
        }

        inline Frame FrameOf(const GazeView& view)
        {
            Frame frame;
            const float d[3] = {view.target[0] - view.eye[0], view.target[1] - view.eye[1], view.target[2] - view.eye[2]};
            const float flat = std::hypot(d[0], d[1]);
            if (!std::isfinite(flat) || !std::isfinite(d[2]) || flat < 1) return frame;
            frame.ok = true;
            frame.forward[0] = d[0] / flat;
            frame.forward[1] = d[1] / flat;
            // Unreal: facing +X, the right is +Y.
            frame.side[0] = -frame.forward[1];
            frame.side[1] = frame.forward[0];
            frame.target_down = -std::atan2(d[2], flat) * kDegrees;
            frame.distance = std::hypot(flat, d[2]);
            if (view.camera_known && Finite(view.camera))
            {
                const float distance = Angles(frame, view.eye, view.camera, frame.camera_right, frame.camera_down);
                frame.camera = distance >= 1 && std::abs(frame.camera_right) < 90;
            }
            return frame;
        }

        inline void PositionAt(const Frame& frame, const float* eye, float right, float down, float distance, float* position)
        {
            const float yaw = right / kDegrees;
            const float pitch = (frame.target_down + down) / kDegrees;
            const float flat = std::cos(pitch) * distance;
            for (int axis = 0; axis < 2; ++axis)
                position[axis] = eye[axis] + flat * (frame.forward[axis] * std::cos(yaw) + frame.side[axis] * std::sin(yaw));
            position[2] = eye[2] - std::sin(pitch) * distance;
        }
    }

    // The world position an aim rests on, at the target's distance. False when the view is unusable (the two are
    // at the same place, or a position is not a number).
    inline bool GazePosition(const GazeView& view, const GazeAim& aim, float* position)
    {
        const gaze_detail::Frame frame = gaze_detail::FrameOf(view);
        if (!frame.ok || !gaze_detail::Finite(view.eye)) return false;
        gaze_detail::PositionAt(frame, view.eye, aim.right, aim.down, frame.distance, position);
        return true;
    }

    class GazeDirector
    {
      public:
        explicit GazeDirector(uint32_t seed = 0x9E3779B9u) { Seed(seed); }
        void Seed(uint32_t seed) { random_ = seed ? seed : 1; }
        // Back to looking at the target with no line.
        void Reset()
        {
            const uint32_t random = random_;
            *this = GazeDirector(random);
        }

        // now: any monotonic clock, in seconds. line: null between lines.
        GazeAim Update(double now, const GazeLine* line, const GazeView& view, const GazeSettings& settings)
        {
            using namespace gaze_detail;
            const Frame frame = FrameOf(view);
            if (!frame.ok || !Finite(view.eye) || !std::isfinite(now))
            {
                Reset();
                return {};
            }
            if (!started_)
            {
                started_ = true;
                conversation_at_ = now;
                LookAtTarget(now, settings);
            }
            const GazeBeat* beat = nullptr;
            if (line)
            {
                if (line->id != line_ || line->time < line_time_ - 0.5f)
                {
                    line_ = line->id;
                    next_beat_ = 0;
                    line_ending_ = false;
                }
                line_time_ = line->time;
                spoke_at_ = now;
                if (line->beats)
                {
                    for (; next_beat_ < line->beats->size() && (*line->beats)[next_beat_].time <= line->time; ++next_beat_)
                        beat = &(*line->beats)[next_beat_];
                    if (beat && line->time - beat->time > kBeatLateSeconds)
                    {
                        moods_ = beat->moods;
                        beat = nullptr;
                    }
                }
            }
            else
            {
                line_ = 0;
                if (now - spoke_at_ > kMoodMemorySeconds) moods_ = kNeutralMoods;
            }
            if (beat) moods_ = beat->moods;
            const float odds = TargetOdds(settings);
            auto positive = [](float seconds) { return std::isfinite(seconds) ? std::max(seconds, 0.f) : 0.f; };
            if (beat && beat->kind == kGazeStart)
            {
                // Some lines open in thought and come to the listener within the first phrase; the rest open on
                // the listener.
                if (!on_target_) LookAtTarget(now, settings);
                if (Leaves(now, 0.5f * (1 - odds), settings))
                    LookAway(now, std::clamp(Uniform(0.25f, 0.5f) * positive(beat->phrase_end - beat->time), 0.6f, 3.f), false, view, settings);
            }
            else if (beat && beat->kind == kGazePause)
            {
                // The pause is where the eyes leave: for the silence alone, or in thought, coming back part of the
                // way through the words that follow. A look that is already away is left to finish.
                if (Leaves(now, 1 - odds, settings))
                {
                    float thought = 0;
                    for (int mood = 0; mood < kNumGazeMoods; ++mood) thought += moods_[mood] * kThought[mood];
                    const float silence = positive(beat->resume - line->time);
                    if (Uniform() < thought)
                        LookAway(now, std::clamp(silence + Uniform(0.35f, 0.65f) * positive(beat->phrase_end - beat->resume), 0.8f, 5.f),
                                 false, view, settings);
                    else
                        LookAway(now, std::clamp(silence + Uniform(0.05f, 0.25f), 0.6f, 1.5f), false, view, settings);
                }
            }
            else if (beat)
            {
                // A turn of emotion pulls the eyes to the listener, or briefly off them.
                if (Leaves(now, 1 - odds, settings))
                    LookAway(now, Uniform(0.6f, 1.2f), false, view, settings);
                else if (!on_target_ && Uniform() < odds)
                    LookAtTarget(now, settings);
            }
            else if (line && !line_ending_ && line->duration - line->time < kLineEndSeconds)
            {
                // A speaker's gaze returns to the listener as the turn ends.
                line_ending_ = true;
                if (!on_target_ && Uniform() < 0.5f + 0.5f * odds) LookAtTarget(now, settings);
            }
            else if (now >= until_)
            {
                if (!on_target_)
                    LookAtTarget(now, settings);
                else if (!(settings.glance_seconds > 0 && settings.away > 0))
                    until_ = now + 1;
                else if (now - returned_at_ < settings.rest_seconds)
                    until_ = returned_at_ + settings.rest_seconds;
                else if (now - conversation_at_ < settings.settle_seconds)
                    until_ = conversation_at_ + settings.settle_seconds;
                else
                    LookAway(now, Uniform(0.5f, 1.2f), true, view, settings);
            }
            float want[2] = {0, 0}; // on the target
            bool past_camera = false;
            if (!on_target_)
            {
                Angles(frame, view.eye, away_, want[0], want[1]);
                // The camera has cut to where the eyes were resting; or the two have moved and the eyes no longer
                // reach it.
                if (frame.NearCamera(want[0], want[1], kCameraDegrees) || std::abs(want[0]) > 1.5f * kMaxGazeRight ||
                    want[1] > 1.5f * kMaxGazeDown || want[1] < -1.5f * kMaxGazeUp)
                    LookAtTarget(now, settings);
            }
            if (!on_target_)
            {
                want[0] = std::clamp(want[0], -kMaxGazeRight, kMaxGazeRight);
                want[1] = std::clamp(want[1], -kMaxGazeUp, kMaxGazeDown);
            }
            else
            {
                want[0] = want[1] = 0;
                past_camera = frame.NearCamera(0, 0, kCameraTargetDegrees);
                // With the camera beside the target's head, the eyes rest on the head's other side: an eyeline past
                // the lens, not into it.
                if (past_camera)
                {
                    float away[2] = {-frame.camera_right, -frame.camera_down};
                    const float apart = std::hypot(away[0], away[1]);
                    if (apart < 0.5f)
                    {
                        away[0] = 0;
                        away[1] = 1; // the camera is where the head is: below it
                    }
                    else
                    {
                        away[0] /= apart;
                        away[1] /= apart;
                    }
                    want[0] = away[0] * (kCameraTargetDegrees - apart);
                    want[1] = away[1] * (kCameraTargetDegrees - apart);
                }
            }
            // A saccade: quick, and longer the further the eyes travel.
            if (shift_seconds_ < 0) shift_seconds_ = 0.03f + 0.0022f * std::hypot(want[0] - from_[0], want[1] - from_[1]);
            const float moved = Smoothstep(static_cast<float>(now - shift_at_) / shift_seconds_);
            for (int axis = 0; axis < 2; ++axis) last_[axis] = from_[axis] + (want[axis] - from_[axis]) * moved;
            GazeAim aim;
            aim.right = last_[0];
            aim.down = last_[1];
            aim.on_target = on_target_;
            aim.past_camera = past_camera;
            return aim;
        }

      private:
        float Uniform(float lo = 0, float hi = 1)
        {
            random_ ^= random_ << 13;
            random_ ^= random_ >> 17;
            random_ ^= random_ << 5;
            return lo + (hi - lo) * ((random_ >> 8) * (1.f / 16777216.f));
        }

        float TargetOdds(const GazeSettings& settings) const
        {
            float odds = 0;
            for (int mood = 0; mood < kNumGazeMoods; ++mood)
            {
                const float chance = settings.target_odds[mood];
                odds += moods_[mood] * (std::isfinite(chance) ? std::clamp(chance, 0.f, 1.f) : 1.f);
            }
            return odds;
        }

        void Shift(double now)
        {
            from_[0] = last_[0];
            from_[1] = last_[1];
            shift_at_ = now;
            shift_seconds_ = -1; // set from the size of the movement
        }

        // Whether a look away may start now, and by chance does.
        bool Leaves(double now, float chance, const GazeSettings& settings)
        {
            const float away = std::isfinite(settings.away) ? settings.away : 1;
            const float roll = Uniform(); // drawn either way: one per beat
            return on_target_ && now - returned_at_ >= settings.rest_seconds && now - conversation_at_ >= settings.settle_seconds &&
                   roll < chance * away;
        }

        void LookAtTarget(double now, const GazeSettings& settings)
        {
            if (!on_target_)
            {
                Shift(now);
                returned_at_ = now;
            }
            on_target_ = true;
            // Those who look at the target less also glance away sooner.
            until_ = settings.glance_seconds > 0 && settings.away > 0
                             ? now + settings.glance_seconds / settings.away * Uniform(0.5f, 1.5f) * (0.4f + 1.2f * TargetOdds(settings))
                             : now + 1;
        }

        // seconds: how long before the eyes come back. idle: outside the beats, just past the target whatever the
        // mood.
        void LookAway(double now, float seconds, bool idle, const GazeView& view, const GazeSettings& settings)
        {
            using namespace gaze_detail;
            const Frame frame = FrameOf(view);
            float weights[kNumWheres] = {};
            for (int where = 0; where < kNumWheres; ++where)
            {
                if (idle)
                {
                    weights[where] = kGlanceWhere[where];
                    continue;
                }
                for (int mood = 0; mood < kNumGazeMoods; ++mood) weights[where] += moods_[mood] * kWhere[mood][where];
            }
            float sum = 0;
            for (float weight : weights) sum += weight;
            float pick = Uniform(0, sum);
            int where = kPast;
            for (int i = 0; i < kNumWheres; ++i)
            {
                if (pick < weights[i])
                {
                    where = i;
                    break;
                }
                pick -= weights[i];
            }
            const Zone* zone = &kZones[where];
            float sign = Uniform() < 0.5f ? -1.f : 1.f;
            // Never toward the camera's side of the target.
            const bool sided = frame.camera && std::abs(frame.camera_right) >= 0.5f;
            if (sided) sign = frame.camera_right > 0 ? -1.f : 1.f;
            float right = 0, down = 0;
            bool clear = false;
            // A zone that is all too near the camera: further aside instead.
            for (int pass = 0; pass < 2 && !clear; ++pass)
            {
                if (pass) zone = &kZones[kSide];
                for (int attempt = 0; attempt < kCameraTries && !clear; ++attempt)
                {
                    right = sign * Uniform(zone->side_lo, zone->side_hi);
                    down = Uniform(zone->down_lo, zone->down_hi);
                    clear = !frame.NearCamera(right, down, kCameraDegrees);
                    if (!sided) sign = -sign;
                }
            }
            if (!clear) return LookAtTarget(now, settings); // nowhere there that is not the camera: no look away
            Shift(now);
            on_target_ = false;
            PositionAt(frame, view.eye, right, down, frame.distance * zone->depth, away_);
            until_ = now + seconds;
        }

        uint32_t random_ = 1;
        GazeMoods moods_ = {1, 0, 0, 0, 0, 0, 0};
        uint64_t line_ = 0;
        float line_time_ = 0;
        size_t next_beat_ = 0;
        bool line_ending_ = false;
        double spoke_at_ = -1e9;
        // The fixation: the target, or a world position away from it.
        bool on_target_ = true, started_ = false;
        float away_[3] = {};
        double until_ = 0;
        double returned_at_ = -1e9; // from the last look away
        double conversation_at_ = 0;
        // The saccade to it: from these angles, over this long.
        float from_[2] = {}, last_[2] = {};
        double shift_at_ = -1e9;
        float shift_seconds_ = 0;
    };
}
