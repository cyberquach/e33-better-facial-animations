// The mod's settings, read from config.ini. No engine code here.
#pragma once

#include <algorithm>
#include <charconv>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <istream>
#include <string>
#include <vector>

#include "timeline.hpp"

namespace bfa
{
    struct Config
    {
        bool enabled = true;
        float strength = 1.0f;                // scales the baked animation; 1.0 = as baked
        float linger = 1.0f;                  // seconds a line's last frame stays on the face before the game's face returns
        float mouth_rest = MOUTH_REST;        // seconds the mouth takes to go neutral once the speech is over
        float upper_lip_max = UPPER_LIP_MAX;  // highest lift of the upper lip (soft cap)
        bool debug = false;                   // log every voice line and what was done with it
        bool gaze = true;                     // eye contact in conversations
        float gaze_hold = 1.0f;               // 0-2: how firmly a speaker holds the listener's eye; 2 never looks away
        bool gaze_calibrate = false;          // sweep the first face's eye curves and log how far the eyes turn

        // Reads "name = value" rows; ';' or '#' starts a comment, anywhere in a row. A number outside its range
        // becomes the nearest value inside it. A row that cannot be used leaves its setting as it was and is
        // returned, for the log: a mistyped setting must not silently turn into another value.
        std::vector<std::string> read(std::istream& file)
        {
            const struct
            {
                const char* name;
                bool* value;
            } switches[] = {{"enabled", &enabled}, {"debug", &debug}, {"gaze", &gaze}, {"gaze_calibrate", &gaze_calibrate}};
            const struct
            {
                const char* name;
                float* value;
                float lowest, highest;
            } numbers[] = {{"strength", &strength, 0, 2},
                           {"linger", &linger, 0, 60},
                           {"mouth_rest", &mouth_rest, 0, 5},
                           {"upper_lip_max", &upper_lip_max, 0, 1},
                           {"gaze_hold", &gaze_hold, 0, 2}};

            std::vector<std::string> unusable;
            bool first = true;
            for (std::string row; std::getline(file, row); first = false)
            {
                if (first && row.starts_with("\xEF\xBB\xBF")) row.erase(0, 3); // the mark some editors put before UTF-8 text
                row = trimmed(row.substr(0, row.find_first_of(";#")));
                if (row.empty()) continue;
                const auto equals = row.find('=');
                const std::string name = trimmed(row.substr(0, equals));
                std::string value = equals == row.npos ? "" : trimmed(row.substr(equals + 1));
                for (char& c : value)
                    if (c >= 'A' && c <= 'Z') c += 'a' - 'A';

                bool used = false;
                for (auto& each : switches)
                    if (name == each.name)
                    {
                        const bool on = value == "true" || value == "yes" || value == "on" || value == "1";
                        used = on || value == "false" || value == "no" || value == "off" || value == "0";
                        if (used) *each.value = on;
                    }
                for (auto& each : numbers)
                    if (name == each.name)
                    {
                        float number{};
                        const auto [end, error] = std::from_chars(value.data(), value.data() + value.size(), number); // '.' in any locale
                        used = error == std::errc() && end == value.data() + value.size() && std::isfinite(number);
                        if (used) *each.value = std::clamp(number, each.lowest, each.highest);
                    }
                if (!used) unusable.push_back(row);
            }
            return unusable;
        }

        std::vector<std::string> read(const std::filesystem::path& path)
        {
            std::ifstream file(path);
            if (!file) return {"config.ini cannot be opened"};
            return read(file);
        }

      private:
        static std::string trimmed(const std::string& text)
        {
            const char* const space = " \t\r\n\v\f";
            const auto first = text.find_first_not_of(space);
            return first == text.npos ? "" : text.substr(first, text.find_last_not_of(space) - first + 1);
        }
    };
}
