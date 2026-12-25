/* Three instances of the same freshly built disposable x64 EXE only. */
#define _WIN32_WINNT 0x0A00
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>
#include "identity.h"
#include "mapped.h"
#include "fixture_signature.h"

#define LIMIT 10000u
#define ID(h) ((unsigned long long)(ULONG_PTR)(h))
enum fault { CLEAN, OLD_BEFORE, OLD_AFTER, NEW_BEFORE, NEW_AFTER, OLD_WITH_WRITER };
enum inherited { INPUT_PIPE, ASSIGN_JOB, REPORT_PIPE, WRITER, YIELD_OLD, DRAINED, FINISH, NOLD };
struct offer { HANDLE writer, ready; };

static void drop(HANDLE *h)
{
    if (*h && *h != INVALID_HANDLE_VALUE) CloseHandle(*h);
    *h = NULL;
}

static BOOL send_exact(HANDLE out, const void *buf, DWORD bytes)
{
    DWORD n;
    return WriteFile(out, buf, bytes, &n, NULL) && n == bytes;
}

static BOOL receive(HANDLE in, void *buf, DWORD bytes)
{
    ULONGLONG until = GetTickCount64() + LIMIT;
    DWORD n;
    do {
        if (!PeekNamedPipe(in, NULL, 0, NULL, &n, NULL)) return FALSE;
        if (n >= bytes) return ReadFile(in, buf, bytes, &n, NULL) && n == bytes;
        Sleep(5);
    } while (GetTickCount64() < until);
    return FALSE;
}

static BOOL launch(HANDLE job, HANDLE *list, DWORD count, PROCESS_INFORMATION *pi)
{
    wchar_t image[32768], cmd[512];
    STARTUPINFOEXW si = {0};
    SIZE_T size = 0;
    BOOL ok = FALSE;
    DWORD n = GetModuleFileNameW(NULL, image, ARRAYSIZE(image));
    if (!n || n >= ARRAYSIZE(image)) return FALSE;
    int pos = swprintf_s(cmd, ARRAYSIZE(cmd), L"fixture %ls", count == 1 ? L"--new" : L"--old");
    for (DWORD i = 0; i < count; ++i) {
        if (pos < 0) return FALSE;
        int add = swprintf_s(cmd + pos, ARRAYSIZE(cmd) - pos, L" %llu", ID(list[i]));
        if (add < 0) return FALSE;
        pos += add;
    }
    si.StartupInfo.cb = sizeof(si);
    if (InitializeProcThreadAttributeList(NULL, 2, 0, &size) ||
        GetLastError() != ERROR_INSUFFICIENT_BUFFER || !size) return FALSE;
    si.lpAttributeList = HeapAlloc(GetProcessHeap(), 0, size);
    if (!si.lpAttributeList) return FALSE;
    if (InitializeProcThreadAttributeList(si.lpAttributeList, 2, 0, &size)) {
        if (UpdateProcThreadAttribute(si.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                list, sizeof(HANDLE)*count, NULL, NULL) &&
            UpdateProcThreadAttribute(si.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST,
                &job, sizeof(job), NULL, NULL))
            ok = CreateProcessW(image, cmd, NULL, NULL, TRUE, CREATE_SUSPENDED |
                CREATE_NO_WINDOW | EXTENDED_STARTUPINFO_PRESENT, NULL, NULL, &si.StartupInfo, pi);
        DeleteProcThreadAttributeList(si.lpAttributeList);
    }
    HeapFree(GetProcessHeap(), 0, si.lpAttributeList);
    return ok;
}

static int old_version(HANDLE *h)
{
    PROCESS_INFORMATION pi = {0};
    if (WaitForSingleObject(h[WRITER], 0) != WAIT_OBJECT_0 ||
        !SetHandleInformation(h[INPUT_PIPE], HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT) ||
        !launch(h[ASSIGN_JOB], h, 1, &pi)) return 11;
    /* Drop temporary assignment capability BEFORE reporting retained handles.
       Only INPUT_PIPE was inherited by the new process. */
    if (!CloseHandle(h[ASSIGN_JOB]) || !CloseHandle(h[INPUT_PIPE]) ||
        !send_exact(h[REPORT_PIPE], &pi, sizeof(pi))) return 12;
    if (WaitForSingleObject(h[YIELD_OLD], LIMIT) != WAIT_OBJECT_0 ||
        !ReleaseMutex(h[WRITER]) || !SetEvent(h[DRAINED])) return 13;
    if (WaitForSingleObject(h[FINISH], LIMIT) != WAIT_OBJECT_0) return 14;
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return 0;
}

static int new_version(HANDLE in)
{
    struct offer offer;
    HANDLE ack, pong, stop;
    if (!receive(in, &offer, sizeof(offer)) ||
        WaitForSingleObject(offer.writer, 0) != WAIT_OBJECT_0 || !SetEvent(offer.ready)) return 21;
    if (!receive(in, &ack, sizeof(ack)) || !SetEvent(ack)) return 22;
    /* Still inert. This challenge exists only after old Job teardown. */
    if (!receive(in, &pong, sizeof(pong)) || !SetEvent(pong)) return 23;
    if (!receive(in, &stop, sizeof(stop)) || WaitForSingleObject(stop, LIMIT) != WAIT_OBJECT_0 ||
        !ReleaseMutex(offer.writer)) return 24;
    return 0;
}

static BOOL policy(HANDLE job, DWORD flags)
{
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION p = {0}, actual = {0};
    p.BasicLimitInformation.LimitFlags = flags;
    return job && SetInformationJobObject(job, JobObjectExtendedLimitInformation, &p, sizeof(p)) &&
        QueryInformationJobObject(job, JobObjectExtendedLimitInformation, &actual, sizeof(actual), NULL) &&
        actual.BasicLimitInformation.LimitFlags == flags;
}

static BOOL verified(PROCESS_INFORMATION *pi, HANDLE job, HANDLE excluded, HANDLE file)
{
    BOOL member = TRUE;
    return verify_peer(pi, job, file) && mapped_peer(pi->hProcess, file) &&
        verify_fixture(file) && (!excluded ||
            (IsProcessInJob(pi->hProcess, excluded, &member) && !member)) &&
        WaitForSingleObject(pi->hProcess, 0) == WAIT_TIMEOUT;
}

static BOOL signal_from(HANDLE process, HANDLE event)
{
    HANDLE pair[2] = { process, event };
    return WaitForMultipleObjects(2, pair, FALSE, LIMIT) == WAIT_OBJECT_0 + 1 &&
           WaitForSingleObject(process, 0) == WAIT_TIMEOUT;
}

static BOOL remote(HANDLE process, HANDLE local, DWORD rights, HANDLE *result)
{
    return DuplicateHandle(GetCurrentProcess(), local, process, result, rights, FALSE, 0);
}

static BOOL issue(HANDLE process, HANDLE out, HANDLE event, DWORD rights)
{
    HANDLE value;
    return remote(process, event, rights, &value) && send_exact(out, &value, sizeof(value));
}

static BOOL exited(HANDLE process, DWORD expected)
{
    DWORD result;
    return WaitForSingleObject(process, LIMIT) == WAIT_OBJECT_0 &&
        GetExitCodeProcess(process, &result) && result == expected;
}

#include "succession_policy.h"

#define MUST(test) do { if (!(test)) { failure = __LINE__; goto cleanup; } } while (0)
#define LIVE(h) (WaitForSingleObject((h), 0) == WAIT_TIMEOUT)
#define VALID_NEW() verified(&next, strict, legacy, file)

static BOOL writer_busy(HANDLE writer)
{
    DWORD result = WaitForSingleObject(writer, 0);
    if (result == WAIT_ABANDONED || result == WAIT_OBJECT_0) ReleaseMutex(writer);
    return result == WAIT_TIMEOUT;
}

/* Probe from another thread: Win32 mutex ownership is recursive. */
static DWORD WINAPI contender(LPVOID gate)
{
    DWORD result = WaitForSingleObject(gate, 0);
    if (result == WAIT_OBJECT_0 || result == WAIT_ABANDONED) ReleaseMutex(gate);
    return result;
}

static BOOL excludes_maintenance(HANDLE gate)
{
    HANDLE probe = CreateThread(NULL, 0, contender, gate, 0, NULL);
    if (!probe) return FALSE;
    DWORD status;
    BOOL ok = WaitForSingleObject(probe, LIMIT) == WAIT_OBJECT_0 &&
              GetExitCodeThread(probe, &status) && status == WAIT_TIMEOUT;
    CloseHandle(probe);
    return ok;
}

/* Negative control only: never load this object as code. */
static BOOL wrong_fixture(HANDLE process)
{
    HANDLE other = CreateFileW(L"unrelated-fixture.tmp", GENERIC_READ | GENERIC_WRITE | DELETE,
        FILE_SHARE_READ, NULL, CREATE_NEW, FILE_FLAG_DELETE_ON_CLOSE, NULL);
    if (other == INVALID_HANDLE_VALUE) return FALSE;
    UCHAR digest[32];
    BOOL ok = send_exact(other, "unrelated", 9) && fixture_hash(other, digest) &&
              fixture_rejected(fixture_public, digest, fixture_sig) &&
              !mapped_peer(process, other);
    return CloseHandle(other) && ok;
}

static BOOL supervise(enum fault mode, HANDLE file)
{
    DWORD failure = 0;
    HANDLE startup = CreateMutexW(NULL, TRUE, NULL);
    BOOL held = startup != NULL;
    PROCESS_INFORMATION old = {0}, next = {0}, from_old = {0};
    HANDLE legacy = CreateJobObjectW(NULL, NULL), strict = CreateJobObjectW(NULL, NULL);
    HANDLE local[NOLD] = {0}, send[NOLD] = {0}, report = NULL, input = NULL;
    HANDLE ready = NULL, ack = NULL, pong = NULL, stop = NULL;
    DWORD rights[NOLD] = {0, JOB_OBJECT_ASSIGN_PROCESS | JOB_OBJECT_QUERY, 0,
        SYNCHRONIZE | MUTEX_MODIFY_STATE, SYNCHRONIZE, EVENT_MODIFY_STATE, SYNCHRONIZE};
    struct offer offer = {0};
    enum succession state = WAIT_READY;
    BOOL pass = FALSE, drained = FALSE, announced = FALSE;
    struct evidence e = {0};
    BOOL replied = FALSE;
    MUST(held && excludes_maintenance(startup));
    MUST(policy(legacy, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK));
    MUST(policy(strict, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE));
    MUST(CreatePipe(&local[INPUT_PIPE], &input, NULL, 0));
    MUST(CreatePipe(&report, &local[REPORT_PIPE], NULL, 0));
    local[ASSIGN_JOB] = strict; /* borrowed */
    local[WRITER] = CreateMutexW(NULL, FALSE, NULL);
    for (int i = YIELD_OLD; i < NOLD; ++i) local[i] = CreateEventW(NULL, TRUE, FALSE, NULL);
    for (int i = 0; i < NOLD; ++i)
        MUST(local[i] && DuplicateHandle(GetCurrentProcess(), local[i], GetCurrentProcess(),
             &send[i], rights[i], TRUE, rights[i] ? 0 : DUPLICATE_SAME_ACCESS));
    MUST(verify_fixture(file) && launch(legacy, send, NOLD, &old));
    for (int i = 0; i < NOLD; ++i) drop(&send[i]);
    drop(&local[INPUT_PIPE]);
    drop(&local[REPORT_PIPE]);
    MUST(verified(&old, legacy, strict, file) && ResumeThread(old.hThread) == 1);
    MUST(receive(report, &from_old, sizeof(from_old)));
    /* Pull only from our own retained broker. Never open by PID. */
    next.dwProcessId = from_old.dwProcessId;
    next.dwThreadId = from_old.dwThreadId;
    MUST(DuplicateHandle(old.hProcess, from_old.hProcess, GetCurrentProcess(),
                         &next.hProcess, 0, FALSE, DUPLICATE_SAME_ACCESS));
    MUST(DuplicateHandle(old.hProcess, from_old.hThread, GetCurrentProcess(),
                         &next.hThread, 0, FALSE, DUPLICATE_SAME_ACCESS));
    MUST(VALID_NEW() && writer_busy(local[WRITER]) && LIVE(old.hProcess));
    if (mode == CLEAN) MUST(wrong_fixture(next.hProcess) && VALID_NEW());
    if (mode == OLD_WITH_WRITER) {
        drop(&legacy);
        MUST(WaitForSingleObject(old.hProcess, 3000) == WAIT_OBJECT_0);
        MUST(WaitForSingleObject(local[WRITER], 0) == WAIT_ABANDONED);
        MUST(ReleaseMutex(local[WRITER]) && VALID_NEW());
        /* A suspended successor is never resumed after an abandoned write. */
        pass = state == WAIT_READY;
        goto cleanup;
    }
    MUST(SetEvent(local[YIELD_OLD]));
    drained = signal_from(old.hProcess, local[DRAINED]);
    MUST(drained && excludes_maintenance(startup) && VALID_NEW());
    ready = CreateEventW(NULL, TRUE, FALSE, NULL);
    MUST(ready && remote(next.hProcess, local[WRITER], SYNCHRONIZE | MUTEX_MODIFY_STATE, &offer.writer));
    MUST(remote(next.hProcess, ready, EVENT_MODIFY_STATE, &offer.ready));
    MUST(send_exact(input, &offer, sizeof(offer)) && ResumeThread(next.hThread) == 1);
    announced = signal_from(next.hProcess, ready);
    MUST(announced && writer_busy(local[WRITER]) && VALID_NEW());
    if (mode == OLD_BEFORE || mode == NEW_BEFORE) {
        HANDLE victim = mode == OLD_BEFORE ? old.hProcess : next.hProcess;
        drop(mode == OLD_BEFORE ? &legacy : &strict);
        MUST(WaitForSingleObject(victim, 3000) == WAIT_OBJECT_0);
        if (mode == OLD_BEFORE) MUST(VALID_NEW());
        else {
            MUST(LIVE(old.hProcess));
            MUST(WaitForSingleObject(local[WRITER], 0) == WAIT_ABANDONED);
            MUST(ReleaseMutex(local[WRITER]));
        }
    }
    e.drained = drained;
    e.old_live = LIVE(old.hProcess);
    e.new_verified = VALID_NEW();
    e.writer_held = mode != NEW_BEFORE && writer_busy(local[WRITER]);
    e.ready = announced;
    if (mode == OLD_BEFORE || mode == NEW_BEFORE) {
        pass = !grant_once(&state, e) && state == BLOCKED;
        goto cleanup;
    }
    MUST(grant_once(&state, e));
    ack = CreateEventW(NULL, TRUE, FALSE, NULL);
    MUST(ack && LIVE(old.hProcess) && issue(next.hProcess, input, ack, EVENT_MODIFY_STATE));
    if (mode == OLD_AFTER) {
        drop(&legacy);
        MUST(WaitForSingleObject(old.hProcess, 3000) == WAIT_OBJECT_0);
    }
    replied = signal_from(next.hProcess, ack);
    MUST(acknowledge(&state, replied, VALID_NEW(), writer_busy(local[WRITER])));
    if (mode == NEW_AFTER) {
        drop(&strict);
        MUST(WaitForSingleObject(next.hProcess, 3000) == WAIT_OBJECT_0 && LIVE(old.hProcess));
        MUST(WaitForSingleObject(local[WRITER], 0) == WAIT_ABANDONED);
        MUST(ReleaseMutex(local[WRITER]));
        pass = !accept_successor(&state, 0, 0, VALID_NEW(), 0) && state == BLOCKED;
        goto cleanup;
    }
    if (mode == CLEAN) {
        MUST(SetEvent(local[FINISH]) && exited(old.hProcess, 0));
        drop(&legacy);
    }
    MUST(VALID_NEW() && writer_busy(local[WRITER]));
    pong = CreateEventW(NULL, TRUE, FALSE, NULL);
    MUST(pong && issue(next.hProcess, input, pong, EVENT_MODIFY_STATE));
    replied = signal_from(next.hProcess, pong);
    MUST(accept_successor(&state, WaitForSingleObject(old.hProcess, 0) == WAIT_OBJECT_0,
                          replied, VALID_NEW(), writer_busy(local[WRITER])));
    MUST(excludes_maintenance(startup) && ReleaseMutex(startup));
    held = FALSE;
    MUST(writer_busy(local[WRITER]) && LIVE(next.hProcess));
    stop = CreateEventW(NULL, TRUE, FALSE, NULL);
    MUST(stop && issue(next.hProcess, input, stop, SYNCHRONIZE) && SetEvent(stop));
    MUST(exited(next.hProcess, 0));
    MUST(WaitForSingleObject(local[WRITER], 0) == WAIT_OBJECT_0 && ReleaseMutex(local[WRITER]));
    pass = TRUE;

cleanup:
    for (int i = 0; i < NOLD; ++i) drop(&send[i]);
    drop(&legacy);
    if (old.hProcess && WaitForSingleObject(old.hProcess, LIMIT) != WAIT_OBJECT_0) pass = FALSE;
    drop(&strict);
    if (next.hProcess && WaitForSingleObject(next.hProcess, LIMIT) != WAIT_OBJECT_0) pass = FALSE;
    for (int i = 0; i < NOLD; ++i) if (i != ASSIGN_JOB) drop(&local[i]);
    drop(&old.hThread); drop(&old.hProcess); drop(&next.hThread); drop(&next.hProcess);
    if (held && !ReleaseMutex(startup)) pass = FALSE;
    drop(&startup);
    drop(&report); drop(&input); drop(&ready); drop(&ack); drop(&pong); drop(&stop);
    printf("case %d state %d line %lu %s\n", mode, state, (unsigned long)failure, pass ? "PASS" : "FAIL");
    return pass;
}

int wmain(int argc, wchar_t **argv)
{
    if (argc == 2 && !wcscmp(argv[1], L"--succession-test")) {
        wchar_t path[32768];
        DWORD n = GetModuleFileNameW(NULL, path, ARRAYSIZE(path));
        if (!n || n >= ARRAYSIZE(path)) return 2;
        HANDLE file = pin_image(path);
        if (file == INVALID_HANDLE_VALUE) return 3;
        BOOL ok = sign_fixture(file);
        for (int i = CLEAN; ok && i <= OLD_WITH_WRITER; ++i)
            ok = supervise((enum fault)i, file);
        destroy_fixture();
        drop(&file);
        return ok ? 0 : 1;
    }
    HANDLE handles[NOLD];
    if (!((argc == 3 && !wcscmp(argv[1], L"--new")) ||
          (argc == NOLD + 2 && !wcscmp(argv[1], L"--old")))) return 4;
    for (int i = 0; i < argc-2; ++i) {
        wchar_t *end;
        DWORD flags;
        handles[i] = (HANDLE)(ULONG_PTR)wcstoull(argv[i+2], &end, 10);
        if (*end || !GetHandleInformation(handles[i], &flags)) return 5;
    }
    return argc == 3 ? new_version(handles[0]) : old_version(handles);
}
