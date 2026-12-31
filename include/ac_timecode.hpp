// SPDX-License-Identifier: GPL-3.0-only
// Integer video boundaries and timecode. Independent of Qt and the editor.
#pragma once
#include <array>
#include <cstdint>
#include <optional>

namespace audiocontrol {
class FrameRate final {
    uint32_t n, d;
    bool drop;
    constexpr FrameRate(uint32_t num, uint32_t den, bool df) noexcept : n(num), d(den), drop(df) {}

  public:
    static constexpr std::optional<FrameRate> make(uint32_t num, uint32_t den = 1, bool df = false) noexcept {
        if ((den == 1 && !df && (num == 24 || num == 25 || num == 30 || num == 48 || num == 50 || num == 60)) ||
            (den == 1001 && (num == 30000 || num == 60000 || (num == 24000 && !df))))
            return FrameRate(num, den, df);
        return std::nullopt;
    }
    constexpr std::optional<uint64_t> frameAtNs(int64_t ns) const noexcept {
        if (ns < 0)
            return std::nullopt;
        const uint64_t scale = UINT64_C(1000000000) * d;
        const auto t = uint64_t(ns);
        return t / scale * n + t % scale * n / scale;
    }
    constexpr std::optional<int64_t> nsAtFrame(uint64_t frame) const noexcept {
        const uint64_t scale = UINT64_C(1000000000) * d;
        const auto whole = frame / n, rest = (frame % n * scale + n - 1) / n;
        if (whole > (uint64_t(INT64_MAX) - rest) / scale)
            return std::nullopt;
        return int64_t(whole * scale + rest);
    }
    // Zero-terminated HH:MM:SS:FF or HH:MM:SS;FF, wrapping after 24 labelled hours.
    constexpr std::array<char, 12> timecode(uint64_t frame) const noexcept {
        const uint32_t fps = (n + d - 1) / d, skip = drop ? fps / 15 : 0;
        const uint32_t first = fps * 60, shortened = first - skip, ten = first + 9 * shortened;
        const uint32_t index = uint32_t(frame % (144 * ten)), tail = index % ten;
        const uint32_t minutes = (index / ten) * 9 + (tail < first ? 0 : 1 + (tail - first) / shortened);
        const uint32_t label = index + minutes * skip, seconds = label / fps;
        const uint32_t fields[]{seconds / 3600, seconds / 60 % 60, seconds % 60, label % fps};
        std::array<char, 12> result{};
        for (unsigned i = 0; i < 4; ++i) {
            result[i * 3] = char('0' + fields[i] / 10);
            result[i * 3 + 1] = char('0' + fields[i] % 10);
            if (i != 3)
                result[i * 3 + 2] = (drop && i == 2) ? ';' : ':';
        }
        return result;
    }
};
} // namespace audiocontrol
