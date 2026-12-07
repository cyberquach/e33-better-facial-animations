// Turns "look at this point" into the eye curves of a MetaHuman face. No engine code here.
//
// The head's directions are taken from what can be measured on any face: the line through the two eyes is its
// left-right, the axis of the head bone that points up is its up, and forward is square to both. The eyes then
// turn, each from its own position, by so many degrees to the side and up, and those angles become the four
// CTRL_expressions_eyeLook* curves of that eye.
//
// Positions and rotations are Unreal's: centimetres, Z up, and facing +X the right is +Y.
#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <iterator>

namespace bfa
{
    struct Vec
    {
        float x{}, y{}, z{};

        Vec operator+(Vec o) const { return {x + o.x, y + o.y, z + o.z}; }
        Vec operator-(Vec o) const { return {x - o.x, y - o.y, z - o.z}; }
        Vec operator*(float s) const { return {x * s, y * s, z * s}; }
        float dot(Vec o) const { return x * o.x + y * o.y + z * o.z; }
        Vec cross(Vec o) const { return {y * o.z - z * o.y, z * o.x - x * o.z, x * o.y - y * o.x}; }
        float length() const { return std::sqrt(dot(*this)); }
        bool finite() const { return std::isfinite(x) && std::isfinite(y) && std::isfinite(z); }
    };

    struct Quat
    {
        float x{}, y{}, z{}, w = 1;

        Quat operator*(Quat o) const // the rotation o, then this one
        {
            return {w * o.x + x * o.w + y * o.z - z * o.y, w * o.y - x * o.z + y * o.w + z * o.x,
                    w * o.z + x * o.y - y * o.x + z * o.w, w * o.w - x * o.x - y * o.y - z * o.z};
        }
        Quat inverse() const { return {-x, -y, -z, w}; } // of a rotation
        Vec rotate(Vec v) const
        {
            Vec q{x, y, z}, t = q.cross(v) * 2.0f;
            return v + t * w + q.cross(t);
        }
        bool finite() const { return std::isfinite(x) && std::isfinite(y) && std::isfinite(z) && std::isfinite(w); }
    };

    constexpr float DEGREES = 57.29578f;

    // How many degrees an eye turns for a curve value of 1, measured in game with config.ini's gaze_calibrate (both
    // eyes of Raphael, and Cyril's left, 2026-12-07; within 0.5 degrees of each other, linear from 0 to 1). Outward is
    // away from the nose: the left eye looking to the character's left. The first guesses, 30 sideways and 25 up or
    // down for both eyes, turned the eyes 13-41% too far sideways (more outward than inward, so the two eyes
    // disagreed) and 59% too far down.
    constexpr float DEGREES_OUTWARD = 42.2f, DEGREES_INWARD = 37.4f, DEGREES_UP = 30.0f, DEGREES_DOWN = 39.7f;
    // Someone further off-centre than this is not looked at: the eyes go back to the game's. They are looked at
    // again once within the second number.
    constexpr float REACH_SIDE = 50, REACH_UP = 35, REACH_AGAIN = 0.9f;

    // One of a bone's six axis directions (+X, -X, +Y, -Y, +Z, -Z) as the bone is turned now.
    inline Vec bone_axis(Quat bone, int axis)
    {
        Vec unit{axis / 2 == 0 ? 1.0f : 0.0f, axis / 2 == 1 ? 1.0f : 0.0f, axis / 2 == 2 ? 1.0f : 0.0f};
        return bone.rotate(unit) * (axis % 2 ? -1.0f : 1.0f);
    }

    // The axis of a bone that points most along a direction.
    inline int axis_along(Quat bone, Vec direction)
    {
        int best = 0;
        for (int axis = 1; axis < 6; ++axis)
            if (bone_axis(bone, axis).dot(direction) > bone_axis(bone, best).dot(direction)) best = axis;
        return best;
    }
    constexpr const wchar_t* AXIS_NAMES[6] = {L"+X", L"-X", L"+Y", L"-Y", L"+Z", L"-Z"};

    // A head's own directions, each of length 1.
    struct HeadFrame
    {
        Vec right, up, forward;
        bool ok = false;
    };

    // left_eye and right_eye are the character's own left and right; up_axis is the head bone's axis that points
    // up when the head is level (axis_along(head, {0, 0, 1}) on a standing character).
    inline HeadFrame head_frame(Vec left_eye, Vec right_eye, Quat head, int up_axis)
    {
        HeadFrame frame;
        Vec across = right_eye - left_eye;
        float apart = across.length();
        if (!(apart > 0.5f) || !across.finite() || !head.finite()) return frame;
        frame.right = across * (1 / apart);
        Vec up = bone_axis(head, up_axis);
        up = up - frame.right * up.dot(frame.right);
        float tall = up.length();
        if (!(tall > 0.5f)) return frame;
        frame.up = up * (1 / tall);
        frame.forward = frame.right.cross(frame.up);
        frame.ok = true;
        return frame;
    }

    // A direction as the head sees it, in degrees: to the character's right, and up.
    struct EyeAngles
    {
        float right{}, up{};
    };

    inline EyeAngles angles_of(const HeadFrame& frame, Vec direction)
    {
        float side = direction.dot(frame.right), ahead = direction.dot(frame.forward), above = direction.dot(frame.up);
        return {std::atan2(side, ahead) * DEGREES, std::atan2(above, std::hypot(side, ahead)) * DEGREES};
    }

    // Whether someone in that direction is within the eyes' reach; `reached` is the answer the last time.
    inline bool within_reach(EyeAngles to_target, bool reached)
    {
        float margin = reached ? 1.0f : REACH_AGAIN;
        return std::abs(to_target.right) < REACH_SIDE * margin && std::abs(to_target.up) < REACH_UP * margin;
    }

    // The curves of one eye, in the order of EYE_CURVES: look left, right, up, down. Left and right are the
    // character's own.
    using EyeCurves = std::array<float, 4>;
    constexpr const char* EYE_CURVES[2][4] = {
            {"CTRL_expressions_eyeLookLeftL", "CTRL_expressions_eyeLookRightL", "CTRL_expressions_eyeLookUpL", "CTRL_expressions_eyeLookDownL"},
            {"CTRL_expressions_eyeLookLeftR", "CTRL_expressions_eyeLookRightR", "CTRL_expressions_eyeLookUpR", "CTRL_expressions_eyeLookDownR"},
    };

    // eye: 0 the character's left, 1 its right.
    inline EyeCurves eye_curves(EyeAngles angles, int eye)
    {
        const float to_left = eye == 0 ? DEGREES_OUTWARD : DEGREES_INWARD, to_right = eye == 0 ? DEGREES_INWARD : DEGREES_OUTWARD;
        return {std::clamp(-angles.right / to_left, 0.0f, 1.0f), std::clamp(angles.right / to_right, 0.0f, 1.0f),
                std::clamp(angles.up / DEGREES_UP, 0.0f, 1.0f), std::clamp(-angles.up / DEGREES_DOWN, 0.0f, 1.0f)};
    }

    // The curves that make an eye (0 the character's left, 1 its right) at this position look at a point.
    inline EyeCurves look_at(const HeadFrame& frame, Vec position, Vec point, int eye)
    {
        return eye_curves(angles_of(frame, point - position), eye);
    }

    // The game's own direction for a face's eyes. Whoever wrote a line of dialogue may have given it one (the line's
    // EyesLookAtDirection: down, to a side, around), and the game's face then holds it while the line is spoken.
    // The number is the game's E_Facial_LookAt; 0 means the line has none. Null for 0, else words for the log.
    constexpr const wchar_t* AUTHORED_LOOKS[] = {nullptr,          L"up",          L"down",           L"to the right",  L"to the left",
                                                 L"up and right",  L"up and left", L"down and right", L"down and left", L"around"};
    constexpr const wchar_t* authored_look(uint8_t eyes_look)
    {
        return eyes_look < std::size(AUTHORED_LOOKS) ? AUTHORED_LOOKS[eyes_look] : L"somewhere this mod has no word for";
    }

    // Seconds to blend eye contact in, to blend it out to the game's eyes when the conversation is over, and to
    // blend it out when the game has a direction of its own for the eyes (quicker: that look belongs to the line
    // from its first words).
    constexpr float GAZE_IN = 0.3f, GAZE_OUT = 0.5f, GAZE_YIELD = 0.2f;

    // How much of the mod's eye direction shows on a face, 0 (the game's eyes) to 1, `step` seconds on.
    // contact: the face is in a conversation and can see whom it looks at. authored: the game has a direction of
    // its own for these eyes now (authored_look); that goes first, so eye contact is out for as long as it lasts.
    inline float gaze_weight(float weight, bool contact, bool authored, float step)
    {
        const float change = authored ? -step / GAZE_YIELD : contact ? step / GAZE_IN : -step / GAZE_OUT;
        return std::clamp(weight + change, 0.0f, 1.0f);
    }

    // For calibration. How far an eye bone has turned the eye since it was at rest, as the head sees it. The bone's
    // rotation is taken relative to the head bone (eye_in_head), so that the head may move in between.
    inline Quat eye_in_head(Quat head, Quat eye)
    {
        return head.inverse() * eye;
    }
    inline EyeAngles eye_turn(const HeadFrame& frame, Quat head, Quat rest_in_head, Quat eye)
    {
        Quat turn = head * (eye_in_head(head, eye) * rest_in_head.inverse()) * head.inverse();
        return angles_of(frame, turn.rotate(frame.forward));
    }
}
