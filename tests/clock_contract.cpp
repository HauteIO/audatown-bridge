// SPDX-License-Identifier: GPL-3.0-only
#include <windows.h>
// Qt defines slots before the ABI header in the desktop integration.
#define slots
#include "ac_clock.h"
#ifndef slots
#error The ABI header must restore a caller's slots macro
#endif
#undef slots
#include <iostream>
#include <thread>
#include <vector>
#define CHECK(v)                                                                                                       \
    do {                                                                                                               \
        if (!(v)) {                                                                                                    \
            std::cerr << "FAILED " << __LINE__ << " " << #v << "\n";                                                   \
            return 1;                                                                                                  \
        }                                                                                                              \
    } while (false)

int main() {
    using namespace au::control;
    Clock c(7);
    AcClock01 slot{};
    constexpr uint64_t projectId = 17;
    engine::project.store(projectId);
    c.cursor(projectId, 2., AC_PLAYING, 44100.);
    CHECK(c.next(slot) == AC_OK && !(slot.flags & AC_F_OUTPUT));
    CHECK(c.next(slot) == AC_EMPTY);
    const int64_t start = ticks();
    const int64_t ms = static_cast<int64_t>(frequency() / 1000);
    engine::prime(true);
    engine::grain(2., 2.01, 480, false, 0., 0.);
    engine::grain(2.01, 2.03, 480, false, 0., 0.);
    engine::output(start, 240, 48000., 20., false);
    engine::output(start + 5 * ms, 720, 48000., 20., false);
    CHECK(c.next(slot) == AC_OK);
    CHECK(slot.flags == (AC_F_VALID | AC_F_OUTPUT | AC_F_BREAK));
    CHECK(slot.frames == 240 && slot.project_ns == 2000000000 && slot.end_project_ns == 2005000000);
    CHECK(slot.end_qpc - slot.present_qpc == std::llround(frequency() * .005));
    CHECK(slot.output_latency_ns == 20000000 && slot.project_rate_hz == 44100. && slot.device_rate_hz == 48000.);
    auto last = slot.end_qpc;
    const auto epoch = slot.epoch;
    CHECK(c.next(slot) == AC_OK && slot.frames == 240 && slot.present_qpc == last && slot.end_project_ns == 2010000000);
    CHECK(c.next(slot) == AC_OK && slot.frames == 480 && slot.end_project_ns == 2030000000 && slot.epoch == epoch);
    CHECK(c.next(slot) == AC_EMPTY);
    engine::grain(2.03, 2.04, 480, true, 2., 2.04);
    engine::grain(2., 2.01, 480, true, 2., 2.04);
    engine::output(start + 20 * ms, 960, 48000., 20., false);
    CHECK(c.next(slot) == AC_OK && (slot.flags & AC_F_LOOP) && !(slot.flags & AC_F_BREAK));
    CHECK(c.next(slot) == AC_OK && (slot.flags & AC_F_BREAK) && slot.epoch > epoch && slot.project_ns == 2000000000);
    CHECK(slot.loop_start_ns == 2000000000 && slot.loop_end_ns == 2040000000);
    auto stream = slot.stream_id;
    // A prepared but unplayed tail is discarded on seek.
    engine::grain(2.01, 2.02, 480, false, 0., 0.);
    engine::prime(true);
    engine::grain(124., 124.01, 480, false, 0., 0.);
    engine::output(start + 40 * ms, 480, 48000., 20., false);
    CHECK(c.next(slot) == AC_OK && slot.project_ns == 124000000000 && slot.stream_id != stream);
    CHECK(slot.flags & AC_F_BREAK);
    engine::padding(200);
    engine::grain(125., 125.01, 480, false, 0., 0.);
    engine::output(start + 50 * ms, 680, 48000., 20., false);
    CHECK(c.next(slot) == AC_OK && (slot.flags & AC_F_GAP) && slot.frames == 480 && slot.project_ns == 125000000000);
    CHECK(c.next(slot) == AC_EMPTY);
    engine::prime(false);
    engine::grain(1., 2., 480, false, 0., 0.);
    engine::output(start + 60 * ms, 480, 48000., 1., false);
    CHECK(c.next(slot) == AC_EMPTY);
    // Saturation: absolute frame offsets continue across drops.
    engine::prime(true);
    for (int i = 0; i < 4098; ++i)
        engine::grain(i * .001, (i + 1) * .001, 48, false, 0., 0.);
    CHECK(engine::overflows.load() == 2);
    engine::output(start + 80 * ms, 4098 * 48, 48000., 10., false);
    int n = 0;
    while (c.next(slot) == AC_OK)
        ++n;
    CHECK(n == 4096);
    engine::grain(8., 8.001, 48, false, 0., 0.);
    engine::output(start + 4178 * ms, 48, 48000., 10., false);
    CHECK(c.next(slot) == AC_OK && (slot.flags & AC_F_GAP) && slot.project_ns == 8000000000);
    // Check release/acquire ordering with a separate producer.
    engine::Spsc<uint64_t, 128> queue;
    std::thread producer([&] {
        for (uint64_t j = 1; j <= 500000; ++j)
            while (!queue.put(j))
                std::this_thread::yield();
    });
    bool ordered = true;
    for (uint64_t j = 1; j <= 500000; ++j) {
        uint64_t v = 0;
        while (!queue.take(v))
            std::this_thread::yield();
        if (j != v)
            ordered = false;
    }
    producer.join();
    CHECK(ordered);
    std::cout << "OK: partial blocks, rate, speed, loop, seek, padding, saturation, 500000 SPSC records\n";
    return 0;
}
