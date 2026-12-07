// Checks that the player's pack reader (player/src/pack.hpp) refuses a damaged pack rather than misread it, and how
// a sound's path becomes a line's key. Built with the address and undefined-behaviour sanitizers, which stop the
// test at any read outside the pack's bytes.
//   pack_test <pack file> <key of a line>...
#include <cmath>
#include <cstdio>
#include <iterator>
#include <sstream>

#include "pack.hpp"

#define CHECK(what) \
    if (!(what)) return std::printf("line %d: failed: %s\n", __LINE__, #what), 1

std::unique_ptr<bfa::Pack> open(const std::string& bytes)
{
    return bfa::Pack::open(std::make_unique<std::istringstream>(bytes));
}

// Reads every line asked for the way the player does. False if anything read is not usable as it is.
bool sound(bfa::Pack& pack, char** keys, int count, int& lines)
{
    std::vector<float> values(pack.curves.size());
    for (int i = 0; i < count; ++i)
    {
        auto line = pack.line(keys[i]);
        if (!line) continue;
        ++lines;
        if (!(line->seconds >= 0 && line->speech_seconds >= 0)) return false;
        for (auto& channel : line->channels)
            for (size_t key = 1; key < channel.frames.size(); ++key)
                if (channel.frames[key] <= channel.frames[key - 1]) return false;
        for (float part : {0.0f, 0.3f, 0.5f, 0.9f, 1.0f})
        {
            pack.sample(*line, part * line->seconds, values.data());
            for (float value : values)
                if (!std::isfinite(value)) return false;
        }
        for (auto& beat : line->beats)
            if (beat.kind > bfa::kGazeTurn) return false;
    }
    return true;
}

int paths()
{
    auto line = bfa::voice_line("/Game/Audio/WAV/VO/Journals/VO_JO_Verso_01.VO_JO_Verso_01");
    CHECK(line && line->language.empty() && line->key == "audio/wav/vo/journals/vo_jo_verso_01"); // the path does not say
    line = bfa::voice_line("/Game/L10N/fr-FR/Audio/WAV/VO/Journals/VO_JO_Verso_01.VO_JO_Verso_01");
    CHECK(line && line->language == "fr-FR" && line->key == "audio/wav/vo/journals/vo_jo_verso_01");
    line = bfa::voice_line("/Game/Audio/VO_NoObjectName");
    CHECK(line && line->key == "audio/vo_noobjectname");
    // Not voice lines: other sounds, sounds outside the game's content, paths that stop short.
    for (auto path : {"/Game/Audio/SFX/Footstep_01.Footstep_01", "/Game/Audio/WAV/VO/Music.Music", "/Engine/Audio/VO_X.VO_X", "/Game/L10N/fr-FR",
                      "/Game/VO_X.VO_X", "/Game/", "Audio/VO_X.VO_X", ""})
        CHECK(!bfa::voice_line(path));
    return 0;
}

int main(int argc, char** argv)
{
    if (paths()) return 1;

    std::ifstream file(argv[1], std::ios::binary);
    const std::string good{std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>()};
    char** keys = argv + 2;
    const int count = argc - 2;
    int lines = 0;
    {
        auto pack = open(good);
        CHECK(pack && int(pack->lines()) == count && sound(*pack, keys, count, lines) && lines == count);
        CHECK(!pack->line("no such line"));
    }

    // Cut short anywhere, it is no pack: some line's data would be missing.
    for (size_t size = 0; size < good.size(); ++size) CHECK(!open(good.substr(0, size)));
    CHECK(!bfa::Pack::open(std::filesystem::path("no such folder/en.bfa")));

    // Any one byte changed: refused, or read without a step outside the bytes and without a value that is no number.
    int opened = 0, refused = 0;
    lines = 0;
    for (size_t at = 0; at < good.size(); ++at)
        for (char changed : {char(0), char(0xFF), char(good[at] + 1)})
        {
            if (changed == good[at]) continue;
            std::string bad = good;
            bad[at] = changed;
            auto pack = open(bad);
            ++(pack ? opened : refused);
            if (pack) CHECK(sound(*pack, keys, count, lines));
        }
    CHECK(opened > 0 && refused > 0);
    std::printf("ok: no truncated pack opened; of %d packs with one byte changed %d were refused, the rest read safely (%d lines)\n",
                opened + refused, refused, lines);
    return 0;
}
