/*
 * Постоянный запускатель CourtMonitor (план оптимизации, раздел 7.1, вариант Б; контракт
 * docs/perf/wave-3-contracts.md, раздел 5). Основа - прототип W3-A1 (tools/build-experiments/launcher, ветка perf/w3a1).
 *
 * Лежит в корне установки %LOCALAPPDATA%\CourtMonitor\CourtMonitor.exe; на него указывают ярлыки, автозапуск и
 * записи Claude Desktop. Что делает:
 *   1. читает указатель активной версии "current" рядом с собой (UTF-8, одна строка: путь к exe версии
 *      относительно своей папки, versions\<vid>\CourtMonitor-<vid>.exe); если указателя нет, он неверен или exe
 *      версии отсутствует - указатель "previous" (восстановление после прерванного обновления);
 *   2. запускает exe версии с остатком своей командной строки после argv[0] БЕЗ разбора и изменения (кавычки и
 *      экранирование сохраняются), тем же рабочим каталогом и окружением; добавляет COURTMON_LAUNCHER=<свой путь>
 *      (признак запуска через запускатель);
 *   3. stdin, stdout, stderr передаются по наследованию (STARTF_USESTDHANDLES, PROC_THREAD_ATTRIBUTE_HANDLE_LIST -
 *      наследуются только они); сам запускатель в них ничего не пишет и данные не перекачивает (протокол MCP);
 *   4. процесс версии создаётся приостановленным и включается в Job Object с KILL_ON_JOB_CLOSE (завершение
 *      запускателя любым способом завершает процесс версии - Claude Desktop, остановив коннектор, не оставляет
 *      сирот) и SILENT_BREAKAWAY_OK (процессы, которые создаёт программа: новая копия при обновлении, kensaku,
 *      cloudflared, браузер, документы через os.startfile, - в задание не входят и живут, как прежде);
 *   5. ждёт завершения и возвращает код завершения процесса версии.
 * Собственные ошибки - коды 90-94 и строка в launcher.log рядом с собой (в stdout ничего: он принадлежит протоколу).
 *
 * Сборка без CRT (около 10 КБ, только KERNEL32.dll):
 *   rc /nologo /fo launcher.res launcher.rc
 *   cl /nologo /O1 /GS- /W4 /WX launcher.c launcher.res /link /SUBSYSTEM:WINDOWS /ENTRY:entry /NODEFAULTLIB kernel32.lib
 * Подсистема WINDOWS - как у CourtMonitor-<vid>.exe (--windowed): окно консоли не создаётся, каналы stdio,
 * переданные родителем (Claude Desktop), доступны через GetStdHandle.
 */
#define WIN32_LEAN_AND_MEAN
#define UNICODE
#define _UNICODE
#include <windows.h>

/* без CRT: компилятор сам может вставить вызовы memset и memcpy (обнуление структур, копирование) */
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

#ifndef JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK
#define JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK 0x00001000
#endif

static HANDLE g_heap;
static wchar_t *g_dir;          /* папка запускателя с завершающей \ */
static SIZE_T g_dir_len;

static void *alloc(SIZE_T n) { return HeapAlloc(g_heap, HEAP_ZERO_MEMORY, n); }

static SIZE_T wlen(const wchar_t *s) { SIZE_T n = 0; while (s[n]) n++; return n; }

static void wcopy(wchar_t *dst, const wchar_t *src, SIZE_T n) { memcpy(dst, src, n * sizeof(wchar_t)); }

static wchar_t *wjoin(const wchar_t *a, SIZE_T an, const wchar_t *b)
{
    SIZE_T bn = wlen(b);
    wchar_t *r = (wchar_t *)alloc((an + bn + 1) * sizeof(wchar_t));
    if (!r) return NULL;
    wcopy(r, a, an);
    wcopy(r + an, b, bn);
    return r;
}

/* Строка в launcher.log (ASCII, без CRT): "launcher: <что> code=<код> err=<GetLastError>". Ошибки записи
 * игнорируются: журнал - только для разбора, на работу не влияет. */
static void log_error(const char *what, int code, DWORD err)
{
    char line[256];
    int n = 0, i;
    char num[16];
    wchar_t *path;
    HANDLE f;
    DWORD written;
    unsigned long v;
    if (!g_dir) return;
    path = wjoin(g_dir, g_dir_len, L"launcher.log");
    if (!path) return;
    f = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_ALWAYS,
                    FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) return;
    for (i = 0; what[i] && n < 180; i++) line[n++] = what[i];
    {
        const char *t = " code=";
        for (i = 0; t[i]; i++) line[n++] = t[i];
    }
    v = (unsigned long)code; i = 0;
    do { num[i++] = (char)('0' + v % 10); v /= 10; } while (v && i < 15);
    while (i) line[n++] = num[--i];
    {
        const char *t = " err=";
        for (i = 0; t[i]; i++) line[n++] = t[i];
    }
    v = (unsigned long)err; i = 0;
    do { num[i++] = (char)('0' + v % 10); v /= 10; } while (v && i < 15);
    while (i) line[n++] = num[--i];
    line[n++] = '\r'; line[n++] = '\n';
    WriteFile(f, line, (DWORD)n, &written, NULL);
    CloseHandle(f);
}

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

/* Свой полный путь и папка (с завершающей \). */
static wchar_t *self_path(void)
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
    while (n > 0 && buf[n - 1] != L'\\' && buf[n - 1] != L'/') n--;
    g_dir = (wchar_t *)alloc((n + 1) * sizeof(wchar_t));
    if (!g_dir) return NULL;
    wcopy(g_dir, buf, n);
    g_dir_len = n;
    return buf;
}

static wchar_t lower(wchar_t c) { return (c >= L'A' && c <= L'Z') ? (wchar_t)(c + 32) : c; }

static BOOL starts_ci(const wchar_t *s, int n, const wchar_t *p)
{
    int i;
    for (i = 0; p[i]; i++) if (i >= n || lower(s[i]) != lower(p[i])) return FALSE;
    return TRUE;
}

/* Форма указателя - как в courtmon/layout.py parse_pointer: versions\<vid>\CourtMonitor-<vid>.exe (три части,
 * разделители \ или /, имя файла CourtMonitor-*.exe). Иное (например, evil.exe в корне) не запускается. */
static BOOL pointer_shape(const wchar_t *rel, int n)
{
    int i, seps = 0, last = -1;
    if (!starts_ci(rel, n, L"versions\\") && !starts_ci(rel, n, L"versions/")) return FALSE;
    for (i = 0; i < n; i++) if (rel[i] == L'\\' || rel[i] == L'/') { seps++; last = i; }
    if (seps != 2 || last <= 9 || last + 1 >= n) return FALSE;
    if (!starts_ci(rel + last + 1, n - last - 1, L"CourtMonitor-")) return FALSE;
    return n >= 4 && starts_ci(rel + n - 4, 4, L".exe");
}

/* Читает указатель name (UTF-8) и возвращает полный путь к exe версии: <папка запускателя>\<указатель>.
 * Правила - те же, что в courtmon/layout.py parse_pointer: относительный путь, без диска, корня и "..". */
static int read_pointer(const wchar_t *name, wchar_t **target)
{
    wchar_t *pointer_path = wjoin(g_dir, g_dir_len, name);
    HANDLE f;
    char raw[2048];
    DWORD got = 0;
    int wn, start = 0, end, i;
    wchar_t *rel, *full;
    DWORD attr;
    if (!pointer_path) return EXIT_NO_MEMORY;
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
    while (start < end && (raw[start] == ' ' || raw[start] == '\t')) start++;
    if (end <= start) return EXIT_BAD_POINTER;
    wn = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, raw + start, end - start, NULL, 0);
    if (wn <= 0) return EXIT_BAD_POINTER;
    rel = (wchar_t *)alloc(((SIZE_T)wn + 1) * sizeof(wchar_t));
    if (!rel) return EXIT_NO_MEMORY;
    MultiByteToWideChar(CP_UTF8, 0, raw + start, end - start, rel, wn);
    if (rel[0] == L'\\' || rel[0] == L'/' || (wn > 1 && rel[1] == L':')) return EXIT_BAD_POINTER;
    for (i = 0; i < wn; i++) {
        if (i + 1 < wn && rel[i] == L'.' && rel[i + 1] == L'.') return EXIT_BAD_POINTER;
        if (rel[i] == L':' || rel[i] == L'"' || rel[i] < 32) return EXIT_BAD_POINTER;
    }
    if (!pointer_shape(rel, wn)) return EXIT_BAD_POINTER;
    full = wjoin(g_dir, g_dir_len, rel);
    if (!full) return EXIT_NO_MEMORY;
    attr = GetFileAttributesW(full);
    if (attr == INVALID_FILE_ATTRIBUTES || (attr & FILE_ATTRIBUTE_DIRECTORY)) return EXIT_BAD_POINTER;
    *target = full;
    return 0;
}

static BOOL usable(HANDLE h)
{
    DWORD flags;
    return h != NULL && h != INVALID_HANDLE_VALUE && GetHandleInformation(h, &flags);
}

int run(void)
{
    wchar_t *self, *target = NULL, *cmd;
    SIZE_T tlen, alen;
    const wchar_t *args;
    int rc, i, j;
    HANDLE job, std[3], inherit[3];
    DWORD n_inherit = 0, code = 0;
    STARTUPINFOEXW si;
    PROCESS_INFORMATION pi;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION jl;
    SIZE_T attr_size = 0;
    LPPROC_THREAD_ATTRIBUTE_LIST attrs = NULL;
    DWORD flags = CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT;
    BOOL ok;

    g_heap = GetProcessHeap();
    self = self_path();
    if (!self) return EXIT_NO_MEMORY;
    rc = read_pointer(L"current", &target);
    if (rc) {
        int rc2 = read_pointer(L"previous", &target);
        log_error(rc2 ? "pointer current and previous unusable" : "pointer current unusable, using previous", rc, 0);
        if (rc2) return rc;
    }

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

    SetEnvironmentVariableW(L"COURTMON_LAUNCHER", self);

    job = CreateJobObjectW(NULL, NULL);
    if (job) {
        memset(&jl, 0, sizeof(jl));
        jl.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK;
        if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, &jl, sizeof(jl))) {
            CloseHandle(job);
            job = NULL;
        }
    }

    memset(&si, 0, sizeof(si));
    si.StartupInfo.cb = sizeof(si);
    {
        /* режим показа окна от родителя (ярлык «Свёрнутое в значок» и т. п.; рецензия W3-A1, С6) */
        STARTUPINFOW own;
        memset(&own, 0, sizeof(own));
        own.cb = sizeof(own);
        GetStartupInfoW(&own);
        if (own.dwFlags & STARTF_USESHOWWINDOW) {
            si.StartupInfo.dwFlags |= STARTF_USESHOWWINDOW;
            si.StartupInfo.wShowWindow = own.wShowWindow;
        }
    }
    std[0] = GetStdHandle(STD_INPUT_HANDLE);
    std[1] = GetStdHandle(STD_OUTPUT_HANDLE);
    std[2] = GetStdHandle(STD_ERROR_HANDLE);
    for (i = 0; i < 3; i++) {
        BOOL dup = FALSE;
        if (!usable(std[i])) { std[i] = NULL; continue; }
        /* описатель, полученный от родителя, должен быть наследуемым; иначе CreateProcess его не передаст */
        if (!SetHandleInformation(std[i], HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT)) { std[i] = NULL; continue; }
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
    ok = CreateProcessW(target, cmd, NULL, NULL, n_inherit ? TRUE : FALSE, flags, NULL, NULL,
                        &si.StartupInfo, &pi);
    if (!ok && n_inherit) {
        /* запасной путь: описатели родителя не подошли для списка наследования - запуск без перенаправления */
        log_error("CreateProcess with std handles failed, retry without", EXIT_CREATE_FAIL, GetLastError());
        si.StartupInfo.dwFlags &= ~STARTF_USESTDHANDLES;
        si.lpAttributeList = NULL;
        ok = CreateProcessW(target, cmd, NULL, NULL, FALSE, flags & ~EXTENDED_STARTUPINFO_PRESENT, NULL, NULL,
                            &si.StartupInfo, &pi);
    }
    if (!ok) {
        log_error("CreateProcess failed", EXIT_CREATE_FAIL, GetLastError());
        return EXIT_CREATE_FAIL;
    }
    if (job && !AssignProcessToJobObject(job, pi.hProcess)) {
        /* окружение запретило вложенное задание: процесс работает без Job Object */
        log_error("AssignProcessToJobObject failed", 0, GetLastError());
        CloseHandle(job);
        job = NULL;
    }
    /* право вывести окно на передний план, полученное запускателем от Проводника, передаётся процессу версии:
     * иначе окно при запуске из меню или повторном щелчке открывается позади других или только мигает */
    if (!n_inherit) {
        /* только при запуске без каналов stdio (ярлык, Проводник, автозапуск); серверам MCP это не нужно, и
         * USER32.dll им не загружается: функция берётся динамически, зависимость остаётся только от KERNEL32.dll */
        HMODULE u32 = LoadLibraryW(L"user32.dll");
        if (u32) {
            typedef BOOL (WINAPI *AllowFg)(DWORD);
            AllowFg fn = (AllowFg)GetProcAddress(u32, "AllowSetForegroundWindow");
            if (fn) fn(pi.dwProcessId);
        }
    }
    ResumeThread(pi.hThread);
    CloseHandle(pi.hThread);
    if (attrs) DeleteProcThreadAttributeList(attrs);
    if (WaitForSingleObject(pi.hProcess, INFINITE) != WAIT_OBJECT_0) {
        log_error("WaitForSingleObject failed", EXIT_WAIT_FAIL, GetLastError());
        return EXIT_WAIT_FAIL;
    }
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess);
    return (int)code;                 /* описатель задания закроется при выходе - KILL_ON_JOB_CLOSE */
}

void entry(void)
{
    ExitProcess((UINT)run());
}
