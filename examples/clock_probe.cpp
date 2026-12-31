// SPDX-License-Identifier: GPL-3.0-only
// AudioClockProbe.exe [path\sesion.ac.clock] [iterations]
#include "ac_clock_reader.hpp"
#include <algorithm>
#include <cstdlib>
#include <iostream>
#include <vector>
int wmain(int argc, wchar_t** argv) {
    std::wstring path;
    if (argc > 1)
        path = argv[1];
    else {
        wchar_t folder[32768]{};
        auto n = GetEnvironmentVariableW(L"LOCALAPPDATA", folder, 32768);
        if (n == 0 || n >= 32768)
            return 2;
        path = std::wstring(folder) + L"\\AudatownAudioControl\\sesion.ac.clock";
    }
    audiocontrol::ClockReader reader;
    if (!reader.openFile(path)) {
        std::cerr << "No se pudo abrir el reloj. Abre Audatown desde AudioControl.\n";
        return 2;
    }
    const auto count = argc > 2 ? _wtoi(argv[2]) : 1;
    if (count < 1 || count > 1000000)
        return 2;
    using Q = audiocontrol::Quality;
    std::vector<int64_t> durations;
    durations.reserve(count);
    audiocontrol::Sample s;
    int covered = 0, cursors = 0, gaps = 0;
    for (int i = 0; i < count; ++i) {
        const auto start = reader.now();
        // A renderer with a known display deadline passes that absolute QPC
        // value here instead of using the current time. No command is sent.
        s = reader.sample();
        const auto end = reader.now();
        durations.push_back(end - start);
        switch (s.quality) {
        case Q::OutputEstimate:
            ++covered;
            break;
        case Q::Cursor:
            ++cursors;
            break;
        default:
            ++gaps;
            break; // keep the previous valid frame
        }
    }
    const auto& c = s.interval;
    std::sort(durations.begin(), durations.end());
    const auto us = 1.e6 / reader.ticksPerSecond();
    std::cout << "{\"reads\":" << count << ",\"covered\":" << covered << ",\"cursors\":" << cursors
              << ",\"gaps\":" << gaps << ",\"medianUs\":" << durations[count / 2] * us
              << ",\"p99Us\":" << durations[(count - 1) * 99 / 100] * us << ",\"contentions\":" << reader.mutexMisses()
              << ",\"positionNs\":\"" << s.positionNs << "\",\"epoch\":\"" << c.epoch
              << "\",\"projectHz\":" << c.project_rate_hz << ",\"deviceHz\":" << c.device_rate_hz << "}\n";
    return (covered + cursors > 0) ? 0 : 1;
}
