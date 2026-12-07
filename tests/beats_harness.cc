// Reads raw float32 pcm (n) and emotion (frames*10) from files, prints FindGazeBeats.
#include <cstdio>
#include <vector>
#include "a2f/animation/gaze_director.h"
int main(int argc, char** argv) {
  auto readf = [](const char* p) { std::vector<float> v; FILE* f = fopen(p, "rb"); float x; while (fread(&x, 4, 1, f) == 1) v.push_back(x); fclose(f); return v; };
  std::vector<float> pcm = readf(argv[1]), emo = readf(argv[2]);
  std::vector<a2f::GazeBeat> beats;
  a2f::FindGazeBeats(pcm.data(), pcm.size(), emo, beats);
  for (auto& b : beats) { printf("%.4f %d %.4f %.4f", b.time, (int)b.kind, b.resume, b.phrase_end); for (float m : b.moods) printf(" %.4f", m); printf("\n"); }
}
