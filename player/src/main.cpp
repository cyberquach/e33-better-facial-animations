// Better Facial Animations - Expedition 33
//
// When a voice line starts, plays that line's pre-baked face animation on the speaker's MetaHuman face in place of
// the game's own dialogue face. See README.md for what the mod does, and pack.hpp for the data.
//
// How it reaches the face
//   A MetaHuman face is posed by "RigLogic", which reads about 270 numbers named CTRL_expressions_* (jaw open,
//   left brow up, ...). The game computes them in the face's animation blueprint, then hands them to a second,
//   "post-process" blueprint whose first node (a FAnimNode_LinkedInputPose) just passes them on to RigLogic.
//   The mod steps in at that hand-over: each time the node runs, it first rewrites the numbers the node was given
//   (curves.hpp).
//     - curves the baked line drives: blended from the game's value to the baked value
//     - blinks:                       the larger of the game's and the baked value (the bake does not blink)
//     - anything that is not a CTRL_expressions_* curve: left alone
//     - eye direction: left alone by the line; see "Eye contact"
//     - every other CTRL_expressions_* curve: faded out, so the game's talking loop does not add on top
//     - the tongue (CTRL_expressions_tongue*): as above if the line was baked with tongue motion; if it was
//       not, the game's own tongue animation is left alone
//
// Which language
//   A sound's path is the same whichever language the game's voices are set to: the game loads the French file in
//   place of the English one. So the mod asks the engine which culture the game's voices are in, and takes the line
//   from that language's pack (data/<language>.bfa), or from the English one if the line is not voiced in it. A
//   sound loaded before the player changed the voice language is still in the old one: the sound's length tells,
//   and its line is then taken from the pack of the language it is as long in (pack.hpp, spoken_line).
//
// A line over time
//   A line is played to its end, its last frame (the face at rest in the emotion of the line) is held for the
//   "linger" setting, and then the game's face comes back. The mouth shuts as soon as the speech is over, keeping its smile or frown
//   ("mouth_rest"). timeline.hpp has that part.
//   The game's animators give some lines a pose of their own, also lines with no voice ("…"). When the game puts
//   such a pose on a face whose line has finished speaking, the hold ends there and the face is the game's again
//   (yield_to_expression; the eyes' tick does it, so it needs "gaze" on).
//
// Eye contact
//   Those in a conversation look at each other: the speaker at whoever spoke before (else at the player's
//   character), the others at the speaker. A speaker's eyes leave the listener now and then, at the line's pauses
//   and changes of emotion (gaze_director.hpp decides when and where to). Once a frame, on the game's main thread,
//   the mod reads where everyone's eyes are and works out the eye curves (gaze.hpp); the rewrite above then blends
//   them in over the game's own eye direction. A while after the last line, the game's eyes come back.
//   Nobody looks into the camera: a look away goes to the other side of the listener from it, and with the camera
//   right beside the listener's head the eyes rest a little to the head's other side.
//   Where the game's dialogue gives a line a direction for the eyes of its own (look down, to a side, around: the
//   face's EyesLook), that goes first: eye contact is blended out for as long as the game holds it.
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

#include <DynamicOutput/DynamicOutput.hpp>
#include <Mod/CppUserModBase.hpp>
#include <Unreal/AActor.hpp>
#include <Unreal/CoreUObject/UObject/Class.hpp>
#include <Unreal/CoreUObject/UObject/UnrealType.hpp>
#include <Unreal/FMemory.hpp>
#include <Unreal/FString.hpp>
#include <Unreal/FWeakObjectPtr.hpp>
#include <Unreal/Hooks/Hooks.hpp>
#include <Unreal/NameTypes.hpp>
#include <Unreal/UObject.hpp>
#include <Unreal/UObjectGlobals.hpp>

#include "config.hpp"
#include "curves.hpp"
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

    // The node's curves are a bfa::Curves (curves.hpp), whose elements hold an FName as its 8 bytes.
    static_assert(sizeof(FName) == 8);

    // FAnimNode_LinkedInputPose. The first three offsets are checked against the game's own description of the
    // struct; the curve and proxy offsets come from the engine source and are checked by their contents.
    constexpr int NODE_SIZE = 0xB8;
    constexpr int NODE_NAME = 0x10, NODE_GRAPH = 0x18, NODE_INPUT_POSE = 0x20;
    constexpr int NODE_CURVES = 0x48; // CachedInputCurve (a bfa::Curves): what the node passes on when it has no proxy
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

    // Between the engine's text and the mod's: both only ever hold ASCII names here.
    std::wstring wide(std::string_view text)
    {
        return std::wstring(text.begin(), text.end());
    }

    std::string narrow(std::wstring_view text)
    {
        std::string out;
        for (wchar_t c : text) out += c < 128 ? char(c) : '?';
        return out;
    }

    std::string narrow(const FString& text)
    {
        std::string out;
        for (int i = 0; i < text.Len(); ++i) out += (*text)[i] < 128 ? char((*text)[i]) : '?';
        return out;
    }

    uint64_t bits(FName name)
    {
        uint64_t value;
        std::memcpy(&value, &name, sizeof(value));
        return value;
    }

    void* engine_realloc(void* memory, size_t bytes)
    {
        return FMemory::Realloc(memory, bytes);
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

    // ---- The player -----------------------------------------------------------------------------------------------

    // One language's baked lines, with its curve names as the engine knows them.
    struct Voice
    {
        std::unique_ptr<bfa::Pack> pack;
        bfa::BakedCurves curves;
    };

    using bfa::Curves;
    using bfa::Use;
    using GazeCurves = bfa::EyeValues; // bfa::EYE_CURVES: the left eye's four, then the right eye's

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
        FWeakObjectPtr animation;   // the face's own animation instance (not the post-process one), and ...
        FByteProperty* eyes_look{}; // ... its EyesLook, if it has one: the direction the game gives the eyes
        uint8_t authored{};         // that direction now (bfa::authored_look); 0: none, the eyes are the mod's
        FWeakObjectPtr expression_from;    // the actor's component that keeps the expression the game gives it ...
        FByteProperty* expression_value{}; // ... in its FacialExpression (0: neutral); null if it has none such
        bool expression_checked{};
        uint8_t expression{};              // that expression now
        bool past_camera{};         // its eyes rest beside the one it looks at, whose head the camera is next to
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
    constexpr const wchar_t* BONES[3] = {L"FACIAL_L_Eye", L"FACIAL_R_Eye", L"head"};

    class Player
    {
      public:
        bfa::Config config;

        // Called by the game on its main thread when any sound component starts playing.
        void on_play(UObject* component)
        {
            if (report_failure()) return;
            auto sound = component->GetValuePtrByPropertyNameInChain<UObject*>(STR("Sound"));
            if (!sound || !*sound) return;

            const auto sounded = bfa::voice_line(narrow((*sound)->GetPathName()));
            if (!sounded) return;
            const std::wstring path = wide(sounded->key);

            // The language of the line: the one the sound's path names, else the one the game's voices are in.
            const bool named = !sounded->language.empty();
            const std::vector<std::string> languages = named ? std::vector<std::string>{sounded->language} : bfa::voice_languages(voice_culture());
            const float sound_seconds = seconds_of(*sound);
            auto [language, line, by_length] =
                    bfa::spoken_line(languages, named ? std::vector<std::string>{} : installed_languages(), sounded->key, sound_seconds,
                                     [&](const std::string& each) {
                                         Voice* its = voice_for(each);
                                         return its ? its->pack.get() : nullptr;
                                     });
            if (!line) return debug(L"{}: vanilla (not baked for '{}')", path, wide(languages.front()));
            Voice* voice = voice_for(language);
            if (by_length)
                debug(L"{}: the sound is {:.2f} s long, as the line is in '{}' and not in '{}': it was loaded before the voice language changed",
                      path, sound_seconds, wide(language), wide(languages.front()));
            std::wstring problem;
            FoundFace found;
            AActor* speaker = owner_of(component);
            if (!speaker || !find_face(speaker, found, problem)) return debug(L"{}: vanilla ({})", path, speaker ? problem : L"the sound has no owning actor");
            debug(L"{}: playing '{}', {:.2f} s speech, {:.2f} s in all, {}, on {}", path, wide(language), line->speech_seconds,
                  line->seconds, line->tongue ? L"with tongue" : L"the game's tongue", found.mesh->GetName());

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
            find_listeners(time);
            camera_seen = read_camera(camera);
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
            if (!bfa::plausible(curves)) return void(failure = L"the face's curves are not where this mod expects them");
            if (line)
            {
                const bfa::Timeline& timeline = face->timeline;
                const bfa::LinePose pose{timeline.values.data(), config.strength, timeline.weight, timeline.weight * timeline.tongue};
                bfa::rewrite(curves, face->voice->curves, pose, face->found, [this](uint64_t name) { return use_of_other(name); }, engine_realloc);
            }
            if (face->gaze_weight > 0) bfa::rewrite_eyes(curves, eye_names, face->gaze, face->gaze_weight, engine_realloc);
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
        // Guards faces and other_curves: lines start on the main thread, faces run on animation threads. Held for
        // short stretches only, and never across a call that runs the game's script (ProcessEvent): under it the
        // mod asks the engine for no more than a weak pointer's object, a name's text and memory.
        std::mutex mutex;
        std::vector<Face> faces;
        std::unordered_map<uint64_t, Use> other_curves; // curves that are in no pack: Keep or Fade
        std::map<std::string, std::unique_ptr<Voice>> voices; // by language; null = no pack for it
        std::atomic<const wchar_t*> failure{};          // set once, on any thread; the mod then does nothing
        bool failure_reported{};
        bool layout_checked{};
        void** game_table{};                 // the node's own table of virtual functions
        void* hooked_table[TABLE_SIZE + 1]{}; // a copy with Evaluate replaced; [0] is the entry before the table

        // The language of the game's voices; the main thread's alone.
        bool culture_checked{};
        UFunction* group_culture{};  // KismetInternationalizationLibrary:GetCurrentAssetGroupCulture; null: cannot be asked
        UObject* internationalization{};
        FName audio_group{};         // the game's asset group for voices; none: the game's language as a whole is asked for
        int audio_group_tries = 5;   // times left to look for it
        std::string culture;         // as last heard from the engine
        bool culture_heard{};
        std::vector<std::string> installed; // the languages there is a pack for
        bool installed_listed{};

        // Eye contact; the main thread's alone, but for eye_names, which do not change once any face has gaze.
        std::vector<Gazer> gazers;
        bool gaze_off{};       // eye contact could not be set up
        bool gaze_checked{}, gaze_described{}, bones_reported{};
        double listeners_sought_at = -1e9;
        FObjectProperty* face_animation{}; // a mesh's AnimScriptInstance; null if this game has none such
        UFunction* get_camera_manager{}; // null: the camera cannot be found here, and the eyes go as if there were none
        UFunction* camera_location{};
        bfa::Vec camera;      // where the game's camera is this frame ...
        bool camera_seen{};   // ... if that could be read
        bool camera_reported{};
        bool face_animation_checked{};
        double ticked_at{};
        uint64_t lines_started{};
        FName bone_names[3];
        bfa::EyeNames eye_names{};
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

        // The culture the game's voices are in now, as the engine names it ("en", "fr-FR"); "" if it cannot be asked.
        // The game keeps its voices in an "asset group" of their own, apart from the language of its text.
        std::string voice_culture()
        {
            // The mod passes these functions their arguments as plain memory: that must be laid out as they expect.
            auto returns = [](UFunction* function, int offset, int size) {
                FProperty* result = function ? function->GetReturnProperty() : nullptr;
                return result && result->GetOffset_Internal() == offset && result->GetSize() == size;
            };
            if (!culture_checked)
            {
                culture_checked = true;
                group_culture = UObjectGlobals::StaticFindObject<UFunction*>(
                        nullptr, nullptr, STR("/Script/Engine.KismetInternationalizationLibrary:GetCurrentAssetGroupCulture"));
                internationalization = UObjectGlobals::StaticFindObject<UObject*>(nullptr, nullptr, STR("/Script/Engine.Default__KismetInternationalizationLibrary"));
                if (!returns(group_culture, sizeof(FName), sizeof(FString)) || !internationalization)
                {
                    group_culture = nullptr;
                    log(L"the game cannot be asked which language its voices are in: faces follow the English lines");
                }
            }
            if (!group_culture) return {};

            // Which asset group the voices are, the game's localization subsystem says, once the game has one.
            if (audio_group == FName() && audio_group_tries > 0)
            {
                --audio_group_tries;
                UObject* localization = UObjectGlobals::FindFirstOf(STR("SF_LocalizationGISubsystem"));
                UFunction* group_name = localization ? localization->GetFunctionByNameInChain(STR("GetAudioAssetGroupName")) : nullptr;
                if (returns(group_name, 0, sizeof(FName)))
                {
                    localization->ProcessEvent(group_name, &audio_group);
                    debug(L"the game's voices are the asset group '{}'", audio_group.ToString());
                }
                else if (!audio_group_tries)
                    log(L"the game does not say which asset group its voices are: taking the game's language for theirs");
            }

            struct
            {
                FName group;
                FString culture;
            } call{audio_group, {}};
            internationalization->ProcessEvent(group_culture, &call);
            std::string heard = narrow(call.culture);
            if (heard != culture || !culture_heard) log(L"the game's voices are in '{}'", wide(heard));
            culture_heard = true;
            return culture = heard;
        }

        // The languages there is a pack for in the mod's data folder.
        const std::vector<std::string>& installed_languages()
        {
            if (installed_listed) return installed;
            installed_listed = true;
            std::error_code error;
            for (std::filesystem::directory_iterator file(mod_folder() / L"data", error), end; !error && file != end; file.increment(error))
                if (file->path().extension() == L".bfa") installed.push_back(narrow(file->path().stem().wstring()));
            std::sort(installed.begin(), installed.end());
            return installed;
        }

        // The sound's length in seconds as the game has it; 0 if it does not say.
        float seconds_of(UObject* sound)
        {
            auto duration = CastField<FFloatProperty>(sound->GetPropertyByNameInChain(STR("Duration")));
            const float seconds = duration ? *duration->ContainerPtrToValuePtr<float>(sound) : 0;
            return std::isfinite(seconds) && seconds > 0 ? seconds : 0;
        }

        // The language's pack, opened the first time a line may be in that language; null if there is none.
        Voice* voice_for(const std::string& language)
        {
            auto known = voices.find(language);
            if (known != voices.end()) return known->second.get();
            auto path = mod_folder() / L"data" / (wide(language) + L".bfa");
            auto voice = std::make_unique<Voice>();
            voice->pack = bfa::Pack::open(path);
            if (!voice->pack)
            {
                // Only English must be there: any other language is one more place to look for a line.
                if (language == "en") log(L"no animation data for the English voices ({})", path.wstring());
                return voices.emplace(language, nullptr).first->second.get();
            }
            for (auto& curve : voice->pack->curves) voice->curves.add(curve, bits(FName(wide(curve).c_str(), FNAME_Add)));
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
            // The camera is only for keeping the eyes off it: without it there is eye contact all the same.
            get_camera_manager = function(STR("/Script/Engine.GameplayStatics:GetPlayerCameraManager"));
            camera_location = function(STR("/Script/Engine.PlayerCameraManager:GetCameraLocation"));
            if (!returns(get_camera_manager, 0x10, sizeof(void*)) || !returns(camera_location, 0, sizeof(double[3])))
            {
                get_camera_manager = nullptr;
                log(L"eye contact: the game's camera cannot be found here, so eyes may at times look into it");
            }
            for (int i = 0; i < 3; ++i) bone_names[i] = FName(BONES[i], FNAME_Add);
            for (int i = 0; i < 8; ++i) eye_names[i] = bits(FName(wide(bfa::EYE_CURVES[i / 4][i % 4]).c_str(), FNAME_Add));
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

        // Where the game's camera is now: the view the player sees, whichever camera the game shows it through.
        bool read_camera(bfa::Vec& out)
        {
            if (!get_camera_manager) return false;
            UObject* someone{};
            for (auto& gazer : gazers)
                if ((someone = gazer.actor.Get())) break;
            if (!someone) return false;
            struct
            {
                UObject* world_of;
                int32_t player{};
                UObject* manager{};
            } find{someone};
            statics->ProcessEvent(get_camera_manager, &find);
            if (!find.manager) return false;
            double at[3]{};
            find.manager->ProcessEvent(camera_location, at);
            out = {float(at[0]), float(at[1]), float(at[2])};
            if (!out.finite()) return false;
            if (!camera_reported) debug(L"eye contact: the camera is at {:.0f} {:.0f} {:.0f}; nobody looks into it", out.x, out.y, out.z);
            camera_reported = true;
            return true;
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

        // The player's character, made one whose eyes can be aimed and looked at if its face is there. Adds to
        // gazers: pointers into it are void after this.
        AActor* add_players_gazer(AActor* someone)
        {
            struct
            {
                UObject* world_of;
                int32_t player{};
                AActor* pawn{};
            } call{someone};
            statics->ProcessEvent(get_player_pawn, &call);
            FoundFace pawn_face;
            std::wstring problem;
            if (call.pawn && call.pawn != someone && find_face(call.pawn, pawn_face, problem))
            {
                add_gazer(call.pawn, pawn_face);
                std::scoped_lock lock(mutex);
                face_for(pawn_face);
            }
            return call.pawn;
        }

        // A speaker that found nobody to look at when its line started looks at the player's character as soon as
        // that has a face: the game can have it ready a moment after the first line of a conversation starts.
        void find_listeners(double time)
        {
            if (time < listeners_sought_at + 0.25) return;
            listeners_sought_at = time;
            for (size_t i = 0; i < gazers.size(); ++i)
            {
                if (gazers[i].target || !gazers[i].line.id || time > gazers[i].spoke_until) continue;
                AActor* speaker = static_cast<AActor*>(gazers[i].actor.Get());
                if (!speaker) continue;
                AActor* pawn = add_players_gazer(speaker);
                for (auto& other : gazers)
                {
                    if (!pawn || other.actor.Get() != pawn || pawn == speaker) continue;
                    gazers[i].target = other.node;
                    other.target = gazers[i].node;
                    other.engaged_until = std::max(other.engaged_until, gazers[i].engaged_until);
                    debug(L"eye contact: {} looks at {}, who was not there when the line started", name_of(gazers[i]), name_of(other));
                }
            }
        }

        // A line starts: the speaker looks at whoever spoke last, or at the player's character; they and everyone
        // else who spoke a moment ago look at the speaker. Someone who was not in the conversation until now
        // starts one, with the player's character: whoever spoke last is then someone the player talked to before
        // (at camp, the last one of the party), and not who this line is for.
        void join_conversation(AActor* speaker, const FoundFace& face, const bfa::Line& line, double time)
        {
            if (!gaze_ready()) return;
            const bool joined = std::any_of(gazers.begin(), gazers.end(),
                                            [&](Gazer& each) { return each.actor.Get() == speaker && time < each.engaged_until; });
            add_gazer(speaker, face);
            AActor* pawn = add_players_gazer(speaker);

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
            if (!partner || (!joined && players)) partner = players;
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

        // The direction the game itself gives this face's eyes now (E_Facial_LookAt; 0: none). The dialogue sets it
        // for a line and takes it back after; the face's animation blueprint keeps it in a variable, EyesLook.
        uint8_t read_authored(Gazer& gazer)
        {
            UObject* mesh = gazer.mesh.Get();
            if (!mesh) return 0;
            if (!face_animation_checked)
            {
                face_animation_checked = true;
                face_animation = CastField<FObjectProperty>(mesh->GetPropertyByNameInChain(STR("AnimScriptInstance")));
                if (!face_animation) log(L"eye contact: a face's animation cannot be read here, so a look the game gives a line is not known");
            }
            UObject* animation = face_animation ? *face_animation->ContainerPtrToValuePtr<UObject*>(mesh) : nullptr;
            if (!animation) return 0;
            if (gazer.animation.Get() != animation)
            {
                gazer.animation = animation;
                gazer.eyes_look = CastField<FByteProperty>(animation->GetPropertyByNameInChain(STR("EyesLook")));
                debug(L"eye contact: the face of {} is run by {}, which {}", name_of(gazer), animation->GetClassPrivate()->GetName(),
                      gazer.eyes_look ? L"has EyesLook: a look the game gives a line goes before eye contact" : L"has no EyesLook: the game gives its eyes no direction");
            }
            return gazer.eyes_look ? *gazer.eyes_look->ContainerPtrToValuePtr<uint8_t>(animation) : uint8_t{};
        }

        // The expression the game itself gives this face now (0: neutral, or not known). The dialogue sets it for a
        // line, voiced or not, through the actor's animation component (SetFacialExpression), which keeps it in
        // FacialExpression.
        uint8_t read_expression(Gazer& gazer)
        {
            UObject* actor = gazer.actor.Get();
            if (!actor) return 0;
            if (!gazer.expression_checked)
            {
                gazer.expression_checked = true;
                for (FProperty* property : actor->GetClassPrivate()->ForEachPropertyInChain())
                {
                    auto object = CastField<FObjectProperty>(property);
                    UObject* component = object ? *object->ContainerPtrToValuePtr<UObject*>(actor) : nullptr;
                    if (!component || component->GetClassPrivate()->GetName().find(STR("AnimationComponent")) == std::wstring::npos) continue;
                    auto value = CastField<FByteProperty>(component->GetPropertyByNameInChain(STR("FacialExpression")));
                    if (!value) continue;
                    gazer.expression_from = component;
                    gazer.expression_value = value;
                    break;
                }
                debug(L"expression: {} {}", name_of(gazer),
                      gazer.expression_value ? std::format(L"keeps the game's expression in its {}: a pose the game gives a line with no voice is shown at once",
                                                           gazer.expression_from.Get()->GetClassPrivate()->GetName())
                                             : std::wstring(L"has no animation component with a FacialExpression: the game's poses wait for the linger"));
            }
            UObject* component = gazer.expression_value ? gazer.expression_from.Get() : nullptr;
            return component ? *gazer.expression_value->ContainerPtrToValuePtr<uint8_t>(component) : uint8_t{};
        }

        // A pose the game's animators give a face goes before a line that has finished speaking: the face stops
        // holding the line's last expression and returns to the game's. (During the speech the pose is that line's
        // own, and the baked line stands in for it.)
        void yield_to_expression(Gazer& gazer, double time)
        {
            const uint8_t expression = read_expression(gazer);
            if (expression == gazer.expression) return;
            gazer.expression = expression;
            if (!expression) return;
            bool gave_way = false;
            {
                std::scoped_lock lock(mutex);
                for (auto& face : faces)
                    if (face.node == gazer.node) gave_way = face.timeline.give_way(time);
            }
            if (gave_way) debug(L"expression: the game gives {} a pose of its own (FacialExpression {}) after the line: the face is the game's again", name_of(gazer), expression);
        }

        // Where this one's eyes go now, and how much of that shows.
        void aim(Gazer& gazer, double time, float step)
        {
            yield_to_expression(gazer, time);
            Gazer* target = gazer_of(gazer.target);
            bool on = time < gazer.engaged_until && gazer.seen && target && target->seen && target->actor.Get() != gazer.actor.Get();
            // A look the game gives the line goes first: the eyes are the game's until it takes the look back.
            const uint8_t authored = read_authored(gazer);
            if (authored != gazer.authored && time < gazer.engaged_until)
            {
                if (authored)
                    debug(L"eye contact: {} looks {}, as the game has it for this line (EyesLook {})", name_of(gazer), bfa::authored_look(authored), authored);
                else
                    debug(L"eye contact: the game's look for {} is over", name_of(gazer));
            }
            gazer.authored = authored;
            on = on && !authored;
            if (on)
            {
                if (gazer.up_axis < 0) gazer.up_axis = bfa::axis_along(gazer.head.turn, {0, 0, 1});
                const bfa::HeadFrame frame = bfa::head_frame(gazer.eyes[0].at, gazer.eyes[1].at, gazer.head.turn, gazer.up_axis);
                const bfa::Vec eyes = (gazer.eyes[0].at + gazer.eyes[1].at) * 0.5f, theirs = (target->eyes[0].at + target->eyes[1].at) * 0.5f;
                if (frame.ok) describe(gazer, frame);
                gazer.reaches = frame.ok && bfa::within_reach(bfa::angles_of(frame, theirs - eyes), gazer.reaches);

                bfa::GazeView view{{eyes.x, eyes.y, eyes.z}, {theirs.x, theirs.y, theirs.z}, {camera.x, camera.y, camera.z}, camera_seen};
                bfa::GazeSettings settings;
                settings.away = bfa::GazeAwayFromHold(config.gaze_hold);
                bool speaking = gazer.line.id && time - gazer.line.started < gazer.line.seconds;
                bfa::GazeLine line{gazer.line.id, float(time - gazer.line.started), gazer.line.seconds, &gazer.line.beats};
                float point[3];
                const bfa::GazeAim to = gazer.director.Update(time, speaking ? &line : nullptr, view, settings);
                on = gazer.reaches && bfa::GazePosition(view, to, point);
                if (on && to.past_camera && !gazer.past_camera)
                    debug(L"eye contact: the camera is beside the head {} looks at: its eyes rest a little to the other side", name_of(gazer));
                if (on && !to.past_camera && gazer.past_camera) debug(L"eye contact: the camera is clear of where {} looks", name_of(gazer));
                if (on) gazer.past_camera = to.past_camera;
                for (int eye = 0; on && eye < 2; ++eye)
                {
                    bfa::EyeCurves curves = bfa::look_at(frame, gazer.eyes[eye].at, {point[0], point[1], point[2]}, eye);
                    std::copy(curves.begin(), curves.end(), gazer.curves.begin() + 4 * eye);
                }
            }
            // While the eyes go back to the game's they keep their last direction; the next conversation starts afresh.
            gazer.weight = bfa::gaze_weight(gazer.weight, on, authored != 0, step);
            if (!on && gazer.weight <= 0)
            {
                gazer.director.Reset();
                gazer.reaches = true;
                gazer.past_camera = false;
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

        // What to do with a curve the pack does not drive; its name is looked up once. Call with the mutex held.
        Use use_of_other(uint64_t name)
        {
            auto known = other_curves.find(name);
            if (known != other_curves.end()) return known->second;
            FName engine_name;
            std::memcpy(&engine_name, &name, sizeof(name));
            return other_curves[name] = bfa::use_of(narrow(engine_name.ToString()), false);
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
            ModVersion = STR("4.2");
            ModDescription = STR("Pre-baked Audio2Face animation on the faces of speaking characters");
            ModAuthors = STR("cyberquach");
        }

        ~BetterFacialAnimations() override
        {
            for (auto& [function, id] : hooks) function->UnregisterHook(id);
            if (ticking) Hook::UnregisterCallback(tick);
            player.unhook_all();
        }

        auto on_unreal_init() -> void override
        {
            for (auto& row : player.config.read(mod_folder() / L"config.ini")) log(L"config.ini: not understood, left as it was: {}", wide(row));
            if (!player.config.enabled) return log(L"disabled in config.ini");

            // Blueprints start and stop sounds through these; a failure in ours must never reach the game.
            hook(STR("/Script/Engine.AudioComponent:Play"), [](UObject* component) { player.on_play(component); });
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

      private:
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
