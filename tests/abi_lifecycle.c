/* SPDX-License-Identifier: GPL-3.0-only
 * Exercise the ABI as a plain C11 consumer with no Qt or C++ dependency.
 */
#include "ac_abi_01.h"
#include <stdio.h>
#include <string.h>
#include <windows.h>
#define CHECK(v)                                                                                                       \
    do {                                                                                                               \
        if (!(v)) {                                                                                                    \
            fprintf(stderr, "FAILED line %d: %s (%lu)\n", __LINE__, #v, GetLastError());                               \
            return 1;                                                                                                  \
        }                                                                                                              \
    } while (0)

static AcCode AC_CALL request(void* ctx, uint64_t id, const uint8_t* src, uint32_t size) {
    (void)ctx;
    (void)id;
    (void)src;
    (void)size;
    return AC_FULL;
}
static AcCode AC_CALL receive(void* ctx, uint64_t* id, uint8_t* dst, uint32_t cap, uint32_t* bytes) {
    (void)ctx;
    (void)id;
    (void)dst;
    (void)cap;
    (void)bytes;
    return AC_EMPTY;
}
static AcCode AC_CALL clock_read(void* ctx, AcClock01* dst, uint32_t cap) {
    LARGE_INTEGER qpc, freq;
    LONG* counter = (LONG*)ctx;
    LONG n = InterlockedIncrement(counter);
    if (n > 4)
        return AC_EMPTY;
    if (cap < sizeof(*dst))
        return AC_BUFFER_SMALL;
    QueryPerformanceCounter(&qpc);
    QueryPerformanceFrequency(&freq);
    memset(dst, 0, sizeof(*dst));
    dst->size = sizeof(*dst);
    dst->session_id = 123;
    dst->project_id = n == 1 ? 1 : 2;
    dst->sequence = n == 4 ? 5 : (uint64_t)n;
    dst->qpc_frequency = (uint64_t)freq.QuadPart;
    dst->present_qpc = dst->end_qpc = qpc.QuadPart;
    dst->flags = AC_F_VALID;
    dst->state = AC_STOPPED;
    return AC_OK;
}
int wmain(int argc, wchar_t** argv) {
    wchar_t channel[33], name[128], pipe[128], lock[128];
    CHECK(argc == 2);
    swprintf_s(channel, 33, L"%016llx%016llx", (unsigned long long)GetCurrentProcessId(),
               (unsigned long long)GetTickCount64());
    swprintf_s(name, 128, L"Local\\AudioControl.%ls.clock", channel);
    swprintf_s(lock, 128, L"Local\\AudioControl.%ls.lock", channel);
    swprintf_s(pipe, 128, L"\\\\.\\pipe\\AudioControl.%ls", channel);
    CHECK(SetEnvironmentVariableW(L"AUDIOCONTROL_CHANNEL", channel));
    CHECK(SetEnvironmentVariableW(L"AUDIOCONTROL_TOKEN",
                                  L"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"));
    for (int i = 0; i < 32; ++i) {
        HMODULE lib = LoadLibraryExW(argv[1], NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
        CHECK(lib != NULL);
        FARPROC raw = GetProcAddress(lib, AC_ENTRY);
        CHECK(raw != NULL);
        AcOpen01 open;
        memcpy(&open, &raw, sizeof(open));
        LONG calls = 0;
        AcHost01 h = {sizeof h, AC_ABI_MAJOR, AC_ABI_MINOR, AC_CAP_SERVICES | AC_CAP_CLOCK, 123, &calls,
                      request,  receive,      clock_read};
        AcBridge01 b = {sizeof b, AC_ABI_MAJOR, AC_ABI_MINOR, NULL, NULL, NULL};
        CHECK(open(NULL, &b) == AC_INVALID);
        --h.size;
        CHECK(open(&h, &b) == AC_INVALID);
        ++h.size;
        ++h.major;
        CHECK(open(&h, &b) == AC_VERSION);
        --h.major;
        ++b.minor;
        CHECK(open(&h, &b) == AC_VERSION);
        --b.minor;
        h.capabilities = AC_CAP_SERVICES | AC_CAP_OUTPUT;
        CHECK(open(&h, &b) == AC_UNSUPPORTED);
        h.capabilities = AC_CAP_SERVICES | AC_CAP_CLOCK;
        h.clock_next = NULL;
        CHECK(open(&h, &b) == AC_INVALID);
        h.clock_next = clock_read;
        h.read_next = NULL;
        CHECK(open(&h, &b) == AC_INVALID);
        h.read_next = receive;
        --b.size;
        CHECK(open(&h, &b) == AC_INVALID);
        ++b.size;
        if (i % 2) {
            /* Future callers may append fields. The 0.1 implementation must only touch its prefix. */
            struct { AcHost01 prefix; uint64_t extension; } largerHost = {h, 1234};
            struct { AcBridge01 prefix; uint64_t extension; } largerBridge = {b, 5678};
            largerHost.prefix.size = sizeof largerHost;
            largerHost.prefix.capabilities |= UINT64_C(1) << 55;
            largerBridge.prefix.size = sizeof largerBridge;
            CHECK(open(&largerHost.prefix, &largerBridge.prefix) == AC_OK);
            CHECK(largerHost.extension == 1234 && largerBridge.extension == 5678);
            b = largerBridge.prefix;
        } else {
            CHECK(open(&h, &b) == AC_OK);
        }
        CHECK(b.size == sizeof b && b.bridge && b.release && b.quiesce);
        AcBridge01 duplicate = {sizeof b, AC_ABI_MAJOR, AC_ABI_MINOR, NULL, NULL, NULL};
        CHECK(open(&h, &duplicate) == AC_FAILURE && !duplicate.bridge);
        HANDLE mutex = OpenMutexW(SYNCHRONIZE | MUTEX_MODIFY_STATE, FALSE, lock);
        HANDLE map = OpenFileMappingW(FILE_MAP_READ, FALSE, name);
        CHECK(mutex && map);
        const AcMap01* memory = (const AcMap01*)MapViewOfFile(map, FILE_MAP_READ, 0, 0, sizeof(AcMap01));
        CHECK(memory != NULL);
        int valid = 0;
        for (int j = 0; j < 100 && !valid; ++j) {
            CHECK(WaitForSingleObject(mutex, 200) == WAIT_OBJECT_0);
            if (memory->header.count == 3) {
                CHECK(memory->header.flags == AC_MAP_ALIVE && memory->header.magic == AC_MAP_MAGIC);
                CHECK(memory->header.project_id == 2 && memory->header.session_id == 123);
                CHECK(memory->slots[0].sequence == 2 && memory->slots[2].sequence == 5);
                CHECK((memory->slots[2].flags & AC_F_GAP) != 0);
                valid = 1;
            }
            CHECK(ReleaseMutex(mutex));
            if (!valid)
                Sleep(2);
        }
        CHECK(valid);
        HANDLE client = INVALID_HANDLE_VALUE;
        if (i % 2 == 0) {
            CHECK(WaitNamedPipeW(pipe, 1500));
            client = CreateFileW(pipe, GENERIC_READ | GENERIC_WRITE, 0, NULL, OPEN_EXISTING,
                                 SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION, NULL);
            CHECK(client != INVALID_HANDLE_VALUE);
            DWORD sent = 0;
            CHECK(WriteFile(client, "xx", 2, &sent, NULL) && sent == 2);
        }
        AcCode q = b.quiesce(b.bridge, 0);
        CHECK(q == AC_OK || q == AC_BUSY);
        CHECK(b.quiesce(b.bridge, 2000) == AC_OK);
        LONG atStop = InterlockedCompareExchange(&calls, 0, 0);
        CHECK(memory->header.flags == 0 && memory->header.count == 0);
        b.release(b.bridge);
        CHECK(UnmapViewOfFile(memory));
        CloseHandle(map);
        CloseHandle(mutex);
        if (client != INVALID_HANDLE_VALUE)
            CloseHandle(client);
        CHECK(FreeLibrary(lib));
        CHECK(InterlockedCompareExchange(&calls, 0, 0) == atStop);
    }
    puts("OK: 32 C11 load, negotiate, publish, cancel, quiesce, release and unload cycles");
    return 0;
}
