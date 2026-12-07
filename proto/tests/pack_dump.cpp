// Prints what the player's pack reader (dist/next/src/pack.hpp) gives for some lines, for test_pack_cpp.py.
//   pack_dump <pack file> <key>...   ->  per key: "line <key> <frames> <frames of speech> <1 if it has a tongue>", then one row of curve values per frame
#include <cmath>
#include <cstdio>

#include "pack.hpp"

int main(int argc, char** argv)
{
    std::string path = argv[1];
    auto pack = bfa::Pack::open(path);
    if (!pack) return std::puts("cannot open pack"), 1;
    std::printf("pack %zu lines %zu curves\n", pack->lines(), pack->curves.size());
    for (auto& curve : pack->curves) std::printf("curve %s\n", curve.c_str());
    std::vector<float> values(pack->curves.size());
    for (int i = 2; i < argc; ++i)
    {
        auto line = pack->line(argv[i]);
        if (!line) return std::printf("missing %s\n", argv[i]), 1;
        int frames = int(std::lround(line->seconds * 60));
        std::printf("line %s %d %d %d %zu\n", argv[i], frames, int(std::lround(line->speech_seconds * 60)), int(line->tongue),
                    line->beats.size());
        for (auto& beat : line->beats)
        {
            std::printf("%.3f %d %.3f %.3f", beat.time, int(beat.kind), beat.resume, beat.phrase_end);
            for (float mood : beat.moods) std::printf(" %.4f", mood);
            std::puts("");
        }
        for (int frame = 0; frame < frames; ++frame)
        {
            pack->sample(*line, frame / 60.0f, values.data());
            for (float value : values) std::printf("%.5f ", value);
            std::puts("");
        }
    }
    return std::puts(pack->line("no such line") ? "found a line that is not there" : "ok"), 0;
}
