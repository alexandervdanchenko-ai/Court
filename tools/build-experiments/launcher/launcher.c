/*
 * ЭКСПЕРИМЕНТ W3-A1: прототип постоянного запускателя CourtMonitor (план оптимизации, раздел 7.1, требования 1-12).
 * Только ветка perf/w3a1; в продукт не вливается. Решение о внедрении - контрольная точка K1, внедрение - W3-A2.
 *
 * Что делает:
 *   1. читает указатель активной версии - файл "current" рядом с собой (UTF-8, одна строка: путь к exe версии
 *      относительно папки запускателя, например versions\v1\CourtMonitor-v1.exe); указатель переключается
 *      атомарно (запись во временный файл и MoveFileEx с заменой);
 *   2. запускает exe версии с той же командной строкой (всё после argv[0] передаётся без разбора), тем же
 *      рабочим каталогом и окружением; добавляет COURTMON_LAUNCHER=<путь запускателя> (признак «запущен
 *      запускателем», раздел 7.1 «Переходный выпуск»);
 *   3. stdin, stdout, stderr передаются ДОЧЕРНЕМУ процессу по наследованию (STARTF_USESTDHANDLES и
 *      PROC_THREAD_ATTRIBUTE_HANDLE_LIST - наследуются только эти описатели); запускатель сам ничего не читает и
 *      не пишет в канал протокола MCP (требования 2 и 8);
 *   4. дочерний процесс создаётся приостановленным, включается в Job Object с JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
 *      (завершение запускателя любым способом закрывает описатель задания и завершает всё дерево: загрузчик onefile
 *      и его дочерний процесс) и JOB_OBJECT_LIMIT_BREAKAWAY_OK (программа может явно вывести из задания процессы,
 *      которые должны пережить её: новая копия при обновлении, индексатор kensaku в трее - флаг
 *      CREATE_BREAKAWAY_FROM_JOB, это задача W3-A2);
 *   5. ждёт завершения и возвращает его код завершения (требование 3).
 * Не делает (прототип): проверку целостности версии, удаление старых версий, откат, журнал. Ошибки запускателя -
 * коды 90-99 (без вывода в stdout: он принадлежит протоколу).
 *
 * Сборка без CRT (малый файл, без зависимостей от vcruntime):
 *   cl /nologo /O1 /GS- /W4 launcher.c /link /SUBSYSTEM:WINDOWS /ENTRY:entry /NODEFAULTLIB kernel32.lib
 * Подсистема WINDOWS - как у CourtMonitor.exe (--windowed): Claude Desktop не создаёт окно консоли, а каналы
 * stdio, переданные родителем, доступны через GetStdHandle.
 */
#define WIN32_LEAN_AND_MEAN
#define UNICODE
#define _UNICODE
#include <windows.h>

/* без CRT: компилятор сам может вставить вызовы memset и memcpy (обнуление структур, копирование в циклах) */
#pragma function(memset)
void *__cdecl memset(void *dst, int c, size_t n)
{
    volatile unsigned char *p = (volatile unsigned char *)dst;
    while (n--) *p++ = (unsigned char)c;
    return dst;
}

#pragma function(memcpy)
void *__cdecl memcpy(void *dst, const void *src, size_t n)
{
    volatile unsigned char *d = (volatile unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    while (n--) *d++ = *s++;
    return dst;
}

#define EXIT_NO_POINTER   90
#define EXIT_BAD_POINTER  91
#define EXIT_CREATE_FAIL  92
#define EXIT_NO_MEMORY    93
#define EXIT_WAIT_FAIL    94

static HANDLE g_heap;

static void *alloc(SIZE_T n) { return HeapAlloc(g_heap, HEAP_ZERO_MEMORY, n); }

static SIZE_T wlen(const wchar_t *s) { SIZE_T n = 0; while (s[n]) n++; return n; }

static void wcopy(wchar_t *dst, const wchar_t *src, SIZE_T n) { memcpy(dst, src, n * sizeof(wchar_t)); }

/* Пропуск argv[0] по правилам CommandLineToArgvW для имени программы: в кавычках - до закрывающей кавычки,
 * иначе - до пробела или табуляции. Остаток передаётся дочернему процессу без изменений. */
static const wchar_t *skip_arg0(const wchar_t *p)
{
    if (*p == L'"') {
        p++;
        while (*p && *p != L'"') p++;
        if (*p) p++;
    } else {
        while (*p && *p != L' ' && *p != L'\t') p++;
    }
    while (*p == L' ' || *p == L'\t') p++;
    return p;
}

/* Папка запускателя с завершающей обратной косой чертой; длина в символах. */
static wchar_t *self_dir(wchar_t **self_path, SIZE_T *dir_len)
{
    DWORD cap = 1024, n;
    wchar_t *buf;
    for (;;) {
        buf = (wchar_t *)alloc(cap * sizeof(wchar_t));
        if (!buf) return NULL;
        n = GetModuleFileNameW(NULL, buf, cap);
        if (n == 0) return NULL;
        if (n < cap - 1) break;
        HeapFree(g_heap, 0, buf);
        cap *= 2;
        if (cap > 65536) return NULL;
    }
    *self_path = buf;
    while (n > 0 && buf[n - 1] != L'\\' && buf[n - 1] != L'/') n--;
    *dir_len = n;
    return buf;
}

/* Читает указатель "current" (UTF-8) и возвращает полный путь к exe версии: <папка запускателя>\<указатель>. */
static int read_pointer(const wchar_t *dir, SIZE_T dir_len, wchar_t **target)
{
    wchar_t *pointer_path = (wchar_t *)alloc((dir_len + 16) * sizeof(wchar_t));
    HANDLE f;
    char raw[2048];
    DWORD got = 0;
    int wn, start = 0, end;
    wchar_t *rel, *full;
    if (!pointer_path) return EXIT_NO_MEMORY;
    wcopy(pointer_path, dir, dir_len);
    wcopy(pointer_path + dir_len, L"current", 8);
    f = CreateFileW(pointer_path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL,
                    OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) return EXIT_NO_POINTER;
    if (!ReadFile(f, raw, sizeof(raw) - 1, &got, NULL)) { CloseHandle(f); return EXIT_NO_POINTER; }
    CloseHandle(f);
    end = (int)got;
    if (end >= 3 && (unsigned char)raw[0] == 0xEF && (unsigned char)raw[1] == 0xBB && (unsigned char)raw[2] == 0xBF)
        start = 3;                                         /* метка порядка байтов UTF-8 */
    while (end > start && (raw[end - 1] == '\r' || raw[end - 1] == '\n' || raw[end - 1] == ' ' || raw[end - 1] == '\t'))
        end--;
    if (end <= start) return EXIT_BAD_POINTER;
    wn = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, raw + start, end - start, NULL, 0);
    if (wn <= 0) return EXIT_BAD_POINTER;
    rel = (wchar_t *)alloc(((SIZE_T)wn + 1) * sizeof(wchar_t));
    if (!rel) return EXIT_NO_MEMORY;
    MultiByteToWideChar(CP_UTF8, 0, raw + start, end - start, rel, wn);
    /* указатель - только относительный путь внутри папки запускателя: без диска, корня и ".." */
    {
        int i;
        if (rel[0] == L'\\' || rel[0] == L'/' || (wn > 1 && rel[1] == L':')) return EXIT_BAD_POINTER;
        for (i = 0; i + 1 < wn; i++)
            if (rel[i] == L'.' && rel[i + 1] == L'.') return EXIT_BAD_POINTER;
    }
    full = (wchar_t *)alloc((dir_len + (SIZE_T)wn + 1) * sizeof(wchar_t));
    if (!full) return EXIT_NO_MEMORY;
    wcopy(full, dir, dir_len);
    wcopy(full + dir_len, rel, (SIZE_T)wn);
    *target = full;
    return 0;
}

static BOOL valid(HANDLE h) { return h != NULL && h != INVALID_HANDLE_VALUE; }

int run(void)
{
    wchar_t *self_path = NULL, *target = NULL, *cmd;
    SIZE_T dir_len = 0, tlen, alen;
    const wchar_t *args;
    wchar_t *dir;
    int rc;
    HANDLE job, std[3], inherit[3];
    DWORD n_inherit = 0, code = 0;
    int i, j;
    STARTUPINFOEXW si;
    PROCESS_INFORMATION pi;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION jl;
    SIZE_T attr_size = 0;
    LPPROC_THREAD_ATTRIBUTE_LIST attrs = NULL;
    DWORD flags = CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT;

    g_heap = GetProcessHeap();
    dir = self_dir(&self_path, &dir_len);
    if (!dir) return EXIT_NO_MEMORY;
    rc = read_pointer(dir, dir_len, &target);
    if (rc) return rc;

    /* командная строка: "<exe версии>" <аргументы как есть> */
    args = skip_arg0(GetCommandLineW());
    tlen = wlen(target);
    alen = wlen(args);
    cmd = (wchar_t *)alloc((tlen + alen + 4) * sizeof(wchar_t));
    if (!cmd) return EXIT_NO_MEMORY;
    cmd[0] = L'"';
    wcopy(cmd + 1, target, tlen);
    cmd[tlen + 1] = L'"';
    if (alen) {
        cmd[tlen + 2] = L' ';
        wcopy(cmd + tlen + 3, args, alen);
    }

    SetEnvironmentVariableW(L"COURTMON_LAUNCHER", self_path);

    /* Job Object: дерево процессов версии завершается вместе с запускателем */
    job = CreateJobObjectW(NULL, NULL);
    if (job) {
        memset(&jl, 0, sizeof(jl));
        jl.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_BREAKAWAY_OK;
        SetInformationJobObject(job, JobObjectExtendedLimitInformation, &jl, sizeof(jl));
    }

    memset(&si, 0, sizeof(si));
    si.StartupInfo.cb = sizeof(si);
    std[0] = GetStdHandle(STD_INPUT_HANDLE);
    std[1] = GetStdHandle(STD_OUTPUT_HANDLE);
    std[2] = GetStdHandle(STD_ERROR_HANDLE);
    for (i = 0; i < 3; i++) {
        BOOL dup = FALSE;
        if (!valid(std[i])) continue;
        /* описатель, полученный от родителя, должен быть наследуемым; без этого CreateProcess его не передаст */
        SetHandleInformation(std[i], HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT);
        for (j = 0; j < (int)n_inherit; j++) if (inherit[j] == std[i]) dup = TRUE;
        if (!dup) inherit[n_inherit++] = std[i];
    }
    if (n_inherit) {
        si.StartupInfo.dwFlags |= STARTF_USESTDHANDLES;
        si.StartupInfo.hStdInput = std[0];
        si.StartupInfo.hStdOutput = std[1];
        si.StartupInfo.hStdError = std[2];
        InitializeProcThreadAttributeList(NULL, 1, 0, &attr_size);
        attrs = (LPPROC_THREAD_ATTRIBUTE_LIST)alloc(attr_size);
        if (attrs && InitializeProcThreadAttributeList(attrs, 1, 0, &attr_size) &&
            UpdateProcThreadAttribute(attrs, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, inherit,
                                      n_inherit * sizeof(HANDLE), NULL, NULL)) {
            si.lpAttributeList = attrs;
            flags |= EXTENDED_STARTUPINFO_PRESENT;
        }
    }

    memset(&pi, 0, sizeof(pi));
    if (!CreateProcessW(target, cmd, NULL, NULL, n_inherit ? TRUE : FALSE, flags, NULL, NULL,
                        &si.StartupInfo, &pi))
        return EXIT_CREATE_FAIL;
    if (job && !AssignProcessToJobObject(job, pi.hProcess)) {
        /* вложенное задание запрещено окружением: процесс работает без Job Object (сироты возможны) */
        CloseHandle(job);
        job = NULL;
    }
    ResumeThread(pi.hThread);
    CloseHandle(pi.hThread);
    /* свои копии stdio запускателю не нужны: канал закрывается, когда его закрывает дочерний процесс */
    if (WaitForSingleObject(pi.hProcess, INFINITE) != WAIT_OBJECT_0) return EXIT_WAIT_FAIL;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess);
    if (attrs) DeleteProcThreadAttributeList(attrs);
    return (int)code;                 /* описатель задания закроется при выходе - KILL_ON_JOB_CLOSE */
}

void entry(void)
{
    ExitProcess((UINT)run());
}
