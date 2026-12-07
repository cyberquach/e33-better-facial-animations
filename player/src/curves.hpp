// Rewrites the curves of a face's pose: the game's values go in, the baked line's and the mod's eye direction come
// out. What happens to each curve is described at the top of main.cpp. No engine code here: main.cpp points this at
// the engine's memory, and says how that memory grows.
#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <string_view>
#include <unordered_map>
#include <vector>

#include "pack.hpp"

namespace bfa
{
    // UE::Anim::FCurveElement (Unreal Engine 5.4): one named number of a pose. The name is an FName, as its 8 bytes.
    struct CurveElement
    {
        uint64_t name;
        float value;
        uint8_t flags;
    };
    static_assert(sizeof(CurveElement) == 16);

    // FBlendedHeapCurve: a TArray of elements, and whether it is sorted by name.
    struct Curves
    {
        CurveElement* elements;
        int32_t count, capacity;
        bool sorted;
    };

    // Whether this can be a pose's curves; false means the memory is not what the mod takes it for.
    inline bool plausible(const Curves& curves)
    {
        return curves.count >= 0 && curves.count <= curves.capacity && curves.capacity <= 4096 && (!curves.count || curves.elements);
    }

    enum class Use : uint8_t
    {
        Keep,       // not ours: leave the game's value
        Fade,       // a face control the line does not drive: fade the game's value out
        Drive,      // blend to the baked value
        Blink,      // the larger of the game's and the baked value
        FadeTongue, // Fade and Drive for the tongue: only as far as the line on the face has a tongue of its own
        DriveTongue,
    };

    // What to do with a curve, by its name and whether the line's pack has it.
    inline Use use_of(std::string_view curve, bool baked)
    {
        if (!curve.starts_with("CTRL_expressions_") || curve.starts_with("CTRL_expressions_eyeLook")) return Use::Keep;
        if (curve.starts_with("CTRL_expressions_eyeBlink")) return baked ? Use::Blink : Use::Keep;
        if (curve.starts_with(TONGUE)) return baked ? Use::DriveTongue : Use::FadeTongue;
        return baked ? Use::Drive : Use::Fade;
    }

    // A pack's curves under the names the engine has for them.
    struct BakedCurves
    {
        std::vector<uint64_t> names;               // per pack curve
        std::vector<Use> uses;                     // per pack curve
        std::unordered_map<uint64_t, int> numbers; // by name

        void add(std::string_view curve, uint64_t name)
        {
            numbers[name] = int(names.size());
            names.push_back(name);
            uses.push_back(use_of(curve, true));
        }
    };

    // What a line puts on a face now.
    struct LinePose
    {
        const float* values; // per pack curve, as baked
        float strength;      // scales them
        float weight;        // how much of the baked face shows: 0 = the game's face
        float tongue_weight; // the same for the tongue's curves
    };

    using Realloc = void* (*)(void* memory, size_t bytes); // the allocator the curves' memory came from

    // Adds a curve the pose does not have.
    inline void add(Curves& curves, uint64_t name, float value, Realloc realloc)
    {
        if (curves.count == curves.capacity)
        {
            const int32_t more = curves.capacity + 32;
            auto grown = static_cast<CurveElement*>(realloc(curves.elements, more * sizeof(CurveElement)));
            if (!grown) return;
            curves.elements = grown;
            curves.capacity = more;
        }
        curves.elements[curves.count++] = {name, value, 0};
        curves.sorted = false; // the engine sorts again when it needs to
    }

    // Puts a line on a pose. use_of_other(name) is use_of() for a curve the pack does not have. `found` is working
    // memory, kept by the caller so that no call allocates.
    template <typename UseOfOther>
    void rewrite(Curves& curves, const BakedCurves& baked, const LinePose& line, std::vector<uint8_t>& found, UseOfOther&& use_of_other,
                 Realloc realloc)
    {
        found.assign(baked.names.size(), 0);
        for (int i = 0; i < curves.count; ++i)
        {
            CurveElement& curve = curves.elements[i];
            auto number = baked.numbers.find(curve.name);
            if (number == baked.numbers.end())
            {
                const Use use = use_of_other(curve.name);
                if (use == Use::Fade) curve.value *= 1.0f - line.weight;
                if (use == Use::FadeTongue) curve.value *= 1.0f - line.tongue_weight;
                continue;
            }
            found[number->second] = 1;
            const Use use = baked.uses[number->second];
            float ours = line.values[number->second] * line.strength;
            if (use == Use::Blink) ours = std::max(ours, curve.value);
            if (use != Use::Keep) curve.value += (ours - curve.value) * (use == Use::DriveTongue ? line.tongue_weight : line.weight);
        }

        // Curves the line drives that the game's pose does not have at all (it leaves out curves at zero).
        for (int i = 0; i < int(baked.names.size()); ++i)
        {
            const float ours = line.values[i] * line.strength * (baked.uses[i] == Use::DriveTongue ? line.tongue_weight : line.weight);
            if (found[i] || baked.uses[i] == Use::Keep || std::abs(ours) < 0.001f) continue;
            add(curves, baked.names[i], ours, realloc);
        }
    }

    using EyeNames = std::array<uint64_t, 8>; // the engine's names for EYE_CURVES (gaze.hpp): the left eye's four, then the right's
    using EyeValues = std::array<float, 8>;

    // Blends a pose's eye direction from the game's to `gaze`, by `weight`.
    inline void rewrite_eyes(Curves& curves, const EyeNames& names, const EyeValues& gaze, float weight, Realloc realloc)
    {
        bool found[8]{};
        for (int i = 0; i < curves.count; ++i)
            for (int eye = 0; eye < 8; ++eye)
                if (curves.elements[i].name == names[eye])
                {
                    curves.elements[i].value += (gaze[eye] - curves.elements[i].value) * weight;
                    found[eye] = true;
                }
        for (int eye = 0; eye < 8; ++eye)
            if (!found[eye] && gaze[eye] * weight >= 0.001f) add(curves, names[eye], gaze[eye] * weight, realloc);
    }
}
