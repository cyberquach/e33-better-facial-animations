// Better Facial Animations - Expedition 33
//
// When a voice line starts, plays that line's pre-baked face animation on the speaker's MetaHuman face in place of
// the game's own dialogue face. See README.md for what the mod does, and pack.hpp for the data.
//
// How it reaches the face
//   A MetaHuman face is posed by "RigLogic", which reads about 270 numbers named CTRL_expressions_* (jaw open,
//   left brow up, ...). The game computes them in the face's animation blueprint, then hands them to a second,
//   "post-process" blueprint whose first node (a FAnimNode_LinkedInputPose) just passes them on to RigLogic.
//   The mod steps in at that hand-over: each time the node runs, it first rewrites the numbers the node was given.
//     - curves the baked line drives: blended from the game's value to the baked value
//     - blinks:                       the larger of the game's and the baked value (the bake does not blink)
//     - anything that is not a CTRL_expressions_* curve: left alone
//     - eye direction: left alone by the line; see "Eye contact"
//     - every other CTRL_expressions_* curve: faded out, so the game's talking loop does not add on top
//     - the tongue (CTRL_expressions_tongue*): as above if the line was baked with tongue motion; if it was
//       not, the game's own tongue animation is left alone
//
// A line over time
//   A line is played to its end, its last frame (the face at rest in the emotion of the line) is held for the
//   "linger" setting, and then the game's face comes back. The mouth goes neutral as soon as the speech is over
//   ("mouth_rest"). timeline.hpp has that part.
//
// Eye contact
//   Those in a conversation look at each other: the speaker at whoever spoke before (else at the player's
//   character), the others at the speaker. A speaker's eyes leave the listener now and then, at the line's pauses
//   and changes of emotion (gaze_director.hpp decides when and where to). Once a frame, on the game's main thread,
//   the mod reads where everyone's eyes are and works out the eye curves (gaze.hpp); the rewrite above then blends
//   them in over the game's own eye direction. A while after the last line, the game's eyes come back.
//
// Safety
//   The node is engine code without a public interface, so the mod works on its memory directly. Everything it
//   relies on is checked first (see Player::layout_problem and Player::hook); if a check fails, the mod logs one
//   line and the game plays as if the mod were not installed.
#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include <Windows.h>

#include <atomic>
#include <chrono>
#include <cwctype>
#include <format>
#include <map>
#include <mutex>
#include <unordered_map>
#include <unordered_set>

#include <DynamicOutput/DynamicOutput.hpp>
#include <Mod/CppUserModBase.hpp>
#include <Unreal/AActor.hpp>
#include <Unreal/CoreUObject/UObject/Class.hpp>
#include <Unreal/CoreUObject/UObject/UnrealType.hpp>
#include <Unreal/FMemory.hpp>
#include <Unreal/FWeakObjectPtr.hpp>
#include <Unreal/Hooks/Hooks.hpp>
#include <Unreal/NameTypes.hpp>
#include <Unreal/UObject.hpp>
#include <Unreal/UObjectGlobals.hpp>

#include "gaze.hpp"
#include "gaze_director.hpp"
#include "pack.hpp"
#include "timeline.hpp"

namespace
{
    using namespace RC;
    using namespace RC::Unreal;

    double now()
    {
        return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
    }

    // ---- The engine memory this mod reads and writes (Unreal Engine 5.4) ------------------------------------------

    // UE::Anim::FCurveElement: one named number of a pose.
    struct CurveElement
    {
        FName name;
        float value;
        uint8_t flags;
    };
    static_assert(sizeof(FName) == 8 && sizeof(CurveElement) == 16);

    // FBlendedHeapCurve: a TArray of elements, and whether it is sorted by name.
    struct Curves
    {
        CurveElement* elements;
        int32_t count, capacity;
        bool sorted;
    };

    // FAnimNode_LinkedInputPose. The first three offsets are checked against the game's own description of the
    // struct; the curve and proxy offsets come from the engine source and are checked by their contents.
    constexpr int NODE_SIZE = 0xB8;
    constexpr int NODE_NAME = 0x10, NODE_GRAPH = 0x18, NODE_INPUT_POSE = 0x20;
    constexpr int NODE_CURVES = 0x48; // CachedInputCurve: what the node passes on when it has no proxy
    constexpr int NODE_PROXY = 0xB0;  // InputProxy: null in a post-process blueprint
    constexpr int EVALUATE = 3;       // FAnimNode_Base::Evaluate_AnyThread in the node's table of virtual functions
    constexpr int TABLE_SIZE = 64;    // more than any animation node has
    using Evaluate = void (*)(void* node, void* output);

    // FTransform, as GetSocketTransform returns it.
    struct alignas(16) Transform
    {
        double rotation[4], translation[4], scale[4]; // x, y, z of each; rotation also w
    };
    static_assert(sizeof(Transform) == 0x60);

    template <typename T> T& at(void* base, int offset)
    {
        return *reinterpret_cast<T*>(static_cast<char*>(base) + offset);
    }

    // ---- Small helpers --------------------------------------------------------------------------------------------

    template <typename... Args> void log(std::wformat_string<Args...> format, Args&&... args)
    {
        Output::send(std::wstring(L"[BetterFacialAnimations] ") + std::format(format, std::forward<Args>(args)...) + L"\n");
    }

    std::wstring wide(const std::string& text)
    {
        return std::wstring(text.begin(), text.end());
    }

    uint64_t bits(FName name)
    {
        uint64_t value;
        std::memcpy(&value, &name, sizeof(value));
        return value;
    }

    // The mod's folder: this file is <mod folder>/dlls/main.dll.
    std::filesystem::path mod_folder()
    {
        HMODULE module{};
        wchar_t path[1024]{};
        GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                           reinterpret_cast<const wchar_t*>(&mod_folder), &module);
        GetModuleFileNameW(module, path, 1023);
        return std::filesystem::path(path).parent_path().parent_path();
    }

    bool in_game_executable(const void* address)
    {
        auto base = reinterpret_cast<const char*>(GetModuleHandleW(nullptr));
        auto dos = reinterpret_cast<const IMAGE_DOS_HEADER*>(base);
        auto size = reinterpret_cast<const IMAGE_NT_HEADERS*>(base + dos->e_lfanew)->OptionalHeader.SizeOfImage;
        return address >= base && address < base + size;
    }

    struct Config
    {
        bool enabled = true;
        float strength = 1.0f; // scales the baked animation; 1.0 = as baked
        float linger = 1.0f;   // seconds a line's last frame stays on the face before the game's face returns
        float mouth_rest = bfa::MOUTH_REST; // seconds the mouth takes to go neutral once the speech is over
        float upper_lip_max = bfa::UPPER_LIP_MAX; // highest lift of the upper lip (soft cap)
        bool debug = false;    // log every voice line and what was done with it
        bool gaze = true;      // eye contact in conversations
        float gaze_hold = 1.0f; // 0-2: how firmly a speaker holds the listener's eye; 2 never looks away
        bool gaze_calibrate = false; // sweep the first face's eye curves and log how far the eyes turn

        // Reads "name = value" lines; anything else in the file is ignored.
        void read(const std::filesystem::path& path)
        {
            std::ifstream file(path);
            for (std::string row; std::getline(file, row);)
            {
                std::erase_if(row, [](unsigned char c) { return std::isspace(c); });
                auto equals = row.find('=');
                if (equals == std::string::npos || row[0] == ';' || row[0] == '#') continue;
                std::string name = row.substr(0, equals), value = row.substr(equals + 1);
                if (name == "enabled") enabled = value == "true";
                if (name == "debug") debug = value == "true";
                if (name == "strength") strength = std::clamp(float(std::atof(value.c_str())), 0.0f, 2.0f);
                if (name == "linger") linger = std::clamp(float(std::atof(value.c_str())), 0.0f, 60.0f);
                if (name == "mouth_rest") mouth_rest = std::clamp(float(std::atof(value.c_str())), 0.0f, 5.0f);
                if (name == "upper_lip_max") upper_lip_max = std::clamp(float(std::atof(value.c_str())), 0.0f, 1.0f);
                if (name == "gaze") gaze = value == "true";
                if (name == "gaze_hold") gaze_hold = std::clamp(float(std::atof(value.c_str())), 0.0f, 2.0f);
                if (name == "gaze_calibrate") gaze_calibrate = value == "true";
            }
        }
    };

    // ---- The player -----------------------------------------------------------------------------------------------

    enum class Use : uint8_t
    {
        Keep,       // not ours: leave the game's value
        Fade,       // a face control the line does not drive: fade the game's value out
        Drive,      // blend to the baked value
        Blink,      // the larger of the game's and the baked value
        FadeTongue, // Fade and Drive for the tongue: only as far as the line on the face has a tongue of its own
        DriveTongue,
    };

    // One language's baked lines, with its curve names as the engine knows them.
    struct Voice
    {
        std::unique_ptr<bfa::Pack> pack;
        std::vector<FName> names;                       // per pack curve
        std::vector<Use> uses;                          // per pack curve
        std::unordered_map<uint64_t, int> curve_number; // by name
    };

    using GazeCurves = std::array<float, 8>; // bfa::EYE_CURVES: the left eye's four, then the right eye's

    // A face the mod works on: it has been given a line, or its eyes are in a conversation. It stays here, at
    // weight 0, between lines.
    struct Face
    {
        void* node{};              // the FAnimNode_LinkedInputPose inside ...
        FWeakObjectPtr animation;  // ... this post-process animation instance
        FWeakObjectPtr sound;      // the audio component playing the line
        const Voice* voice{};      // of its line; null on a face that has not spoken
        bfa::Timeline timeline;    // what the face shows
        std::vector<uint8_t> found;
        float gaze_weight{};       // how much of gaze shows: 0 = the game's eye direction
        GazeCurves gaze{};
    };

    // What find_face() finds on an actor.
    struct FoundFace
    {
        void* node{};
        UObject* animation{};
        UObject* mesh{};
    };

    struct Bone
    {
        bfa::Vec at;
        bfa::Quat turn;
    };

    // The eyes of someone in a conversation. Only the game's main thread touches these.
    struct Gazer
    {
        void* node{};         // its Face
        FWeakObjectPtr mesh;  // the face's mesh: its bones say where the eyes are
        FWeakObjectPtr actor;
        void* target{};       // the node of the face it looks at
        double spoke_until = -1e9;   // when its last line's speech ends
        double engaged_until = -1e9; // it is in a conversation until then
        bfa::GazeDirector director{};
        struct
        {
            uint64_t id{}; // 0: not speaking
            double started{};
            float seconds{};
            std::vector<bfa::GazeBeat> beats;
        } line;
        // Read every frame:
        bool seen{};          // the bones could be read
        Bone eyes[2], head;   // left, right
        int up_axis = -1;     // the head bone's axis that points up; found the first time
        bool reaches = true;  // the target is within the eyes' reach
        float weight{};
        GazeCurves curves{};
    };

    constexpr double CONVERSATION = 20; // seconds after speaking that someone is still looked at, and looks
    constexpr double GAZE_STAYS = 10;   // seconds after a line that eye contact is kept up
    constexpr float GAZE_IN = 0.3f, GAZE_OUT = 0.5f; // seconds to blend eye contact in, and back to the game's eyes
    constexpr const wchar_t* BONES[3] = {L"FACIAL_L_Eye", L"FACIAL_R_Eye", L"head"};

    class Player
    {
      public:
        Config config;

        // Called by the game on its main thread when any sound component starts playing.
        void on_play(UObject* component)
        {
            if (report_failure()) return;
            auto sound = component->GetValuePtrByPropertyNameInChain<UObject*>(STR("Sound"));
            if (!sound || !*sound) return;

            // "/Game/L10N/fr-FR/Audio/.../VO_X.VO_X" -> "fr-FR", "audio/.../vo_x". English sits directly under /Game/.
            std::wstring path = (*sound)->GetPathName();
            if (!path.starts_with(L"/Game/")) return;
            path = path.substr(6, path.rfind(L'.') - 6);
            std::wstring language = L"en";
            if (path.starts_with(L"L10N/"))
            {
                auto slash = path.find(L'/', 5);
                if (slash == path.npos) return;
                language = path.substr(5, slash - 5);
                path = path.substr(slash + 1);
            }
            std::string key;
            for (wchar_t c : path) key += char(std::towlower(c));
            auto name = key.rfind('/');
            if (name == key.npos || !key.substr(name).starts_with("/vo_")) return; // not a voice line

            Voice* voice = voice_for(language);
            auto line = voice ? voice->pack->line(key) : nullptr;
            if (!line) return debug(L"{}: vanilla (not baked for '{}')", path, language);
            std::wstring problem;
            FoundFace found;
            AActor* speaker = owner_of(component);
            if (!speaker || !find_face(speaker, found, problem)) return debug(L"{}: vanilla ({})", path, speaker ? problem : L"the sound has no owning actor");
            debug(L"{}: playing {:.2f} s speech, {:.2f} s in all, {}, on {}", path, line->speech_seconds, line->seconds,
                  line->tongue ? L"with tongue" : L"the game's tongue", found.mesh->GetName());

            const double time = now();
            if (config.gaze) join_conversation(speaker, found, *line, time);
            std::vector<void*> cut_short;
            {
                std::scoped_lock lock(mutex);
                std::erase_if(faces, [&](Face& face) { return face.node != found.node && !face.animation.Get(); });
                for (auto& other : faces)
                    if (other.node != found.node && other.sound.Get() == component && other.timeline.skip(time)) cut_short.push_back(other.node);
                Face& face = face_for(found);
                face.sound = component;
                face.voice = voice;
                face.timeline.start(voice->pack.get(), std::move(line), time);
            }
            end_lines(cut_short, time);
        }

        // Called by the game on its main thread when a sound component is stopped.
        void on_stop(UObject* component)
        {
            const double time = now();
            std::vector<void*> skipped;
            {
                std::scoped_lock lock(mutex);
                for (auto& face : faces)
                    if (face.sound.Get() == component && face.timeline.skip(time)) skipped.push_back(face.node);
            }
            if (!skipped.empty()) debug(L"line skipped");
            end_lines(skipped, time);
        }

        // Called by the game on its main thread once a frame: where everyone's eyes go.
        void on_tick()
        {
            if (failure || gaze_off || gazers.empty()) return;
            const double time = now();
            const float step = float(std::clamp(time - ticked_at, 0.0, 0.1));
            ticked_at = time;
            std::erase_if(gazers, [&](Gazer& gazer) { return !gazer.mesh.Get() || time > gazer.engaged_until + CONVERSATION; });
            for (auto& gazer : gazers)
                gazer.seen = read_bone(gazer, 0, gazer.eyes[0]) && read_bone(gazer, 1, gazer.eyes[1]) && read_bone(gazer, 2, gazer.head);
            for (auto& gazer : gazers) aim(gazer, time, step);
            if (config.gaze_calibrate) calibrate(time);

            std::scoped_lock lock(mutex);
            for (auto& gazer : gazers)
                for (auto& face : faces)
                    if (face.node == gazer.node)
                    {
                        face.gaze_weight = gazer.weight;
                        face.gaze = gazer.curves;
                    }
        }

        // Called on an animation thread just before a hooked node hands its curves on.
        void before_evaluate(void* node)
        {
            if (failure) return;
            std::scoped_lock lock(mutex);
            auto face = std::find_if(faces.begin(), faces.end(), [&](Face& face) { return face.node == node; });
            if (face == faces.end()) return;
            bool line = face->timeline.advance(now(), config.linger, config.mouth_rest, config.upper_lip_max);
            if (!line && face->gaze_weight <= 0) return;

            Curves& curves = at<Curves>(node, NODE_CURVES);
            if (at<void*>(node, NODE_PROXY)) return void(failure = L"the face's input node takes its pose from a proxy");
            if (curves.count < 0 || curves.count > curves.capacity || curves.capacity > 4096 || (curves.count && !curves.elements))
                return void(failure = L"the face's curves are not where this mod expects them");
            if (line) rewrite(curves, *face);
            if (face->gaze_weight > 0) rewrite_eyes(curves, *face);
        }

        // Puts every face back the way the game made it.
        void unhook_all()
        {
            std::scoped_lock lock(mutex);
            for (auto& face : faces)
                if (face.animation.Get() && at<void**>(face.node, 0) == hooked_table + 1) at<void**>(face.node, 0) = game_table;
            faces.clear();
            gazers.clear();
        }

        Evaluate game_evaluate{};

      private:
        std::mutex mutex; // guards faces and other_curves: lines start on the main thread, faces run on others.
                          // Never held while calling into the game.
        std::vector<Face> faces;
        std::unordered_map<uint64_t, Use> other_curves; // curves that are in no pack: Keep or Fade
        std::map<std::wstring, std::unique_ptr<Voice>> voices; // by language; null = no pack for it
        std::atomic<const wchar_t*> failure{};          // set once, on any thread; the mod then does nothing
        bool failure_reported{};
        bool layout_checked{};
        void** game_table{};                 // the node's own table of virtual functions
        void* hooked_table[TABLE_SIZE + 1]{}; // a copy with Evaluate replaced; [0] is the entry before the table

        // Eye contact; the main thread's alone, but for eye_names, which do not change once any face has gaze.
        std::vector<Gazer> gazers;
        bool gaze_off{};       // eye contact could not be set up
        bool gaze_checked{}, gaze_described{}, bones_reported{};
        double ticked_at{};
        uint64_t lines_started{};
        FName bone_names[3];
        FName eye_names[8];
        UFunction* socket_transform{};
        UFunction* socket_exists{};
        UFunction* get_player_pawn{};
        UObject* statics{};
        struct
        {
            void* node{}; // the face being swept
            double started{};
            bfa::Quat rest{};
            int logged = -1;
            bool done{};
        } calibration;

        template <typename... Args> void debug(std::wformat_string<Args...> format, Args&&... args)
        {
            if (config.debug) log(format, std::forward<Args>(args)...);
        }

        bool report_failure()
        {
            if (failure && !failure_reported)
            {
                failure_reported = true;
                log(L"turned off, the game plays as without the mod: {}", failure.load());
            }
            return failure != nullptr;
        }

        // The language's pack, opened the first time a line in that language plays.
        Voice* voice_for(const std::wstring& language)
        {
            auto known = voices.find(language);
            if (known != voices.end()) return known->second.get();
            auto path = mod_folder() / L"data" / (language + L".bfa");
            auto voice = std::make_unique<Voice>();
            voice->pack = bfa::Pack::open(path);
            if (!voice->pack)
            {
                log(L"no animation data for voice language '{}' ({})", language, path.wstring());
                return voices.emplace(language, nullptr).first->second.get();
            }
            for (auto& curve : voice->pack->curves)
            {
                bool control = curve.starts_with("CTRL_expressions_");
                bool look = curve.starts_with("CTRL_expressions_eyeLook"), blink = curve.starts_with("CTRL_expressions_eyeBlink");
                voice->names.emplace_back(wide(curve).c_str(), FNAME_Add);
                bool tongue = curve.starts_with(bfa::TONGUE);
                voice->uses.push_back(!control || look ? Use::Keep : blink ? Use::Blink : tongue ? Use::DriveTongue : Use::Drive);
                voice->curve_number[bits(voice->names.back())] = int(voice->names.size()) - 1;
            }
            log(L"{}: {} lines", path.wstring(), voice->pack->lines());
            return voices.emplace(language, std::move(voice)).first->second.get();
        }

        AActor* owner_of(UObject* component)
        {
            struct
            {
                AActor* owner{};
            } result;
            UFunction* get_owner = component->GetFunctionByNameInChain(STR("GetOwner"));
            if (get_owner) component->ProcessEvent(get_owner, &result);
            return result.owner;
        }

        // The actor's face, with its node hooked; false and a reason if there is none.
        bool find_face(AActor* actor, FoundFace& found, std::wstring& problem)
        {
            static UClass* mesh_class = UObjectGlobals::StaticFindObject<UClass*>(nullptr, nullptr, STR("/Script/Engine.SkeletalMeshComponent"));
            if (!mesh_class) return problem = L"the game has no skeletal meshes", false;

            // The face is the mesh whose post-process animation runs RigLogic.
            for (UObject* mesh : actor->K2_GetComponentsByClass(mesh_class))
            {
                auto instance = mesh ? mesh->GetValuePtrByPropertyNameInChain<UObject*>(STR("PostProcessAnimInstance")) : nullptr;
                if (!instance || !*instance || !(*instance)->GetPropertyByNameInChain(STR("AnimGraphNode_RigLogic"))) continue;
                FProperty* input = (*instance)->GetPropertyByNameInChain(STR("AnimGraphNode_LinkedInputPose"));
                if (!input) return problem = L"the face's post-process animation has no input node", false;
                void* node = input->ContainerPtrToValuePtr<void>(*instance);
                auto wrong = layout_problem(input);
                if (!wrong) wrong = hook(node);
                if (wrong)
                {
                    failure = wrong;
                    report_failure();
                    return problem = L"the mod has turned itself off", false;
                }
                found = {node, *instance, mesh};
                return true;
            }
            return problem = L"no MetaHuman face on " + actor->GetName(), false;
        }

        // The face's entry in faces, new if need be. Call with the mutex held.
        Face& face_for(const FoundFace& found)
        {
            auto face = std::find_if(faces.begin(), faces.end(), [&](Face& face) { return face.node == found.node; });
            if (face == faces.end()) face = faces.emplace(faces.end());
            if (face->animation.Get() != found.animation) *face = {}; // a new face at an old one's address
            face->node = found.node;
            face->animation = found.animation;
            return *face;
        }

        // Checks, once, that the node is laid out the way this mod was written for. Null if it is.
        const wchar_t* layout_problem(FProperty* input)
        {
            if (layout_checked) return nullptr;
            auto property = CastField<FStructProperty>(input);
            auto type = property ? property->GetStruct() : nullptr;
            if (!type || type->GetName() != STR("AnimNode_LinkedInputPose")) return L"the input node is not a FAnimNode_LinkedInputPose";
            if (type->GetPropertiesSize() != NODE_SIZE) return L"FAnimNode_LinkedInputPose has another size in this game version";
            for (auto [name, offset] : {std::pair{STR("Name"), NODE_NAME}, {STR("Graph"), NODE_GRAPH}, {STR("InputPose"), NODE_INPUT_POSE}})
            {
                FProperty* member = type->FindProperty(FName(name, FNAME_Find));
                if (!member || member->GetOffset_Internal() != offset) return L"FAnimNode_LinkedInputPose has another layout in this game version";
            }
            layout_checked = true;
            return nullptr;
        }

        // Makes the node call before_evaluate() first, by pointing it at a copy of its table of virtual functions
        // in which Evaluate is ours. No game code is modified. Null if hooked (now or before), else the problem.
        const wchar_t* hook(void* node);

        // Rewrites the curves a face's node is about to hand on, as described at the top of this file.
        void rewrite(Curves& curves, Face& face)
        {
            const Voice& voice = *face.voice;
            const float weight = face.timeline.weight, strength = config.strength;
            const float tongue_weight = weight * face.timeline.tongue;
            face.found.assign(voice.names.size(), 0);
            for (int i = 0; i < curves.count; ++i)
            {
                CurveElement& curve = curves.elements[i];
                auto baked = voice.curve_number.find(bits(curve.name));
                if (baked == voice.curve_number.end())
                {
                    Use use = use_of_other(curve.name);
                    if (use == Use::Fade) curve.value *= 1.0f - weight;
                    if (use == Use::FadeTongue) curve.value *= 1.0f - tongue_weight;
                    continue;
                }
                face.found[baked->second] = 1;
                Use use = voice.uses[baked->second];
                float ours = face.timeline.values[baked->second] * strength;
                if (use == Use::Blink) ours = std::max(ours, curve.value);
                if (use != Use::Keep) curve.value += (ours - curve.value) * (use == Use::DriveTongue ? tongue_weight : weight);
            }

            // Curves the line drives that the game's pose does not have at all (it leaves out curves at zero).
            for (int i = 0; i < int(voice.names.size()); ++i)
            {
                float ours = face.timeline.values[i] * strength * (voice.uses[i] == Use::DriveTongue ? tongue_weight : weight);
                if (face.found[i] || voice.uses[i] == Use::Keep || std::abs(ours) < 0.001f) continue;
                add(curves, voice.names[i], ours);
            }
        }

        // Blends the eye direction of a face in a conversation from the game's to ours.
        void rewrite_eyes(Curves& curves, Face& face)
        {
            bool found[8]{};
            for (int i = 0; i < curves.count; ++i)
                for (int eye = 0; eye < 8; ++eye)
                    if (bits(curves.elements[i].name) == bits(eye_names[eye]))
                    {
                        curves.elements[i].value += (face.gaze[eye] - curves.elements[i].value) * face.gaze_weight;
                        found[eye] = true;
                    }
            for (int eye = 0; eye < 8; ++eye)
                if (!found[eye] && face.gaze[eye] * face.gaze_weight >= 0.001f) add(curves, eye_names[eye], face.gaze[eye] * face.gaze_weight);
        }

        // Adds a curve the game's pose does not have.
        void add(Curves& curves, FName name, float value)
        {
            if (curves.count == curves.capacity)
            {
                curves.capacity += 32;
                curves.elements = static_cast<CurveElement*>(FMemory::Realloc(curves.elements, curves.capacity * sizeof(CurveElement)));
            }
            curves.elements[curves.count++] = {name, value, 0};
            curves.sorted = false; // the engine sorts again when it needs to
        }

        // ---- Eye contact (main thread) ----

        // Finds, once, the engine functions eye contact needs. False, with one log line, if it cannot work here.
        bool gaze_ready()
        {
            if (gaze_checked) return !gaze_off;
            gaze_checked = true;
            auto function = [](const wchar_t* name) { return UObjectGlobals::StaticFindObject<UFunction*>(nullptr, nullptr, name); };
            socket_transform = function(STR("/Script/Engine.SceneComponent:GetSocketTransform"));
            socket_exists = function(STR("/Script/Engine.SceneComponent:DoesSocketExist"));
            get_player_pawn = function(STR("/Script/Engine.GameplayStatics:GetPlayerPawn"));
            statics = UObjectGlobals::StaticFindObject<UObject*>(nullptr, nullptr, STR("/Script/Engine.Default__GameplayStatics"));
            // The mod passes these functions their arguments as plain memory: that must be laid out as they expect.
            auto returns = [](UFunction* function, int offset, int size) {
                FProperty* result = function ? function->GetReturnProperty() : nullptr;
                return result && result->GetOffset_Internal() == offset && result->GetSize() == size;
            };
            gaze_off = !returns(socket_transform, 0x10, sizeof(Transform)) || !returns(socket_exists, 0x8, 1) ||
                       !returns(get_player_pawn, 0x10, sizeof(void*)) || !statics;
            if (gaze_off) return log(L"no eye contact: the game's functions for it are not as this mod expects; faces still animate"), false;
            for (int i = 0; i < 3; ++i) bone_names[i] = FName(BONES[i], FNAME_Add);
            for (int i = 0; i < 8; ++i) eye_names[i] = FName(wide(bfa::EYE_CURVES[i / 4][i % 4]).c_str(), FNAME_Add);
            return true;
        }

        bool read_bone(Gazer& gazer, int bone, Bone& out)
        {
            struct
            {
                FName socket;
                uint8_t space{}; // 0: in the world
                Transform result{};
            } call{bone_names[bone]};
            UObject* mesh = gazer.mesh.Get();
            if (!mesh) return false;
            mesh->ProcessEvent(socket_transform, &call);
            const double* at = call.result.translation;
            const double* turn = call.result.rotation;
            out = {{float(at[0]), float(at[1]), float(at[2])}, {float(turn[0]), float(turn[1]), float(turn[2]), float(turn[3])}};
            return out.at.finite() && out.turn.finite();
        }

        Gazer* gazer_of(void* node)
        {
            auto gazer = std::find_if(gazers.begin(), gazers.end(), [&](Gazer& gazer) { return gazer.node == node; });
            return node && gazer != gazers.end() ? &*gazer : nullptr;
        }

        // Makes this face one whose eyes can be aimed and looked at, if it has the bones for it.
        void add_gazer(AActor* actor, const FoundFace& face)
        {
            Gazer* known = gazer_of(face.node);
            if (!known) // One entry per character: when the game rebuilds a face, its new node replaces the old one.
            {           // Two entries for one character made it the "last speaker" for itself, and look at itself.
                auto same = std::find_if(gazers.begin(), gazers.end(), [&](Gazer& each) { return each.actor.Get() == actor; });
                if (same != gazers.end()) known = &*same;
            }
            if (known && known->node == face.node && known->mesh.Get() == face.mesh) return;
            for (int bone = 0; bone < 3; ++bone)
            {
                struct
                {
                    FName socket;
                    bool exists{};
                } call{bone_names[bone]};
                face.mesh->ProcessEvent(socket_exists, &call);
                if (call.exists) continue;
                if (!bones_reported) log(L"no eye contact for {}: its face has no bone named {}", actor->GetName(), BONES[bone]);
                bones_reported = true;
                return;
            }
            if (!known) known = &gazers.emplace_back();
            *known = {};
            known->node = face.node;
            known->mesh = face.mesh;
            known->actor = actor;
            known->director.Seed(uint32_t(reinterpret_cast<uintptr_t>(face.node) >> 4) ^ uint32_t(now() * 1000));
        }

        // A line starts: the speaker looks at whoever spoke last, or at the player's character; they and everyone
        // else who spoke a moment ago look at the speaker.
        void join_conversation(AActor* speaker, const FoundFace& face, const bfa::Line& line, double time)
        {
            if (!gaze_ready()) return;
            struct
            {
                UObject* world_of;
                int32_t player{};
                AActor* pawn{};
            } call{speaker};
            statics->ProcessEvent(get_player_pawn, &call);
            AActor* pawn = call.pawn;

            add_gazer(speaker, face);
            FoundFace pawn_face;
            std::wstring problem;
            if (pawn && pawn != speaker && find_face(pawn, pawn_face, problem))
            {
                add_gazer(pawn, pawn_face);
                std::scoped_lock lock(mutex);
                face_for(pawn_face);
            }

            Gazer* speaking = gazer_of(face.node);
            Gazer* partner{};
            Gazer* players{}; // the player's character
            for (auto& other : gazers)
            {
                if (&other == speaking || other.actor.Get() == speaker) continue;
                bool recent = time - other.spoke_until < CONVERSATION;
                if (other.actor.Get() == pawn) players = &other;
                if (recent && (!partner || other.spoke_until > partner->spoke_until)) partner = &other;
                if (!speaking || !(recent || &other == players)) continue;
                other.target = face.node;
                other.engaged_until = time + line.speech_seconds + GAZE_STAYS;
            }
            if (!speaking) return;
            if (!partner) partner = players;
            speaking->target = partner ? partner->node : nullptr;
            speaking->spoke_until = time + line.speech_seconds;
            speaking->engaged_until = speaking->spoke_until + GAZE_STAYS;
            speaking->line = {++lines_started, time, line.speech_seconds, line.beats};
            debug(L"eye contact: {} looks at {}, {} beats", name_of(*speaking), partner ? name_of(*partner) : L"nobody (the game's eyes)",
                  line.beats.size());
        }

        std::wstring name_of(Gazer& gazer)
        {
            UObject* actor = gazer.actor.Get();
            return actor ? actor->GetName() : L"someone gone";
        }

        // These faces' lines were cut short: they are no longer speaking, and the conversation may be over.
        void end_lines(const std::vector<void*>& nodes, double time)
        {
            for (void* node : nodes)
                if (Gazer* gazer = gazer_of(node))
                {
                    gazer->line.id = 0;
                    gazer->spoke_until = std::min(gazer->spoke_until, time);
                    for (auto& each : gazers) each.engaged_until = std::min(each.engaged_until, time + GAZE_STAYS);
                }
        }

        // Where this one's eyes go now, and how much of that shows.
        void aim(Gazer& gazer, double time, float step)
        {
            Gazer* target = gazer_of(gazer.target);
            bool on = time < gazer.engaged_until && gazer.seen && target && target->seen && target->actor.Get() != gazer.actor.Get();
            if (on)
            {
                if (gazer.up_axis < 0) gazer.up_axis = bfa::axis_along(gazer.head.turn, {0, 0, 1});
                const bfa::HeadFrame frame = bfa::head_frame(gazer.eyes[0].at, gazer.eyes[1].at, gazer.head.turn, gazer.up_axis);
                const bfa::Vec eyes = (gazer.eyes[0].at + gazer.eyes[1].at) * 0.5f, theirs = (target->eyes[0].at + target->eyes[1].at) * 0.5f;
                if (frame.ok) describe(gazer, frame);
                gazer.reaches = frame.ok && bfa::within_reach(bfa::angles_of(frame, theirs - eyes), gazer.reaches);

                bfa::GazeView view{{eyes.x, eyes.y, eyes.z}, {theirs.x, theirs.y, theirs.z}};
                bfa::GazeSettings settings;
                settings.away = bfa::GazeAwayFromHold(config.gaze_hold);
                bool speaking = gazer.line.id && time - gazer.line.started < gazer.line.seconds;
                bfa::GazeLine line{gazer.line.id, float(time - gazer.line.started), gazer.line.seconds, &gazer.line.beats};
                float point[3];
                on = gazer.reaches && bfa::GazePosition(view, gazer.director.Update(time, speaking ? &line : nullptr, view, settings), point);
                for (int eye = 0; on && eye < 2; ++eye)
                {
                    bfa::EyeCurves curves = bfa::look_at(frame, gazer.eyes[eye].at, {point[0], point[1], point[2]}, eye);
                    std::copy(curves.begin(), curves.end(), gazer.curves.begin() + 4 * eye);
                }
            }
            // While the eyes go back to the game's they keep their last direction; the next conversation starts afresh.
            gazer.weight = std::clamp(gazer.weight + (on ? step / GAZE_IN : -step / GAZE_OUT), 0.0f, 1.0f);
            if (!on && gazer.weight <= 0)
            {
                gazer.director.Reset();
                gazer.reaches = true;
            }
        }

        // Says once, in debug, how the first face's head lies: what the head's directions were worked out from.
        void describe(Gazer& gazer, const bfa::HeadFrame& frame)
        {
            if (gaze_described || !config.debug) return;
            gaze_described = true;
            const bfa::Vec eyes = (gazer.eyes[0].at + gazer.eyes[1].at) * 0.5f;
            log(L"eye contact: {} has the bones {}, {} and {}; the head bone's {} is up and its {} is forward; the eyes are {:.1f} cm "
                L"apart, {:.1f} cm in front of the head bone and {:.1f} cm above it",
                name_of(gazer), BONES[0], BONES[1], BONES[2], bfa::AXIS_NAMES[gazer.up_axis],
                bfa::AXIS_NAMES[bfa::axis_along(gazer.head.turn, frame.forward)], (gazer.eyes[1].at - gazer.eyes[0].at).length(),
                (eyes - gazer.head.at).dot(frame.forward), (eyes - gazer.head.at).dot(frame.up));
        }

        // gaze_calibrate: moves each eye curve of the first face from 0 to 1 by itself, and logs how far the eye
        // bone turns, as the head sees it. The bone is read a frame or two behind the curve; the last reading of
        // each curve, taken while it rests at 1, is exact.
        void calibrate(double time)
        {
            constexpr float REST = 0.5f, SWEEP = 2.0f, EACH = 3.0f, LOG_EVERY = 0.25f;
            if (calibration.done) return;
            Gazer* gazer = gazer_of(calibration.node);
            if (!gazer)
            {
                auto ready = std::find_if(gazers.begin(), gazers.end(), [](Gazer& each) { return each.seen && each.up_axis >= 0; });
                if (ready == gazers.end()) return;
                gazer = &*ready;
                calibration = {gazer->node, time};
                log(L"calibration: moving the eye curves of {} one by one, {:.0f} s in all", name_of(*gazer), 8 * EACH);
            }
            const bfa::HeadFrame frame = bfa::head_frame(gazer->eyes[0].at, gazer->eyes[1].at, gazer->head.turn, gazer->up_axis);
            if (!gazer->seen || !frame.ok) return;
            const float since = float(time - calibration.started);
            const int curve = int(since / EACH);
            if (curve >= 8)
            {
                calibration.done = true;
                return log(L"calibration: done. A curve at 1.00 should turn its eye by gaze.hpp's DEGREES_OUTWARD, _INWARD, _UP or _DOWN.");
            }
            const float within = since - curve * EACH, value = std::clamp((within - REST) / SWEEP, 0.0f, 1.0f);
            const Bone& eye = gazer->eyes[curve / 4];
            gazer->curves = {};
            gazer->curves[curve] = value;
            gazer->weight = 1;
            const int reading = curve * 100 + int((within - REST) / LOG_EVERY);
            if (within < REST)
                calibration.rest = bfa::eye_in_head(gazer->head.turn, eye.turn);
            else if (reading != calibration.logged)
            {
                calibration.logged = reading;
                bfa::EyeAngles turned = bfa::eye_turn(frame, gazer->head.turn, calibration.rest, eye.turn);
                log(L"calibration: {} = {:.2f}: the eye has turned {:+.1f} degrees to the character's right and {:+.1f} up",
                    wide(bfa::EYE_CURVES[curve / 4][curve % 4]), value, turned.right, turned.up);
            }
        }

        // What to do with a curve the pack does not drive: a face control fades out, unless it is a blink or the eye
        // direction.
        Use use_of_other(FName name)
        {
            auto known = other_curves.find(bits(name));
            if (known != other_curves.end()) return known->second;
            std::wstring text = name.ToString();
            bool control = text.starts_with(L"CTRL_expressions_"), tongue = text.starts_with(L"CTRL_expressions_tongue");
            bool eyes = text.starts_with(L"CTRL_expressions_eyeLook") || text.starts_with(L"CTRL_expressions_eyeBlink");
            return other_curves[bits(name)] = !control || eyes ? Use::Keep : tongue ? Use::FadeTongue : Use::Fade;
        }
    };

    Player player;

    void evaluate(void* node, void* output)
    {
        player.before_evaluate(node);
        player.game_evaluate(node, output);
    }

    const wchar_t* Player::hook(void* node)
    {
        void** table = at<void**>(node, 0);
        if (table == hooked_table + 1) return nullptr;
        if (!game_table)
        {
            if (!in_game_executable(table) || !in_game_executable(table + TABLE_SIZE) || !in_game_executable(table[EVALUATE]))
                return L"the face's input node is not the engine's own";
            std::copy(table - 1, table + TABLE_SIZE, hooked_table);
            hooked_table[1 + EVALUATE] = reinterpret_cast<void*>(&evaluate);
            game_evaluate = reinterpret_cast<Evaluate>(table[EVALUATE]);
            game_table = table;
        }
        if (table != game_table) return L"two faces have input nodes of different kinds";
        if (at<void*>(node, NODE_PROXY)) return L"the face's input node takes its pose from a proxy";
        at<void**>(node, 0) = hooked_table + 1;
        return nullptr;
    }

    // ---- The mod, as UE4SS sees it --------------------------------------------------------------------------------

    class BetterFacialAnimations : public CppUserModBase
    {
      public:
        BetterFacialAnimations()
        {
            ModName = STR("BetterFacialAnimations");
            ModVersion = STR("2.7");
            ModDescription = STR("Pre-baked Audio2Face animation on the faces of speaking characters");
            ModAuthors = STR("cyberquach");
        }

        ~BetterFacialAnimations() override
        {
            instance = nullptr;
            for (auto& [function, id] : hooks) function->UnregisterHook(id);
            if (ticking) Hook::UnregisterCallback(tick);
            player.unhook_all();
        }

        auto on_unreal_init() -> void override
        {
            player.config.read(mod_folder() / L"config.ini");
            if (!player.config.enabled) return log(L"disabled in config.ini");

            // Blueprints start and stop sounds through these; a failure in ours must never reach the game.
            hook(STR("/Script/Engine.AudioComponent:Play"), [](UObject* component) {
                player.on_play(component);
                if (player.config.debug && instance) instance->trace_dialogue();
            });
            instance = this;
            if (player.config.debug) watch_dispatch();
            for (auto stop : {STR("/Script/Engine.AudioComponent:Stop"), STR("/Script/Engine.AudioComponent:FadeOut"),
                              STR("/Script/Engine.AudioComponent:StopDelayed")})
                hook(stop, [](UObject* component) { player.on_stop(component); });
            if (player.config.gaze) try
                {
                    tick = Hook::RegisterEngineTickPreCallback(
                            [](auto&, UEngine*, float, bool) {
                                try
                                {
                                    player.on_tick();
                                }
                                catch (const std::exception& error)
                                {
                                    log(L"eye contact failed: {}", wide(error.what()));
                                }
                            },
                            {false, true, STR("BetterFacialAnimations"), STR("EyeContact")});
                    ticking = true;
                }
                catch (const std::exception& error)
                {
                    player.config.gaze = false;
                    log(L"no eye contact: UE4SS could not call the mod every frame ({}); faces still animate", wide(error.what()));
                }
            log(L"loaded (strength {:.2f}, linger {:.1f} s, mouth at rest in {:.2f} s, upper lip up to {:.2f}, eye contact {}{})",
                player.config.strength, player.config.linger, player.config.mouth_rest, player.config.upper_lip_max,
                player.config.gaze ? std::format(L"on, hold {:.2f}", player.config.gaze_hold) : L"off", player.config.debug ? L", debug" : L"");
        }

        // debug only: logs the game's dialogue functions that decide when a conversation moves on by itself (auto-skip,
        // "stop talking", waiting for input), with their arguments and results, to tell why one waits. The blueprint
        // is loaded with the first conversation, so this is tried at each voice line until it is found.
        void trace_dialogue()
        {
            if (dialogue_traced) return;
            static constexpr const wchar_t* TYPES[] = {
                    STR("/Game/Gameplay/DialogueSystem/BP_DialogueSystemComponent.BP_DialogueSystemComponent_C"),
                    STR("/Game/Characters/NPCs/Animations/BP_NPCAnimationComponent.BP_NPCAnimationComponent_C"),
                    STR("/Game/Gameplay/Exploration/ExplorationCapacities/BP_FacialAnimationComponent.BP_FacialAnimationComponent_C")};
            auto dialogue = UObjectGlobals::StaticFindObject<UClass*>(nullptr, nullptr, TYPES[0]);
            if (!dialogue) return;
            dialogue_traced = true;
            std::wstring traced;
            auto functions = std::make_unique<std::unordered_set<UFunction*>>();
            for (auto path : TYPES)
            {
                auto type = UObjectGlobals::StaticFindObject<UClass*>(nullptr, nullptr, path);
                if (!type)
                {
                    log(L"dialogue trace: {} not loaded", path);
                    continue;
                }
                for (UFunction* function : type->ForEachFunction())
                {
                    const std::wstring name = function->GetName();
                    bool wanted = false;
                    for (auto word : {L"Skip", L"Talk", L"Input", L"Next", L"Auto", L"Finish", L"Wait", L"Delay", L"Line", L"End",
                                      L"Envelope", L"Expression"})
                        wanted = wanted || name.find(word) != std::wstring::npos;
                    if (!wanted || name.find(L"Tick") != std::wstring::npos || name.starts_with(L"Update")) continue;
                    functions->insert(function);
                    traced += (traced.empty() ? L"" : L", ") + name;
                }
            }
            traced_functions.store(functions.release()); // published whole: other threads only ever read it
            log(L"dialogue trace on: {}", traced.empty() ? L"no matching functions" : traced);
        }

        // Watches every call the engine dispatches (ProcessEvent) and logs those to the traced functions, after the call,
        // with what went in and came out. Nothing of the game is patched: only calls go past.
        void watch_dispatch()
        {
            Hook::RegisterProcessEventPostCallback(
                    [](auto&, UObject* context, UFunction* function, void* parms) {
                        auto traced = instance ? instance->traced_functions.load() : nullptr;
                        if (!traced || !traced->contains(function)) return;
                        try
                        {
                            {
                                std::scoped_lock lock(instance->trace_mutex);
                                if (++instance->trace_calls[function] > 150) return;
                            }
                            std::wstring result = function->GetReturnProperty() && parms
                                    ? L" -> " + value_of(function->GetReturnProperty(),
                                                         static_cast<uint8_t*>(parms) + function->GetReturnProperty()->GetOffset_Internal())
                                    : L"";
                            std::wstring outs = values_of(function, parms, true);
                            log(L"dialogue: {}({}){}{} on {}", function->GetName(), values_of(function, parms, false), result,
                                outs.empty() ? L"" : L" out " + outs, context ? context->GetName() : L"?");
                        }
                        catch (...)
                        {
                        }
                    },
                    {false, true, STR("BetterFacialAnimations"), STR("DialogueTrace")});
        }

        static std::wstring value_of(FProperty* property, void* at)
        {
            if (auto flag = CastField<FBoolProperty>(property)) return *static_cast<uint8_t*>(at) & flag->GetFieldMask() ? L"true" : L"false";
            if (CastField<FDoubleProperty>(property)) return std::format(L"{:.3f}", *static_cast<double*>(at));
            if (CastField<FFloatProperty>(property)) return std::format(L"{:.3f}", *static_cast<float*>(at));
            if (CastField<FIntProperty>(property)) return std::format(L"{}", *static_cast<int32_t*>(at));
            if (CastField<FByteProperty>(property)) return std::format(L"{}", *static_cast<uint8_t*>(at));
            return L"..";
        }

        // The parameters going in (outputs false) or coming out (true) of a call, from the call's parameter memory.
        static std::wstring values_of(UFunction* function, void* locals, bool outputs)
        {
            std::wstring out;
            if (!locals) return out;
            for (FProperty* property : function->ForEachProperty())
            {
                if (!property->HasAnyPropertyFlags(CPF_Parm)) continue;
                if (property->HasAnyPropertyFlags(CPF_ReturnParm | CPF_OutParm) != outputs) continue;
                out += std::format(L"{}{}={}", out.empty() ? L"" : L", ", property->GetName(),
                                   value_of(property, static_cast<uint8_t*>(locals) + property->GetOffset_Internal()));
            }
            return out;
        }

      private:
        static inline BetterFacialAnimations* instance{};
        bool dialogue_traced{};
        std::atomic<const std::unordered_set<UFunction*>*> traced_functions{}; // set once; never freed while the game runs
        std::mutex trace_mutex;
        std::unordered_map<UFunction*, int> trace_calls;
        std::vector<std::pair<UFunction*, CallbackId>> hooks;
        Hook::GlobalCallbackId tick{};
        bool ticking{};

        void hook(const wchar_t* name, void (*action)(UObject*))
        {
            auto function = UObjectGlobals::StaticFindObject<UFunction*>(nullptr, nullptr, name);
            if (!function) return log(L"{} not found", name);
            auto id = function->RegisterPreHook([action, name](UnrealScriptFunctionCallableContext& context, void*) {
                try
                {
                    if (context.Context) action(context.Context);
                }
                catch (const std::exception& error)
                {
                    log(L"{} failed: {}", name, wide(error.what()));
                }
            });
            hooks.emplace_back(function, id);
        }
    };
}

extern "C" __declspec(dllexport) RC::CppUserModBase* start_mod()
{
    return new BetterFacialAnimations();
}

extern "C" __declspec(dllexport) void uninstall_mod(RC::CppUserModBase* mod)
{
    delete mod;
}
