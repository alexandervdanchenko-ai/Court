#ifndef COURTMON_TEST_HANDOFF_MAPPED_H
#define COURTMON_TEST_HANDOFF_MAPPED_H

/* Windows 10 x64 self-spawn lab. Does not rely on the child's loader list,
 * which need not exist before ResumeThread. PSAPI v2 uses Kernel32. */
#ifndef PSAPI_VERSION
#define PSAPI_VERSION 2
#endif
#include <psapi.h>
#include <string.h>

/* An additional observation alongside verify_peer, never a replacement.
 * The pinned ordinary file must have an exact NT-name match in a committed
 * MEM_IMAGE region. Reopen through the local pinned DOS path, never through
 * an arbitrary device name obtained from the child. Assume trusted parents.
 * This shows presence, not which image owns the entry point. Windows returns
 * a mapping NAME here, not a handle to its backing section. These snapshots
 * cannot prove section identity, unchanged memory, or absence of other images.
 * No signature check, atomic process freeze or protection from hostile remaps. */
static BOOL mapped_peer(HANDLE process, HANDLE pinned)
{
    enum { CAP = 32768 };
    FILE_ID_INFO expected, actual;
    MEMORY_BASIC_INFORMATION region;
    ULONG_PTR cursor = 0;
    BOOL ok = FALSE;
    DWORD length, n;
    wchar_t *names, *mapped;

    if (!process || process == INVALID_HANDLE_VALUE ||
        !pinned || pinned == INVALID_HANDLE_VALUE ||
        WaitForSingleObject(process, 0) != WAIT_TIMEOUT ||
        !GetFileInformationByHandleEx(pinned, FileIdInfo, &expected, (DWORD)sizeof(expected)))
        return FALSE;
    names = (wchar_t *)HeapAlloc(GetProcessHeap(), 0, 2 * CAP * sizeof(*names));
    if (!names) return FALSE;
    mapped = names + CAP;
    length = GetFinalPathNameByHandleW(pinned, names, CAP, VOLUME_NAME_NT);
    if (!length || length >= CAP) goto done;

    /* Only the small, inert lab process is supported. Refuse on failed
     * queries, address wrap or exhaustion of this defensive walk budget. */
    for (unsigned int i = 0; i < 65536u; ++i) {
        ULONG_PTR base;
        if (VirtualQueryEx(process, (LPCVOID)cursor, &region, sizeof(region)) != sizeof(region))
            break;
        base = (ULONG_PTR)region.BaseAddress;
        if (!region.RegionSize || base + region.RegionSize <= cursor) break;
        cursor = base + region.RegionSize;
        if (region.State != MEM_COMMIT || region.Type != MEM_IMAGE) continue;

        n = GetMappedFileNameW(process, region.BaseAddress, mapped, CAP);
        if (!n || n >= CAP) break;
        if (n != length || memcmp(names, mapped, n * sizeof(*mapped))) continue;

        n = GetFinalPathNameByHandleW(pinned, mapped, CAP, VOLUME_NAME_DOS);
        if (!n || n >= CAP) break;
        HANDLE reopened = pin_image(mapped);
        if (reopened == INVALID_HANDLE_VALUE) break;
        if (GetFileInformationByHandleEx(reopened, FileIdInfo, &actual, (DWORD)sizeof(actual)) &&
            actual.VolumeSerialNumber == expected.VolumeSerialNumber &&
            !memcmp(&actual.FileId, &expected.FileId, sizeof(actual.FileId))) {
            n = GetFinalPathNameByHandleW(reopened, mapped, CAP, VOLUME_NAME_NT);
            ok = n == length && !memcmp(names, mapped, n * sizeof(*mapped)) &&
                 WaitForSingleObject(process, 0) == WAIT_TIMEOUT;
        }
        CloseHandle(reopened);
        break;
    }
done:
    HeapFree(GetProcessHeap(), 0, names);
    return ok;
}

#endif
