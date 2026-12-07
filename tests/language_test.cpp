// Checks which language's line the player takes for a sound (player/src/pack.hpp: voice_languages, spoken_line), on
// the made-up bake's two packs. The lengths here are conftest.py's ENGLISH_LINES and FRENCH_LINES.
//   language_test <folder with en.bfa and fr-FR.bfa>
#include <cstdio>
#include <map>

#include "pack.hpp"

#define CHECK(what) \
    if (!(what)) return std::printf("line %d: failed: %s\n", __LINE__, #what), 1

using Languages = std::vector<std::string>;

int main(int, char** argv)
{
    // Where the game looks for a voice line, by the culture its voices are in.
    CHECK(bfa::voice_languages("fr-FR") == (Languages{"fr-FR", "fr", "en"}));
    CHECK(bfa::voice_languages("en") == Languages{"en"});
    CHECK(bfa::voice_languages("en-GB") == (Languages{"en-GB", "en"}));
    CHECK(bfa::voice_languages("zh-Hans-CN") == (Languages{"zh-Hans-CN", "zh-Hans", "zh", "en"}));
    CHECK(bfa::voice_languages("") == Languages{"en"});

    std::map<std::string, std::unique_ptr<bfa::Pack>> packs;
    for (auto language : {"en", "fr-FR"}) packs[language] = bfa::Pack::open(std::filesystem::path(argv[1]) / (std::string(language) + ".bfa"));
    CHECK(packs["en"] && packs["fr-FR"]);
    int asked = 0; // packs looked into
    auto pack_of = [&](const std::string& language) {
        ++asked;
        auto pack = packs.find(language);
        return pack == packs.end() ? nullptr : pack->second.get();
    };
    const Languages installed{"en", "fr-FR"}, french = bfa::voice_languages("fr-FR"), english = bfa::voice_languages("en");
    const std::string both = "audio/wav/vo/journals/vo_jo_made_up_01";    // 1.6 s in English, 2.3 s in French
    const std::string alike = "audio/wav/vo/journals/vo_jo_made_up_02";   // 1.4 s in both
    const std::string english_only = "audio/wav/vo/camp/vo_camp_short_01"; // 0.7 s
    const std::string french_only = "audio/wav/vo/camp/vo_camp_french_only_01"; // 0.9 s
    auto spoken = [&](const Languages& languages, const std::string& key, float sound_seconds) {
        return bfa::spoken_line(languages, installed, key, sound_seconds, pack_of);
    };
    auto is = [](const bfa::SpokenLine& spoken, const char* language, float speech_seconds, bool by_length) {
        return spoken.line && spoken.language == language && std::abs(spoken.line->speech_seconds - speech_seconds) < 0.01f && spoken.by_length == by_length;
    };

    // Voices in French: the French line, at the sound's length (the game's figure is a little off the pack's) or
    // without one; and the English line where French has none.
    CHECK(is(spoken(french, both, 2.3f), "fr-FR", 2.3f, false));
    CHECK(is(spoken(french, both, 2.33f), "fr-FR", 2.3f, false));
    CHECK(is(spoken(french, both, 0), "fr-FR", 2.3f, false));
    CHECK(is(spoken(french, alike, 1.4f), "fr-FR", 1.4f, false));
    CHECK(is(spoken(french, english_only, 0.7f), "en", 0.7f, false));
    CHECK(is(spoken(french, french_only, 0.9f), "fr-FR", 0.9f, false));
    // A sound still in English, from before the voices were set to French: as long as the English line.
    CHECK(is(spoken(french, both, 1.6f), "en", 1.6f, true));
    // A sound as long as neither line (another mod's recording): the language of the voices.
    CHECK(is(spoken(french, both, 5.0f), "fr-FR", 2.3f, false));

    // Voices in English: the English line, with no look at the French pack ...
    asked = 0;
    CHECK(is(spoken(english, both, 1.6f), "en", 1.6f, false) && asked == 1);
    CHECK(is(spoken(english, both, 0), "en", 1.6f, false));
    CHECK(is(spoken(english, alike, 1.4f), "en", 1.4f, false));
    CHECK(is(spoken(english, both, 5.0f), "en", 1.6f, false));
    // ... but for a sound still in French, from before the voices were set to English.
    CHECK(is(spoken(english, both, 2.3f), "fr-FR", 2.3f, true));
    // A line only French has: not that of an English sound, unless the sound is as long.
    CHECK(!spoken(english, french_only, 0).line && !spoken(english, french_only, 3.0f).line);
    CHECK(is(spoken(english, french_only, 0.9f), "fr-FR", 0.9f, true));

    // A sound whose path names its language is in that language whatever its length, or in none.
    CHECK(is(bfa::spoken_line({"fr-FR"}, {}, both, 1.6f, pack_of), "fr-FR", 2.3f, false));
    CHECK(!bfa::spoken_line({"fr-FR"}, {}, english_only, 0.7f, pack_of).line);
    CHECK(!bfa::spoken_line({"de-DE"}, {}, both, 1.6f, pack_of).line);
    CHECK(!spoken(french, "audio/vo_no_such_line", 1.0f).line);
    std::puts("ok");
    return 0;
}
