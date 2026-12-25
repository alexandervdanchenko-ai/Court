#ifndef COURTMON_TEST_HANDOFF_IDENTITY_H
#define COURTMON_TEST_HANDOFF_IDENTITY_H

/* Windows 10 lab only. Caller supplies a trusted absolute image path and
 * protects its parent directories. Keep this non-inheritable handle open
 * from before CreateProcessW through admission. Identity is not signature
 * verification or proof of the contents of the mapped image section. */
static HANDLE pin_image(const wchar_t *path)
{
    HANDLE file;
    BY_HANDLE_FILE_INFORMATION info;
    if (!path || !*path) return INVALID_HANDLE_VALUE;
    file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                       FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (file == INVALID_HANDLE_VALUE) return INVALID_HANDLE_VALUE;
    if (GetFileType(file) != FILE_TYPE_DISK ||
        !GetFileInformationByHandle(file, &info) ||
        (info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT))) {
        CloseHandle(file);
        return INVALID_HANDLE_VALUE;
    }
    return file;
}

/* Use the original process/thread handles, never reopen by numeric ID.
 * A timeout is the only acceptable zero-time wait result. */
static BOOL verify_peer(const PROCESS_INFORMATION *pi, HANDLE job, HANDLE pinned)
{
    FILE_ID_INFO expected, actual;
    BOOL member = FALSE, match = FALSE;
    DWORD length = 32768;
    wchar_t *path;
    HANDLE image;
    size_t i;

    if (!pi || !pi->dwProcessId || !pi->dwThreadId ||
        !pi->hProcess || pi->hProcess == INVALID_HANDLE_VALUE ||
        !pi->hThread || pi->hThread == INVALID_HANDLE_VALUE ||
        !job || job == INVALID_HANDLE_VALUE || !pinned || pinned == INVALID_HANDLE_VALUE ||
        GetProcessId(pi->hProcess) != pi->dwProcessId ||
        GetThreadId(pi->hThread) != pi->dwThreadId ||
        GetProcessIdOfThread(pi->hThread) != pi->dwProcessId ||
        WaitForSingleObject(pi->hProcess, 0) != WAIT_TIMEOUT ||
        WaitForSingleObject(pi->hThread, 0) != WAIT_TIMEOUT ||
        !IsProcessInJob(pi->hProcess, job, &member) || !member ||
        !GetFileInformationByHandleEx(pinned, FileIdInfo, &expected, (DWORD)sizeof(expected)))
        return FALSE;

    path = (wchar_t *)HeapAlloc(GetProcessHeap(), 0, length * sizeof(*path));
    if (!path) return FALSE;
    if (QueryFullProcessImageNameW(pi->hProcess, 0, path, &length) &&
        length > 0 && length < 32768 && path[length] == L'\0') {
        image = pin_image(path);
        if (image != INVALID_HANDLE_VALUE) {
            if (GetFileInformationByHandleEx(image, FileIdInfo, &actual, (DWORD)sizeof(actual)) &&
                expected.VolumeSerialNumber == actual.VolumeSerialNumber) {
                for (i = 0; i < sizeof(expected.FileId.Identifier); ++i) {
                    if (expected.FileId.Identifier[i] != actual.FileId.Identifier[i]) break;
                }
                match = (i == sizeof(expected.FileId.Identifier));
            }
            CloseHandle(image);
        }
    }
    HeapFree(GetProcessHeap(), 0, path);
    return match && WaitForSingleObject(pi->hProcess, 0) == WAIT_TIMEOUT &&
           WaitForSingleObject(pi->hThread, 0) == WAIT_TIMEOUT;
}

#endif
