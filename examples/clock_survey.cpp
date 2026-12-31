// SPDX-License-Identifier: GPL-3.0-only
// AudioClockSurvey.exe [seconds=10] [fps=120] [path\sesion.ac.clock]
// Queries what is already covered by the audio intervals, with no control token.
// A series of look-ahead times uses the same absolute origin for each tick.
#include "ac_clock_reader.hpp"
#include <algorithm>
#include <array>
#include <cerrno>
#include <cwchar>
#include <iomanip>
#include <iostream>
#include <vector>

namespace {
int parse(const wchar_t* text, int limit) {
    wchar_t* end = nullptr;
    errno = 0;
    const auto n = std::wcstol(text, &end, 10);
    if (errno || !*text || *end || n <= 0 || n > limit)
        return 0;
    return int(n);
}
struct Timer {
    HANDLE value = CreateWaitableTimerExW(nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION,
                                          TIMER_MODIFY_STATE | SYNCHRONIZE);
    Timer() {
        if (!value)
            value = CreateWaitableTimerW(nullptr, FALSE, nullptr);
    }
    Timer(const Timer&) = delete;
    Timer& operator=(const Timer&) = delete;
    ~Timer() {
        if (value)
            CloseHandle(value);
    }
    bool until(int64_t at, int64_t freq) const {
        const auto remaining = at - audiocontrol::ClockReader::now();
        if (remaining <= 0)
            return true;
        LARGE_INTEGER delay{};
        delay.QuadPart = -std::max<int64_t>(1, std::llround(remaining * (1.e7 / freq)));
        return value && SetWaitableTimer(value, &delay, 0, nullptr, nullptr, FALSE) &&
               WaitForSingleObject(value, 2000) == WAIT_OBJECT_0;
    }
};
} // namespace

int wmain(int argc, wchar_t** argv) {
    const int seconds = argc > 1 ? parse(argv[1], 600) : 10;
    const int fps = argc > 2 ? parse(argv[2], 1000) : 120;
    if (argc > 4 || !seconds || !fps) {
        std::cerr << "AudioClockSurvey.exe [seconds 1..600] [fps 1..1000] [file.ac.clock]\n";
        return 2;
    }
    std::wstring path;
    if (argc == 4)
        path = argv[3];
    else {
        wchar_t folder[32768]{};
        auto n = GetEnvironmentVariableW(L"LOCALAPPDATA", folder, 32768);
        if (!n || n >= 32768)
            return 2;
        path = std::wstring(folder) + L"\\AudatownAudioControl\\sesion.ac.clock";
    }
    audiocontrol::ClockReader reader;
    if (!reader.openFile(path)) {
        std::cerr << "No se pudo abrir el reloj. Abre Audatown desde AudioControl e inicia la reproduccion.\n";
        return 2;
    }
    using Q = audiocontrol::Quality;
    constexpr int lead[] = {0, 4, 8, 12, 16, 20, 24, 33, 50};
    constexpr auto count = sizeof(lead) / sizeof(*lead);
    std::array<int, count> hits{};
    const int total = seconds * fps;
    std::vector<int64_t> overhead;
    overhead.reserve(total);
    Timer timer;
    int64_t freq = static_cast<int64_t>(reader.ticksPerSecond());
    int cursor = 0, gap = 0, unavailable = 0, skipped = 0, epochs = 0, backwards = 0;
    uint64_t previousEpoch = 0, previousStream = 0;
    int64_t previousNs = 0;
    const int64_t origin = reader.now();
    const auto deadline = [&](int tick) { return origin + std::llround(double(tick) * freq / fps); };
    for (int tick = 0; tick < total; ++tick) {
        if (!timer.until(deadline(tick), freq))
            return 3;
        const auto at = reader.now();
        if (at >= deadline(total)) {
            skipped += total - tick;
            break;
        }
        // Discard missed deadlines. Do not count bursts of catch-up calls.
        while (tick + 1 < total && at >= deadline(tick + 1)) {
            ++tick;
            ++skipped;
        }
        const auto t = reader.now();
        const auto s = reader.sample(at);
        overhead.push_back(reader.now() - t);
        switch (s.quality) {
        case Q::OutputEstimate:
            ++hits[0];
            if (previousEpoch && previousEpoch != s.interval.epoch)
                ++epochs;
            if (previousEpoch == s.interval.epoch && previousStream == s.interval.stream_id &&
                previousEpoch && s.positionNs < previousNs)
                ++backwards;
            previousEpoch = s.interval.epoch;
            previousStream = s.interval.stream_id;
            previousNs = s.positionNs;
            break;
        case Q::Cursor:
            ++cursor;
            break;
        case Q::Gap:
            ++gap;
            break;
        default:
            ++unavailable;
        }
        for (size_t i = 1; i < count; ++i) {
            const auto future = reader.sample(at + std::llround(lead[i] * (double(freq) / 1000.)));
            if (future.quality == Q::OutputEstimate)
                ++hits[i];
        }
    }
    if (overhead.empty())
        return 3;
    std::sort(overhead.begin(), overhead.end());
    const auto n = overhead.size();
    std::cout << std::fixed << std::setprecision(3) << "{\"seconds\":" << seconds << ",\"targetHz\":" << fps
              << ",\"readTicks\":" << n << ",\"skipped\":" << skipped << ",\"cursor\":" << cursor
              << ",\"gap\":" << gap << ",\"unavailable\":" << unavailable << ",\"epochChanges\":" << epochs
              << ",\"backwardsInStream\":" << backwards << ",\"mutexMisses\":" << reader.mutexMisses()
              << ",\"medianUs\":" << overhead[n / 2] * (1.e6 / freq)
              << ",\"p99Us\":" << overhead[((n - 1) * 99) / 100] * (1.e6 / freq) << ",\"coverage\":[";
    for (size_t i = 0; i < count; ++i) {
        if (i)
            std::cout << ',';
        std::cout << "{\"leadMs\":" << lead[i] << ",\"hits\":" << hits[i] << ",\"percent\":"
                  << hits[i] * 100.0 / n << '}';
    }
    std::cout << "]}\n";
    return hits[0] ? 0 : 1;
}
