// Reads a language pack (data/<lang>.bfa) written by pipeline/pack.py. The format is described at the top of pack.py.
//
// A pack holds, per voice line, the ARKit channels of the baked face as keys to interpolate between and the
// line's gaze beats, and one table that turns channel values into the CTRL_expressions_* curves a MetaHuman face
// reads.
#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <istream>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

#include "gaze_director.hpp"

namespace bfa
{
    constexpr std::string_view TONGUE = "CTRL_expressions_tongue"; // how the tongue's curves are named
    constexpr float BEAT_TICKS = 100;                              // beat times are stored in these parts of a second

    // Which line a sound is: the line's key in a pack, and the voice language if the sound's path says it.
    struct VoiceLine
    {
        std::string language; // "": the language the game's voices are set to (see voice_languages)
        std::string key;
    };

    // From the sound's path in the game: "/Game/Audio/.../VO_X.VO_X" -> "audio/.../vo_x". Nothing for a sound that
    // is not a voice line.
    // The path does not say which language is heard: with its voices set to French the game loads the file under
    // L10N/fr-FR in place of the English one, and the sound keeps the English path. Only a sound that was asked for
    // by its own path, "/Game/L10N/fr-FR/Audio/...", names its language.
    inline std::optional<VoiceLine> voice_line(std::string_view path)
    {
        if (!path.starts_with("/Game/")) return {};
        path.remove_prefix(6);
        path = path.substr(0, path.rfind('.'));
        VoiceLine line;
        if (path.starts_with("L10N/"))
        {
            const auto slash = path.find('/', 5);
            if (slash == path.npos) return {};
            line.language = path.substr(5, slash - 5);
            path.remove_prefix(slash + 1);
        }
        for (char c : path) line.key += c >= 'A' && c <= 'Z' ? char(c + ('a' - 'A')) : c;
        const auto name = line.key.rfind('/');
        if (name == line.key.npos || !std::string_view(line.key).substr(name).starts_with("/vo_")) return {};
        return line;
    }

    // The packs a line may be in while the game's voices are in this culture, in the order the game looks for the
    // sound: "fr-FR" -> "fr-FR", "fr", "en". The game takes the file under L10N/<culture>, else under the culture
    // without its region, else the English one, which is every line not voiced in that language. "" (the culture
    // is not known) -> "en".
    inline std::vector<std::string> voice_languages(std::string_view culture)
    {
        std::vector<std::string> languages;
        while (!culture.empty())
        {
            languages.emplace_back(culture);
            const auto region = culture.rfind('-');
            culture = culture.substr(0, region == culture.npos ? 0 : region);
        }
        if (std::find(languages.begin(), languages.end(), "en") == languages.end()) languages.emplace_back("en");
        return languages;
    }

    // A sound and its line are this near in length, in seconds: the pack stores a length in frames, and the game's
    // own figure for a sound is at times some hundredths off the audio.
    constexpr float SAME_LENGTH = 0.05f;

    struct Channel
    {
        int number{};
        std::vector<uint16_t> frames; // rising, no two the same
        std::vector<uint8_t> values;  // 0-255 = 0.0-1.0, one per frame

        float at(float frame) const
        {
            auto next = std::upper_bound(frames.begin(), frames.end(), frame);
            if (next == frames.begin()) return values.front() / 255.0f;
            if (next == frames.end()) return values.back() / 255.0f;
            auto i = next - frames.begin();
            float before = values[i - 1] / 255.0f, after = values[i] / 255.0f;
            return before + (after - before) * (frame - frames[i - 1]) / float(frames[i] - frames[i - 1]);
        }
    };

    struct Line
    {
        float seconds{};        // all of it: the speech, then a tail in which the face settles
        float speech_seconds{}; // where the speech ends
        bool tongue{};          // some channel moves the tongue; a line without leaves the tongue to the game
        std::vector<Channel> channels;
        std::vector<GazeBeat> beats; // moments the speaker's eyes may leave the listener, in order
    };

    class Pack
    {
      public:
        std::vector<std::string> curves; // names of the curves sample() fills, in its order

        // Null when the file is missing or is not a pack. A damaged pack is no pack: every size and number in the
        // header is checked against the file, and each line again when it is read.
        static std::unique_ptr<Pack> open(const std::filesystem::path& path)
        {
            return open(std::make_unique<std::ifstream>(path, std::ios::binary));
        }

        // The same from any stream that can seek (the tests read packs from memory).
        static std::unique_ptr<Pack> open(std::unique_ptr<std::istream> stream)
        {
            auto pack = std::unique_ptr<Pack>(new Pack);
            pack->file = std::move(stream);
            return *pack->file && pack->read_header() ? std::move(pack) : nullptr;
        }

        size_t lines() const { return index.size(); }

        // The line stored under this key, or null. A key is the sound's path under Content, lower case.
        std::unique_ptr<Line> line(const std::string& key)
        {
            auto found = index.find(key);
            if (found == index.end()) return nullptr;
            std::vector<uint8_t> block(found->second.size);
            file->clear();
            file->seekg(data_start + found->second.offset);
            if (!file->read(reinterpret_cast<char*>(block.data()), block.size())) return nullptr;

            Reader in{block.data(), block.data() + block.size()};
            auto line = std::make_unique<Line>();
            line->seconds = in.u16() / float(frames_per_second);
            line->speech_seconds = in.u16() / float(frames_per_second);
            line->channels.resize(in.u8());
            for (auto& channel : line->channels)
            {
                channel.number = in.u8();
                size_t keys = in.u16();
                if (channel.number >= int(table.size()) || keys == 0 || !in.has(3 * keys)) return nullptr;
                line->tongue = line->tongue || moves_tongue[channel.number];
                for (size_t i = 0; i < keys; ++i)
                {
                    const uint16_t frame = in.u16();
                    if (i && frame <= channel.frames.back()) return nullptr; // at() divides by the step between keys
                    channel.frames.push_back(frame);
                    channel.values.push_back(in.u8());
                }
            }
            line->beats.resize(in.u8());
            for (auto& beat : line->beats)
            {
                beat.time = in.u16() / BEAT_TICKS;
                beat.resume = in.u16() / BEAT_TICKS;
                beat.phrase_end = in.u16() / BEAT_TICKS;
                const uint8_t kind = in.u8();
                if (kind > kGazeTurn) return nullptr;
                beat.kind = GazeBeatKind(kind);
                for (float& mood : beat.moods) mood = in.u8() / 255.0f;
            }
            return in.ok ? std::move(line) : nullptr;
        }

        // The line's curve values at a time from its start; out has one float per name in curves.
        void sample(const Line& line, float seconds, float* out) const
        {
            std::fill(out, out + curves.size(), 0.0f);
            float frame = std::clamp(seconds, 0.0f, line.seconds) * frames_per_second;
            for (auto& channel : line.channels)
            {
                float value = channel.at(frame);
                for (auto& [curve, weight] : table[channel.number]) out[curve] += weight * value;
            }
        }

      private:
        struct Reader
        {
            const uint8_t* at;
            const uint8_t* end;
            bool ok = true;

            bool has(size_t bytes)
            {
                if (size_t(end - at) < bytes) ok = false;
                return ok;
            }
            template <typename T> T number()
            {
                T value{};
                if (has(sizeof(T)))
                {
                    std::memcpy(&value, at, sizeof(T));
                    at += sizeof(T);
                }
                return value;
            }
            uint8_t u8() { return number<uint8_t>(); }
            uint16_t u16() { return number<uint16_t>(); }
            uint32_t u32() { return number<uint32_t>(); }
            std::string text(size_t size)
            {
                if (!has(size)) return {};
                at += size;
                return std::string(reinterpret_cast<const char*>(at - size), size);
            }
        };
        struct Block
        {
            uint32_t offset, size;
        };

        std::unique_ptr<std::istream> file;
        int frames_per_second{};
        std::vector<std::vector<std::pair<uint16_t, float>>> table; // per channel: (curve, weight)
        std::vector<bool> moves_tongue;                             // per channel
        std::unordered_map<std::string, Block> index;
        std::streamoff data_start{};

        bool read_header()
        {
            file->seekg(0, std::ios::end);
            const uint64_t file_size = uint64_t(std::max<std::streamoff>(file->tellg(), 0));
            file->seekg(0);
            uint8_t fixed[18];
            if (!file->read(reinterpret_cast<char*>(fixed), sizeof(fixed)) || std::memcmp(fixed, "BFA4", 4) != 0) return false;
            Reader head{fixed + 4, fixed + sizeof(fixed)};
            frames_per_second = head.u16();
            size_t channel_count = head.u16(), curve_count = head.u16(), line_count = head.u32(), index_size = head.u32();

            // Channel names, curve names and the table are small; read generously, then the index after them, but
            // never more than the file holds: a damaged size must not have the game allocate gigabytes.
            if (index_size > file_size) return false;
            std::vector<uint8_t> bytes(std::min<uint64_t>(64 * 1024 + index_size, file_size - sizeof(fixed)));
            file->read(reinterpret_cast<char*>(bytes.data()), bytes.size());
            Reader in{bytes.data(), bytes.data() + file->gcount()};
            for (size_t i = 0; i < channel_count; ++i) in.text(in.u8()); // ARKit pose names, for people
            for (size_t i = 0; i < curve_count; ++i) curves.push_back(in.text(in.u8()));
            table.resize(channel_count);
            for (auto& entries : table)
            {
                entries.resize(in.u8());
                for (auto& [curve, weight] : entries)
                {
                    curve = in.u16();
                    weight = in.number<float>();
                    if (curve >= curve_count || !std::isfinite(weight)) return false;
                }
                moves_tongue.push_back(std::any_of(entries.begin(), entries.end(),
                                                   [&](auto& entry) { return curves[entry.first].starts_with(TONGUE); }));
            }
            const uint8_t* index_end = in.at + index_size;
            if (!in.has(index_size)) return false;
            data_start = std::streamoff(sizeof(fixed) + (index_end - bytes.data()));
            const uint64_t data_size = file_size - uint64_t(data_start);
            while (in.ok && in.at < index_end)
            {
                std::string key = in.text(in.u16());
                Block block{in.u32(), in.u32()};
                if (block.offset > data_size || block.size > data_size - block.offset) return false;
                index.emplace(std::move(key), block);
            }
            file->clear();
            return in.ok && frames_per_second > 0 && index.size() == line_count;
        }
    };

    // A sound's line and the language it is in; line is null if no pack has it.
    struct SpokenLine
    {
        std::string language;
        std::unique_ptr<Line> line;
        bool by_length{}; // taken for the sound's length, over the language the game's voices are in
    };

    // The line a sound is: its key's line in the first of `languages` that has one (pack_of(language) is that
    // language's Pack, or null). The sound's own length can overrule that: a sound loaded before the player changed
    // the voice language is still in the language it was loaded in. So when that first line is not as long as the
    // sound, and the line of a later language or of one of `others` (the languages the game is not looking in
    // now) is, the sound is that one. sound_seconds 0: not known, the first line it is.
    template <typename PackOf>
    SpokenLine spoken_line(const std::vector<std::string>& languages, const std::vector<std::string>& others, const std::string& key,
                           float sound_seconds, PackOf&& pack_of)
    {
        const bool known = sound_seconds > 0;
        auto as_long = [&](const Line& line) { return std::abs(line.speech_seconds - sound_seconds) <= SAME_LENGTH; };
        auto line_in = [&](const std::string& language) {
            Pack* pack = pack_of(language);
            return pack ? pack->line(key) : nullptr;
        };

        SpokenLine first;
        for (auto& language : languages)
        {
            auto line = line_in(language);
            if (!line) continue;
            if (!known || as_long(*line)) return {language, std::move(line), first.line != nullptr};
            if (!first.line) first = {language, std::move(line), false};
        }
        for (auto& language : others)
        {
            if (!known || std::find(languages.begin(), languages.end(), language) != languages.end()) continue;
            auto line = line_in(language);
            if (line && as_long(*line)) return {language, std::move(line), true};
        }
        return first;
    }
}
