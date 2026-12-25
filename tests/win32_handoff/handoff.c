/* Windows 10+ x64 disposable self-spawn only. No application or data access. */
#define _WIN32_WINNT 0x0A00
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>
#include "identity.h"
#include "protocol.h"

enum { SIGNAL_READY, WAIT_GRANT, WAIT_DRAIN, WRITER, CHANNEL, COUNT };
enum scenario { NORMAL, EARLY_EXIT, REFUSE_JOB, CLOSE_JOB, NO_ACK, BUSY, WRONG_THREAD, WRONG_IMAGE, STALL };
#define WAIT_MS 8000u
#define NUM(h) ((unsigned long long)(ULONG_PTR)(h))

struct run {
    PROCESS_INFORMATION pi;
    HANDLE image, job, startup, ack, canary, send, source[COUNT], child[COUNT];
    wchar_t path[32768];
    enum scenario test;
    enum phase last;
    ULONGLONG deadline;
    BOOL injected;
};

static void drop(HANDLE *h)
{
    if (*h && *h != INVALID_HANDLE_VALUE) CloseHandle(*h);
    *h = NULL;
}

static int peer(int argc, wchar_t **argv)
{
    HANDLE h[COUNT], ack = NULL;
    DWORD got, flags;
    if (argc != COUNT + 4 || wcscmp(argv[1], L"--inert-v1")) return 21;
    for (int i = 0; i <= COUNT; ++i) {
        wchar_t *end;
        unsigned long long number = wcstoull(argv[i+3], &end, 10);
        if (!number || *end) return 22;
        HANDLE value = (HANDLE)(ULONG_PTR)number;
        if (i == COUNT) {
            /* The omitted inheritable sentinel must not be inherited. */
            if (GetHandleInformation(value, &flags) && (flags & HANDLE_FLAG_INHERIT)) return 23;
            break;
        }
        if (!GetHandleInformation(value, &flags)) return 24;
        for (int k = 0; k < i; ++k) if (value == h[k]) return 25;
        h[i] = value;
    }
    if (SetEvent(h[WAIT_GRANT]) || GetLastError() != ERROR_ACCESS_DENIED) return 26;
    if (!wcscmp(argv[2], L"exit")) return 31;
    if (WaitForSingleObject(h[WRITER], 0) != WAIT_OBJECT_0) return 32;
    if (!wcscmp(argv[2], L"stall")) {
        WaitForSingleObject(h[WAIT_DRAIN], WAIT_MS);
        return 35;
    }
    if (!SetEvent(h[SIGNAL_READY]) || WaitForSingleObject(h[WAIT_GRANT], WAIT_MS) != WAIT_OBJECT_0)
        return 27;
    /* Only the parent can duplicate the fresh acknowledgement into this peer. */
    if (!ReadFile(h[CHANNEL], &ack, sizeof(ack), &got, NULL) || got != sizeof(ack) || !ack)
        return 28;
    if (!wcscmp(argv[2], L"noack")) return 33;
    if (wcscmp(argv[2], L"normal") || !SetEvent(ack)) return 29;
    CloseHandle(ack);
    /* Inert admission boundary. No DB, file, network or updater operations. */
    if (WaitForSingleObject(h[WAIT_DRAIN], WAIT_MS) != WAIT_OBJECT_0) return 30;
    return ReleaseMutex(h[WRITER]) ? 0 : 34;
}

static int prepare(struct run *r)
{
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION policy = {0};
    SECURITY_ATTRIBUTES inheritable = {sizeof(SECURITY_ATTRIBUTES), NULL, TRUE};
    const DWORD rights[COUNT] = {EVENT_MODIFY_STATE, SYNCHRONIZE, SYNCHRONIZE,
                                 SYNCHRONIZE | MUTEX_MODIFY_STATE, 0};
    DWORD n = GetModuleFileNameW(NULL, r->path, ARRAYSIZE(r->path));
    if (!n || n >= ARRAYSIZE(r->path)) return 0;
    r->image = pin_image(r->path);
    r->job = CreateJobObjectW(NULL, NULL);
    policy.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (r->image == INVALID_HANDLE_VALUE || !r->job ||
        !SetInformationJobObject(r->job, JobObjectExtendedLimitInformation, &policy, sizeof(policy)))
        return 0;
    r->startup = CreateMutexW(NULL, TRUE, NULL);
    r->canary = CreateEventW(&inheritable, TRUE, FALSE, NULL);
    r->ack = CreateEventW(NULL, TRUE, FALSE, NULL);
    if (!r->startup || !r->canary || !r->ack) return 0;
    for (int i = 0; i < WRITER; ++i) r->source[i] = CreateEventW(NULL, TRUE, FALSE, NULL);
    r->source[WRITER] = CreateMutexW(NULL, r->test == BUSY, NULL);
    if (!CreatePipe(&r->source[CHANNEL], &r->send, NULL, 0)) return 0;
    for (int i = 0; i < COUNT; ++i) {
        if (!r->source[i] || !DuplicateHandle(GetCurrentProcess(), r->source[i],
                GetCurrentProcess(), &r->child[i], rights[i], TRUE, i == CHANNEL ? DUPLICATE_SAME_ACCESS : 0)) return 0;
    }
    return 1;
}

static int spawn(struct run *r)
{
    STARTUPINFOEXW si = {0};
    SIZE_T size = 0;
    BOOL ok = FALSE;
    wchar_t cmd[512];
    const wchar_t *mode = r->test == EARLY_EXIT ? L"exit" : r->test == NO_ACK ? L"noack" :
                          r->test == STALL ? L"stall" : L"normal";
    if (swprintf_s(cmd, ARRAYSIZE(cmd), L"lab --inert-v1 %ls %llu %llu %llu %llu %llu %llu",
        mode, NUM(r->child[0]), NUM(r->child[1]), NUM(r->child[2]), NUM(r->child[3]),
        NUM(r->child[4]), NUM(r->canary)) < 0) return 0;
    si.StartupInfo.cb = sizeof(si);
    if (InitializeProcThreadAttributeList(NULL, 2, 0, &size) ||
        GetLastError() != ERROR_INSUFFICIENT_BUFFER || !size) return 0;
    si.lpAttributeList = HeapAlloc(GetProcessHeap(), 0, size);
    if (!si.lpAttributeList) return 0;
    if (InitializeProcThreadAttributeList(si.lpAttributeList, 2, 0, &size)) {
        if (UpdateProcThreadAttribute(si.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                      r->child, sizeof(r->child), NULL, NULL) &&
            UpdateProcThreadAttribute(si.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST,
                                      &r->job, sizeof(r->job), NULL, NULL)) {
            ok = CreateProcessW(r->path, cmd, NULL, NULL, TRUE,
                EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_NO_WINDOW,
                NULL, NULL, &si.StartupInfo, &r->pi);
        }
        DeleteProcThreadAttributeList(si.lpAttributeList);
    }
    HeapFree(GetProcessHeap(), 0, si.lpAttributeList);
    for (int i = 0; i < COUNT; ++i) drop(&r->child[i]);
    drop(&r->source[CHANNEL]);
    return ok != FALSE;
}

static int observed(struct run *r, HANDLE signal)
{
    HANDLE wait[2] = {r->pi.hProcess, signal};
    ULONGLONG now = GetTickCount64();
    if (now >= r->deadline) return 0;
    DWORD result = WaitForMultipleObjects(2, wait, FALSE, (DWORD)(r->deadline - now));
    if (result == WAIT_TIMEOUT && r->test == STALL)
        r->injected = verify_peer(&r->pi, r->job, r->image) &&
                      WaitForSingleObject(r->source[WRITER], 0) == WAIT_TIMEOUT;
    if (result == WAIT_OBJECT_0) {
        DWORD code;
        if (GetExitCodeProcess(wait[0], &code))
            r->injected = (r->test == EARLY_EXIT && code == 31) ||
                          (r->test == BUSY && code == 32) || (r->test == NO_ACK && code == 33);
    }
    return result == WAIT_OBJECT_0 + 1 && WaitForSingleObject(wait[0], 0) == WAIT_TIMEOUT;
}

static int check(struct run *r)
{
    return verify_peer(&r->pi, r->job, r->image) &&
        WaitForSingleObject(r->source[WRITER], 0) == WAIT_TIMEOUT &&
        WaitForSingleObject(r->canary, 0) == WAIT_TIMEOUT && GetTickCount64() < r->deadline;
}

static int step(void *ctx, enum phase phase)
{
    struct run *r = ctx;
    r->last = phase;
    switch (phase) {
    case PREPARE: return prepare(r);
    case SPAWN: return spawn(r);
    case CHECK_SUSPENDED:
        if (!verify_peer(&r->pi, r->job, r->image)) return 0;
        if (r->test == WRONG_THREAD) {
            PROCESS_INFORMATION wrong = r->pi;
            wrong.dwThreadId ^= 1;
            r->injected = !verify_peer(&wrong, r->job, r->image);
            return 0;
        }
        if (r->test == WRONG_IMAGE) {
            /* CREATE_NEW in the disposable build directory only. */
            HANDLE other = CreateFileW(L"identity-negative.tmp", GENERIC_READ | DELETE,
                FILE_SHARE_READ, NULL, CREATE_NEW, FILE_FLAG_DELETE_ON_CLOSE, NULL);
            FILE_ID_INFO other_id;
            if (other != INVALID_HANDLE_VALUE &&
                GetFileInformationByHandleEx(other, FileIdInfo, &other_id, sizeof(other_id)))
                r->injected = !verify_peer(&r->pi, r->job, other);
            drop(&other);
            return 0;
        }
        if (r->test == REFUSE_JOB) {
            HANDLE other = CreateJobObjectW(NULL, NULL);
            if (other) r->injected = !verify_peer(&r->pi, other, r->image);
            drop(&other);
            return 0;
        }
        return 1;
    case RESUME:
        r->deadline = GetTickCount64() + (r->test == STALL ? 2000u : WAIT_MS);
        return ResumeThread(r->pi.hThread) == 1;
    case READY: return observed(r, r->source[SIGNAL_READY]);
    case RECHECK:
        if (!check(r)) return 0;
        if (r->test == CLOSE_JOB) {
            drop(&r->job);
            DWORD code;
            r->injected = WaitForSingleObject(r->pi.hProcess, 3000) == WAIT_OBJECT_0 &&
                          GetExitCodeProcess(r->pi.hProcess, &code) && code != 27;
            return 0;
        }
        return 1;
    case GRANT: {
        HANDLE remote = NULL;
        DWORD sent;
        if (!DuplicateHandle(GetCurrentProcess(), r->ack, r->pi.hProcess, &remote,
                             EVENT_MODIFY_STATE, FALSE, 0)) return 0;
        if (!WriteFile(r->send, &remote, sizeof(remote), &sent, NULL) || sent != sizeof(remote))
            return 0;
        drop(&r->send);
        return check(r) && SetEvent(r->source[WAIT_GRANT]);
    }
    case ACK: return observed(r, r->ack);
    case CHECK_ACK: return check(r);
    case RELEASE_STARTUP: return ReleaseMutex(r->startup) && check(r);
    case DRAIN: return SetEvent(r->source[WAIT_DRAIN]) != FALSE;
    case EXITED: {
        DWORD code;
        return WaitForSingleObject(r->pi.hProcess, WAIT_MS) == WAIT_OBJECT_0 &&
            GetExitCodeProcess(r->pi.hProcess, &code) && code == 0 &&
            WaitForSingleObject(r->source[WRITER], 0) == WAIT_OBJECT_0 &&
            ReleaseMutex(r->source[WRITER]);
    }
    default: return 0;
    }
}

static int run_case(enum scenario test, enum phase expected)
{
    struct run r = {0};
    enum phase state = NEW;
    r.test = test;
    int success = transfer(&state, step, &r);
    drop(&r.job); /* only the private, atomically assigned lab job */
    int stopped = !r.pi.hProcess || WaitForSingleObject(r.pi.hProcess, WAIT_MS) == WAIT_OBJECT_0;
    drop(&r.pi.hThread); drop(&r.pi.hProcess);
    drop(&r.image); drop(&r.startup); drop(&r.ack); drop(&r.canary); drop(&r.send);
    for (int i = 0; i < COUNT; ++i) { drop(&r.source[i]); drop(&r.child[i]); }
    int pass = stopped && r.last == expected &&
        (test == NORMAL ? success && state == DONE : !success && state == HOLD && r.injected);
    printf("case %d phase %d stopped %d %s\n", test, r.last, stopped, pass ? "PASS" : "FAIL");
    return pass;
}

int wmain(int argc, wchar_t **argv)
{
    if (argc > 1 && !wcscmp(argv[1], L"--inert-v1")) return peer(argc, argv);
    if (argc != 2 || wcscmp(argv[1], L"--self-test")) return 2;
    return run_case(NORMAL, EXITED) && run_case(EARLY_EXIT, READY) &&
        run_case(REFUSE_JOB, CHECK_SUSPENDED) && run_case(CLOSE_JOB, RECHECK) &&
        run_case(NO_ACK, ACK) && run_case(BUSY, READY) &&
        run_case(WRONG_THREAD, CHECK_SUSPENDED) && run_case(WRONG_IMAGE, CHECK_SUSPENDED) &&
        run_case(STALL, READY) ? 0 : 1;
}
