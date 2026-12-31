// SPDX-License-Identifier: GPL-3.0-only
// Windows x64, C++17. Link Crypt32.lib. Use from a viewer's render/update thread.
#pragma once
#include "ac_abi_01.h"
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <wincrypt.h>
#include <cmath>
#include <cstring>
#include <cstdint>
#include <string>

namespace audiocontrol {
enum class Quality { Offline, Contended, NoProject, Gap, Cursor, OutputEstimate };
struct Sample {
    Quality quality = Quality::Offline;
    int64_t positionNs = 0; // Interpolated only for OutputEstimate
    int64_t targetQpc = 0;
    AcClock01 interval{}; // Actual endpoints and flags (or cursor)
};

class ClockReader {
    HANDLE mapping = nullptr, mutex = nullptr;
    const void* view = nullptr;
    AcMap01 snapshot{};
    bool cached = false;
    uint64_t sid = 0, frequency = 0;
    uint64_t contended = 0;
    const AcClock01& at(uint32_t age) const noexcept {
        // Read by byte offset so this works with Qt's "slots" macro as well.
        auto raw = reinterpret_cast<const uint8_t*>(&snapshot);
        const auto i = (snapshot.header.next + AC_CLOCK_SLOTS - 1 - age) % AC_CLOCK_SLOTS;
        return *reinterpret_cast<const AcClock01*>(raw + sizeof(AcMapHeader01) + i * sizeof(AcClock01));
    }

  public:
    ClockReader() = default;
    ClockReader(const ClockReader&) = delete;
    ClockReader& operator=(const ClockReader&) = delete;
    ~ClockReader() { close(); }
    void close() noexcept {
        if (view)
            UnmapViewOfFile(view);
        if (mutex)
            CloseHandle(mutex);
        if (mapping)
            CloseHandle(mapping);
        view = nullptr;
        mutex = mapping = nullptr;
        cached = false;
        sid = 0;
        frequency = 0;
        contended = 0;
    }
    static int64_t now() noexcept {
        LARGE_INTEGER q{};
        QueryPerformanceCounter(&q);
        return q.QuadPart;
    }
    uint64_t ticksPerSecond() const noexcept { return frequency; }
    uint64_t mutexMisses() const noexcept { return contended; }
    // Open once outside the render loop. The per-user DPAPI record only
    // contains the session, editor PID and channel, never the control token.
    bool openFile(const std::wstring& filename) {
        close();
        HANDLE file = CreateFileW(filename.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, nullptr,
                                  OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE)
            return false;
        uint8_t buf[4097]{};
        DWORD n = 0;
        const BOOL success = ReadFile(file, buf, sizeof buf, &n, nullptr);
        CloseHandle(file);
        if (!success || n > 4096 || n <= 4 || std::memcmp(buf, "ACR1", 4) != 0)
            return false;
        DATA_BLOB input{n - 4, buf + 4}, output{};
        if (!CryptUnprotectData(&input, nullptr, nullptr, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &output))
            return false;
        uint64_t session = 0;
        uint32_t pid = 0;
        char channel[32]{};
        if (output.cbData == 44) {
            std::memcpy(&session, output.pbData, 8);
            std::memcpy(&pid, output.pbData + 8, 4);
            std::memcpy(channel, output.pbData + 12, 32);
        }
        SecureZeroMemory(output.pbData, output.cbData);
        LocalFree(output.pbData);
        if (!session || !pid)
            return false;
        std::wstring base = L"Local\\AudioControl.";
        for (char ch : channel) {
            if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f')))
                return false;
            base.push_back(static_cast<wchar_t>(ch));
        }
        mapping = OpenFileMappingW(FILE_MAP_READ, FALSE, (base + L".clock").c_str());
        mutex = OpenMutexW(SYNCHRONIZE | MUTEX_MODIFY_STATE, FALSE, (base + L".lock").c_str());
        LARGE_INTEGER hz{};
        if (mapping && mutex)
            view = MapViewOfFile(mapping, FILE_MAP_READ, 0, 0, sizeof snapshot);
        if (!view || !QueryPerformanceFrequency(&hz) || hz.QuadPart <= 0) {
            close();
            return false;
        }
        sid = session;
        frequency = static_cast<uint64_t>(hz.QuadPart);
        return true;
    }
    // A positive measured display lead asks for a future published interval.
    Sample sampleCalibrated(int64_t leadNs) noexcept {
        if (!frequency)
            return {};
        if (leadNs < -1000000000 || leadNs > 1000000000)
            return {Quality::Gap};
        const auto ticks = std::llround(double(leadNs) * double(frequency) / 1e9);
        const auto current = now();
        if ((ticks > 0 && current > INT64_MAX - ticks) || current <= -ticks)
            return {Quality::Gap};
        return sample(current + ticks);
    }
    // Zero target means now. For a known display timestamp pass absolute QPC
    // ticks. The mutex is tried once, with a zero timeout. Never extrapolate.
    Sample sample(int64_t target = 0) noexcept {
        if (!view)
            return {};
        const auto status = WaitForSingleObject(mutex, 0);
        if (status == WAIT_OBJECT_0) {
            std::memcpy(&snapshot, view, sizeof snapshot);
            ReleaseMutex(mutex);
            cached = true;
        } else if (status == WAIT_ABANDONED) {
            cached = false;
            ReleaseMutex(mutex);
            return {};
        } else if (status == WAIT_TIMEOUT) {
            ++contended;
            if (!cached)
                return {Quality::Contended};
        } else
            return {};
        const auto& h = snapshot.header;
        const auto time = now();
        if (h.magic != AC_MAP_MAGIC || h.major != AC_ABI_MAJOR || h.minor != AC_ABI_MINOR ||
            h.header_bytes != sizeof(AcMapHeader01) || h.slot_bytes != sizeof(AcClock01) ||
            h.capacity != AC_CLOCK_SLOTS || h.next >= AC_CLOCK_SLOTS || h.count > AC_CLOCK_SLOTS ||
            !(h.flags & AC_MAP_ALIVE) || h.session_id != sid || h.qpc_frequency != frequency || h.heartbeat_qpc <= 0 ||
            time < h.heartbeat_qpc || static_cast<uint64_t>(time - h.heartbeat_qpc) > frequency / 4)
            return {};
        if (!h.project_id || !h.count)
            return {Quality::NoProject};
        if (target == 0)
            target = time;
        const AcClock01* cursor = nullptr;
        const AcClock01* chosen = nullptr;
        for (uint32_t i = 0; i < h.count; ++i) {
            const auto& r = at(i);
            if (r.size != sizeof(AcClock01) || r.session_id != sid || r.project_id != h.project_id ||
                r.qpc_frequency != frequency || !r.sequence || r.state > AC_UNKNOWN || r.present_qpc <= 0)
                return {};
            if (!(r.flags & AC_F_VALID))
                break;
            if (!(r.flags & AC_F_OUTPUT)) {
                if (!cursor)
                    cursor = &r;
                if (r.state != AC_PLAYING && r.present_qpc <= target)
                    break;
            } else if (r.state == AC_PLAYING && r.frames && r.device_rate_hz > 0 && std::isfinite(r.device_rate_hz) &&
                       r.present_qpc <= target && target < r.end_qpc &&
                       (!chosen || r.present_qpc > chosen->present_qpc)) {
                chosen = &r;
            }
        }
        if (chosen) {
            const auto& r = *chosen;
            const auto f = double(target - r.present_qpc) / double(r.end_qpc - r.present_qpc);
            const auto value = double(r.project_ns) + (double(r.end_project_ns) - r.project_ns) * f;
            if (!std::isfinite(value) || std::abs(value) >= 9.2233720368547758e18)
                return {};
            return {Quality::OutputEstimate, std::llround(value), target, r};
        }
        if (!cursor || cursor->present_qpc > time || static_cast<uint64_t>(time - cursor->present_qpc) > frequency / 4)
            return {Quality::Gap};
        return {cursor->state == AC_PLAYING ? Quality::Gap : Quality::Cursor, cursor->project_ns, target, *cursor};
    }
};
} // namespace audiocontrol
