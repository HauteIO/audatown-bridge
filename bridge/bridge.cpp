// SPDX-License-Identifier: GPL-3.0-only
// AudioControl Bridge 0.1. Windows x64. No Qt or Audatown imports.
#include "ac_abi_01.h"
#include <windows.h>
#include <sddl.h>
#include <process.h>
#include <array>
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
struct Handle {
    HANDLE value{};
    Handle() = default;
    explicit Handle(HANDLE v) : value(v) {}
    Handle(const Handle&) = delete;
    Handle& operator=(const Handle&) = delete;
    ~Handle() {
        if (valid())
            CloseHandle(value);
    }
    bool valid() const { return value && value != INVALID_HANDLE_VALUE; }
    operator HANDLE() const { return value; }
};
// Per-worker high resolution sleep when supported by Windows. No process-wide
// change to system timer resolution. A stop request interrupts every wait.
struct Sleeper {
    Handle timer{CreateWaitableTimerExW(nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION,
                                        TIMER_MODIFY_STATE | SYNCHRONIZE)};
    bool interrupted(HANDLE stop, DWORD ms) {
        LARGE_INTEGER delay{};
        delay.QuadPart = -static_cast<LONGLONG>(ms) * 10000;
        if (!timer.valid() || !SetWaitableTimer(timer, &delay, 0, nullptr, nullptr, FALSE))
            return WaitForSingleObject(stop, ms) != WAIT_TIMEOUT;
        HANDLE handles[]{stop, timer.value};
        return WaitForMultipleObjects(2, handles, FALSE, ms + 100) != WAIT_OBJECT_0 + 1;
    }
};
struct Mapping {
    AcMap01* data = nullptr;
    ~Mapping() {
        if (data)
            UnmapViewOfFile(data);
    }
};

struct LocalSecurity {
    SECURITY_ATTRIBUTES sa{sizeof(SECURITY_ATTRIBUTES), nullptr, FALSE};
    LocalSecurity() {
        Handle token;
        if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token.value))
            throw 1;
        DWORD needed = 0;
        GetTokenInformation(token, TokenUser, nullptr, 0, &needed);
        if (!needed)
            throw 1;
        std::vector<uint8_t> buf(needed);
        if (!GetTokenInformation(token, TokenUser, buf.data(), needed, &needed))
            throw 1;
        LPWSTR sid = nullptr;
        if (!ConvertSidToStringSidW(reinterpret_cast<TOKEN_USER*>(buf.data())->User.Sid, &sid))
            throw 1;
        const std::wstring acl = std::wstring(L"D:P(A;;GA;;;SY)(A;;GA;;;") + sid + L")";
        LocalFree(sid);
        if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(acl.c_str(), SDDL_REVISION_1,
                                                                  &sa.lpSecurityDescriptor, nullptr))
            throw 1;
    }
    ~LocalSecurity() {
        if (sa.lpSecurityDescriptor)
            LocalFree(sa.lpSecurityDescriptor);
    }
};
int64_t nowTicks() {
    LARGE_INTEGER n{};
    QueryPerformanceCounter(&n);
    return n.QuadPart;
}
std::wstring hexEnv(const wchar_t* name, DWORD n) {
    wchar_t value[66]{};
    if (GetEnvironmentVariableW(name, value, 66) != n)
        throw 1;
    for (DWORD i = 0; i < n; ++i) {
        if (!((value[i] >= L'0' && value[i] <= L'9') || (value[i] >= L'a' && value[i] <= L'f')))
            throw 1;
    }
    return {value, n};
}
DWORD remaining(ULONGLONG deadline) {
    const auto now = GetTickCount64();
    return now >= deadline ? 0 : static_cast<DWORD>(deadline - now);
}
class Bridge {
  public:
    explicit Bridge(const AcHost01& h) : host(h) {
        LocalSecurity security;
        const auto channel = hexEnv(L"AUDIOCONTROL_CHANNEL", 32);
        auto secret = hexEnv(L"AUDIOCONTROL_TOKEN", 64);
        for (size_t i = 0; i < key.size(); ++i)
            key[i] = static_cast<uint8_t>(secret[i]);
        SecureZeroMemory(secret.data(), secret.size() * sizeof(wchar_t));
        const auto base = L"Local\\AudioControl." + channel;
        const auto path = L"\\\\.\\pipe\\AudioControl." + channel;
        stop.value = CreateEventW(nullptr, TRUE, FALSE, nullptr);
        ioDone.value = CreateEventW(nullptr, TRUE, FALSE, nullptr);
        if (!stop.valid() || !ioDone.valid())
            throw 1;
        pipe.value =
            CreateNamedPipeW(path.c_str(), PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE | FILE_FLAG_OVERLAPPED,
                             PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS, 1, 65536,
                             65536, 200, &security.sa);
        if (!pipe.valid())
            throw 1;
        if (host.capabilities & AC_CAP_CLOCK) {
            guard.value = CreateMutexW(&security.sa, FALSE, (base + L".lock").c_str());
            if (!guard.valid() || GetLastError() == ERROR_ALREADY_EXISTS)
                throw 1;
            mapping.value = CreateFileMappingW(INVALID_HANDLE_VALUE, &security.sa, PAGE_READWRITE, 0, sizeof(AcMap01),
                                               (base + L".clock").c_str());
            if (!mapping.valid() || GetLastError() == ERROR_ALREADY_EXISTS)
                throw 1;
            memory.data = static_cast<AcMap01*>(MapViewOfFile(mapping, FILE_MAP_WRITE, 0, 0, sizeof(AcMap01)));
            if (!memory.data)
                throw 1;
            LARGE_INTEGER freq{};
            if (!QueryPerformanceFrequency(&freq))
                throw 1;
            frequency = static_cast<uint64_t>(freq.QuadPart);
            if (WaitForSingleObject(guard, 0) != WAIT_OBJECT_0)
                throw 1;
            initHeader();
            ReleaseMutex(guard);
        }
    }
    ~Bridge() { SecureZeroMemory(key.data(), key.size()); }
    bool start() {
        if (memory.data) {
            publisher.value = reinterpret_cast<HANDLE>(_beginthreadex(nullptr, 0, clockThread, this, 0, nullptr));
            if (!publisher.valid())
                return false;
        }
        control.value = reinterpret_cast<HANDLE>(_beginthreadex(nullptr, 0, controlThread, this, 0, nullptr));
        if (!control.valid()) {
            SetEvent(stop);
            if (publisher.valid())
                WaitForSingleObject(publisher, INFINITE);
            return false;
        }
        return true;
    }
    AcCode shutdown(uint32_t timeout) {
        SetEvent(stop);
        HANDLE threads[2] = {control.value, publisher.value};
        auto w = WaitForMultipleObjects(publisher.valid() ? 2u : 1u, threads, TRUE, timeout);
        return w == WAIT_OBJECT_0 ? AC_OK : (w == WAIT_TIMEOUT ? AC_BUSY : AC_FAILURE);
    }

  private:
    AcHost01 host;
    Handle stop, ioDone, pipe, guard, mapping, control, publisher;
    Mapping memory;
    uint64_t frequency = 0;
    std::array<uint8_t, 64> key{};
    uint64_t lastId = 0;
    static unsigned __stdcall clockThread(void* p) noexcept {
        auto* b = static_cast<Bridge*>(p);
        try {
            b->publish();
        } catch (...) {
            SetEvent(b->stop);
        }
        return 0;
    }
    static unsigned __stdcall controlThread(void* p) noexcept {
        auto* b = static_cast<Bridge*>(p);
        try {
            b->serve();
        } catch (...) {
            SetEvent(b->stop);
        }
        return 0;
    }
    void initHeader() {
        auto& m = *memory.data;
        m.header = {AC_MAP_MAGIC,
                    AC_ABI_MAJOR,
                    AC_ABI_MINOR,
                    sizeof(AcMapHeader01),
                    sizeof(AcClock01),
                    AC_CLOCK_SLOTS,
                    0,
                    0,
                    AC_MAP_ALIVE,
                    host.session_id,
                    0,
                    nowTicks(),
                    frequency};
    }
    bool valid(const AcClock01& c) const {
        return c.size == sizeof(AcClock01) && c.session_id == host.session_id && c.sequence != 0 &&
               c.qpc_frequency == frequency && c.end_qpc >= c.present_qpc && c.state <= AC_UNKNOWN &&
               std::isfinite(c.project_rate_hz) && std::isfinite(c.device_rate_hz) &&
               (!(c.flags & AC_F_OUTPUT) ||
                ((host.capabilities & AC_CAP_OUTPUT) && c.frames > 0 && c.state == AC_PLAYING &&
                 c.end_qpc > c.present_qpc && c.device_rate_hz > 0));
    }
    void publish() {
        std::array<AcClock01, 64> temp{};
        uint64_t last = 0;
        size_t used = 0;
        bool lost = false;
        Sleeper sleep;
        bool playing = false;
        for (;;) {
            if (WaitForSingleObject(stop, 0) != WAIT_TIMEOUT)
                break;
            while (used < temp.size()) {
                AcClock01 c{};
                const auto rc = host.clock_next(host.host, &c, sizeof c);
                if (rc == AC_EMPTY || rc == AC_BUSY)
                    break;
                if (rc != AC_OK) {
                    SetEvent(stop);
                    break;
                }
                if (!valid(c) || c.sequence <= last) {
                    lost = true;
                    break;
                }
                if (lost || (last && c.sequence != last + 1))
                    c.flags |= AC_F_GAP;
                lost = false;
                last = c.sequence;
                playing = c.state == AC_PLAYING;
                temp[used++] = c;
            }
            const auto wr = WaitForSingleObject(guard, 0);
            if (wr == WAIT_OBJECT_0 || wr == WAIT_ABANDONED) {
                if (wr == WAIT_ABANDONED)
                    initHeader();
                auto& m = *memory.data;
                auto& h = m.header;
                for (size_t i = 0; i < used; ++i) {
                    const auto& c = temp[i];
                    if (h.project_id != c.project_id || h.next >= AC_CLOCK_SLOTS || h.count > AC_CLOCK_SLOTS) {
                        h.next = 0;
                        h.count = 0;
                        h.project_id = c.project_id;
                    }
                    m.slots[h.next] = c;
                    h.next = (h.next + 1) % AC_CLOCK_SLOTS;
                    if (h.count < AC_CLOCK_SLOTS)
                        ++h.count;
                }
                h.heartbeat_qpc = nowTicks();
                ReleaseMutex(guard);
                used = 0;
            }
            // No timer, mutex or pipe operation occurs on Audatown's audio callback.
            if (sleep.interrupted(stop, playing ? 1 : 6))
                break;
        }
        const auto wr = WaitForSingleObject(guard, 10);
        if (wr == WAIT_OBJECT_0 || wr == WAIT_ABANDONED) {
            memory.data->header.flags = 0;
            memory.data->header.count = 0;
            ReleaseMutex(guard);
        }
    }
    bool finish(OVERLAPPED& ov, DWORD& done, DWORD timeout) {
        const HANDLE waits[]{stop.value, ioDone.value};
        auto w = WaitForMultipleObjects(2, waits, FALSE, timeout);
        if (w == WAIT_OBJECT_0 + 1)
            return !!GetOverlappedResult(pipe, &ov, &done, FALSE);
        CancelIoEx(pipe, &ov);
        // The OVERLAPPED storage remains alive until the cancelled operation completes.
        GetOverlappedResult(pipe, &ov, &done, TRUE);
        return false;
    }
    bool connect() {
        ResetEvent(ioDone);
        OVERLAPPED ov{};
        ov.hEvent = ioDone;
        if (ConnectNamedPipe(pipe, &ov))
            return true;
        const DWORD err = GetLastError();
        if (err == ERROR_PIPE_CONNECTED)
            return true;
        DWORD done{};
        return err == ERROR_IO_PENDING && finish(ov, done, INFINITE);
    }
    bool transfer(bool write, void* data, DWORD count, DWORD timeoutMs) {
        auto* p = static_cast<uint8_t*>(data);
        auto deadline = GetTickCount64() + timeoutMs;
        while (count) {
            if (!remaining(deadline) || WaitForSingleObject(stop, 0) != WAIT_TIMEOUT)
                return false;
            OVERLAPPED ov{};
            ResetEvent(ioDone);
            ov.hEvent = ioDone;
            DWORD n{};
            BOOL ok = write ? WriteFile(pipe, p, count, &n, &ov) : ReadFile(pipe, p, count, &n, &ov);
            if (!ok && (GetLastError() != ERROR_IO_PENDING || !finish(ov, n, remaining(deadline))))
                return false;
            if (!n || n > count)
                return false;
            count -= n;
            p += n;
        }
        return true;
    }
    void reply(void* bytes, DWORD count) {
        if (transfer(true, &count, sizeof count, 2500) && transfer(true, bytes, count, 2500)) {
            // Do not block on FlushFileBuffers if a client crashes.
            uint8_t ack{};
            transfer(false, &ack, 1, 750);
        }
    }
    void error(const char* code) {
        std::string r =
            std::string(R"({"ok":false,"error":{"code":")") + code +
            R"(","message":"El puente no pudo completar la solicitud.","retryable":false,"operationId":null}})";
        reply(r.data(), static_cast<DWORD>(r.size()));
    }
    void one(std::vector<uint8_t>& buf) {
        uint32_t size{};
        if (!transfer(false, &size, sizeof size, 1500) || !size || size > AC_MAX_JSON)
            return;
        std::array<uint8_t, 64> provided{};
        if (!transfer(false, provided.data(), static_cast<DWORD>(provided.size()), 1000))
            return;
        unsigned diff = 0;
        for (size_t i = 0; i < provided.size(); ++i)
            diff |= provided[i] ^ key[i];
        SecureZeroMemory(provided.data(), provided.size());
        // Consume the bounded frame even for a rejected credential. Otherwise
        // reply() could mistake the first JSON byte for the client's ACK.
        if (!transfer(false, buf.data(), size, 2500))
            return;
        if (diff) {
            error("FORBIDDEN");
            return;
        }
        if (++lastId == 0) {
            SetEvent(stop);
            return;
        }
        const uint64_t id = lastId;
        AcCode rc = host.post(host.host, id, buf.data(), size);
        if (rc != AC_OK) {
            error(rc == AC_FULL      ? "CAPACITY"
                  : rc == AC_INVALID ? "BAD_REQUEST"
                  : rc == AC_BUSY    ? "BUSY"
                                     : "DISCONNECTED");
            return;
        }
        Sleeper sleep;
        auto end = GetTickCount64() + 8000;
        while (remaining(end) > 0) {
            uint32_t len = 0;
            uint64_t rid = 0;
            rc = host.read_next(host.host, &rid, buf.data(), AC_MAX_JSON, &len);
            if (rc == AC_OK) {
                if (len == 0 || len > AC_MAX_JSON) {
                    error("ENGINE_ERROR");
                    return;
                }
                // Late responses from a timed-out caller are never delivered to another client.
                if (rid == id) {
                    reply(buf.data(), len);
                    return;
                }
                if (WaitForSingleObject(stop, 0) != WAIT_TIMEOUT)
                    return;
                continue;
            }
            if (rc != AC_EMPTY && rc != AC_BUSY) {
                error("DISCONNECTED");
                return;
            }
            if (sleep.interrupted(stop, 2))
                return;
        }
        error("TIMEOUT");
    }
    void serve() {
        std::vector<uint8_t> buf(AC_MAX_JSON);
        while (WaitForSingleObject(stop, 0) == WAIT_TIMEOUT) {
            if (connect())
                one(buf);
            DisconnectNamedPipe(pipe);
        }
    }
};
AcCode AC_CALL quiesce(void* p, uint32_t timeout) {
    if (!p)
        return AC_INVALID;
    return static_cast<Bridge*>(p)->shutdown(timeout);
}
void AC_CALL release(void* p) {
    auto* b = static_cast<Bridge*>(p);
    if (b && b->shutdown(0) == AC_OK)
        delete b;
}
} // namespace
extern "C" AC_API AcCode AC_CALL ac_bridge_open_0(const AcHost01* h, AcBridge01* out) {
    if (!h || !out || h->size < sizeof(AcHost01) || out->size < sizeof(AcBridge01))
        return AC_INVALID;
    if (h->major != AC_ABI_MAJOR || h->minor != AC_ABI_MINOR || out->major != AC_ABI_MAJOR ||
        out->minor != AC_ABI_MINOR)
        return AC_VERSION;
    if (!h->host || !h->session_id || !h->post || !h->read_next || ((h->capabilities & AC_CAP_CLOCK) && !h->clock_next))
        return AC_INVALID;
    if (!(h->capabilities & AC_CAP_SERVICES) ||
        ((h->capabilities & AC_CAP_OUTPUT) && !(h->capabilities & AC_CAP_CLOCK)))
        return AC_UNSUPPORTED;
    try {
        auto b = std::make_unique<Bridge>(*h);
        if (!b->start())
            return AC_FAILURE;
        *out = {sizeof(AcBridge01), AC_ABI_MAJOR, AC_ABI_MINOR, b.release(), quiesce, release};
        return AC_OK;
    } catch (...) {
        return AC_FAILURE;
    }
}
