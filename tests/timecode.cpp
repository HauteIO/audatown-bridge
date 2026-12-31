// SPDX-License-Identifier: GPL-3.0-only
#include "ac_timecode.hpp"
#include <cstdio>
#include <string_view>

using audiocontrol::FrameRate;
static_assert(!FrameRate::make(24000, 1001, true));
static_assert(!FrameRate::make(25, 0));
static_assert(!FrameRate::make(60)->nsAtFrame(UINT64_MAX));
static_assert(!FrameRate::make(24)->frameAtNs(-1));
static_assert(FrameRate::make(24000, 1001)->frameAtNs(1001000000000LL) == 24000);
int main() {
    for (auto rate : {FrameRate::make(24), FrameRate::make(25), FrameRate::make(30), FrameRate::make(48),
                      FrameRate::make(50), FrameRate::make(60), FrameRate::make(24000,1001),
                      FrameRate::make(30000,1001,true), FrameRate::make(60000,1001,true)}) {
        if (!rate)
            return 1;
        for (uint64_t i = 1; i < 6000000; i += 13) {
            auto t = rate->nsAtFrame(i);
            if (!t || rate->frameAtNs(*t) != i || rate->frameAtNs(*t - 1) != i - 1)
                return 2;
        }
    }
    const auto slow = FrameRate::make(30000, 1001, true), fast = FrameRate::make(60000, 1001, true);
    if (std::string_view(slow->timecode(1800).data()) != "00:01:00;02" ||
        std::string_view(fast->timecode(3600).data()) != "00:01:00;04" ||
        std::string_view(slow->timecode(17982).data()) != "00:10:00;00" ||
        std::string_view(slow->timecode(2589408).data()) != "00:00:00;00")
        return 3;
    std::puts("OK: exact frame boundaries and drop-frame timecode");
}
