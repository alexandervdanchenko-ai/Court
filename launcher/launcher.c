/*
 * Постоянный запускатель CourtMonitor (план оптимизации, раздел 7.1, вариант Б; контракт
 * docs/perf/wave-3-contracts.md, раздел 5). Основа - прототип W3-A1 (tools/build-experiments/launcher, ветка perf/w3a1).
 *
 * Лежит в корне установки %LOCALAPPDATA%\CourtMonitor\CourtMonitor.exe; на него указывают ярлыки, автозапуск и
 * записи Claude Desktop. Что делает:
 *   1. читает указатель активной версии "current" рядом с собой (UTF-8, одна строка: путь к exe версии
 *      относительно своей папки, versions\<vid>\CourtMonitor-<vid>.exe); если указателя нет, он неверен или exe
 *      версии отсутствует, временно прекращает запуск: только отдельно проверенное восстановление, без previous;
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

/* The TEST launcher source is deliberately non-buildable until native root,
 * reparse/ACL and child ownership are verified. No stable launcher changes. */
#if defined(COURTMON_PERSONAL_TEST_BUILD)
#error Personal test launcher isolation is incomplete; do not build
#define CM_VERSION_PREFIX L"CourtMonitorPersonalTest-"
#define EXIT_TEST_BLOCKED 96
#else
#define CM_VERSION_PREFIX L"CourtMonitor-"
#endif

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
#define EXIT_RECOVERY_REQUIRED 95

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
    if (!starts_ci(rel + last + 1, n - last - 1, CM_VERSION_PREFIX)) return FALSE;
    {
        int vid_len = last - 9;
        int prefix_len = (int)wlen(CM_VERSION_PREFIX);
        int start = last + 1 + prefix_len;
        if (vid_len <= 0 || vid_len > 64 || n != start + vid_len + 4) return FALSE;
        for (i = 0; i < vid_len; i++) {
            wchar_t v = rel[9 + i];
            if (!((v >= L'0' && v <= L'9') || (v >= L'A' && v <= L'Z') ||
                  (v >= L'a' && v <= L'z') || (i > 0 && (v == L'.' || v == L'_' || v == L'-'))))
                return FALSE;
            if (lower(v) != lower(rel[start + i])) return FALSE;
        }
    }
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
    LARGE_INTEGER size;
    int wn, start = 0, end, i;
    wchar_t *rel, *full;
    DWORD attr;
    if (!pointer_path) return EXIT_NO_MEMORY;
    f = CreateFileW(pointer_path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL,
                    OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) return EXIT_NO_POINTER;
    if (!GetFileSizeEx(f, &size) || size.QuadPart <= 0 || size.QuadPart >= (LONGLONG)sizeof(raw) ||
        !ReadFile(f, raw, sizeof(raw) - 1, &got, NULL) || (LONGLONG)got != size.QuadPart) {
        CloseHandle(f); return EXIT_BAD_POINTER;
    }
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
    if (attr == INVALID_FILE_ATTRIBUTES || (attr & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)))
        return EXIT_BAD_POINTER;
    *target = full;
    return 0;
}

/* ---- launch failures: current-only interim hold; no automatic previous ----
 * launch-failures рядом с запускателем: строки ASCII "<vid>\t<pid>\t<код>\t<время unix>\r\n". Запускатель пишет
 * строку, если процесс версии, запущенный по current, завершился быстрее FAST_FAIL_MS с кодом не 0, 1, 2 и не 75
 * (1 и 2 - обычный выход Python с ошибкой: его разбирает сам процесс версии, отличая сбой версии от сбоя окружения;
 * 75 - контролируемый выход при более новой базе). Это сбои загрузчика PyInstaller, исключения Windows, отсутствие
 * DLL - до запуска Python. При FAIL_LIMIT или неизвестной истории запуск временно закрыт до отдельного восстановления. */
#define FAST_FAIL_MS 20000
#define FAIL_LIMIT 3
#define VID_MAX 64

/* vid из полного пути exe версии: ...\versions\<vid>\CourtMonitor-<vid>.exe; ASCII, иначе пусто */
static void vid_of(const wchar_t *target, char *vid)
{
    SIZE_T n = wlen(target), end, beg, i;
    vid[0] = 0;
    end = n;
    while (end > 0 && target[end - 1] != L'\\' && target[end - 1] != L'/') end--;
    if (end == 0) return;
    end--;                                   /* разделитель перед именем файла */
    beg = end;
    while (beg > 0 && target[beg - 1] != L'\\' && target[beg - 1] != L'/') beg--;
    if (end - beg == 0 || end - beg >= VID_MAX) return;
    for (i = beg; i < end; i++) {
        wchar_t c = target[i];
        if (!((c >= L'0' && c <= L'9') || (c >= L'a' && c <= L'z') || (c >= L'A' && c <= L'Z') || c == L'.' ||
              c == L'_' || c == L'-')) { vid[0] = 0; return; }
        vid[i - beg] = (char)c;
    }
    vid[end - beg] = 0;
}

static BOOL field_eq(const char *a, int an, const char *b)
{
    int i;
    for (i = 0; i < an; i++) if (!b[i] || a[i] != b[i]) return FALSE;
    return b[an] == 0;
}

/* Сколько разных pid подряд (с конца файла) упали при запуске версии vid. */
static int count_failures(const char *vid)
{
    wchar_t *path = wjoin(g_dir, g_dir_len, L"launch-failures");
    static char buf[8192];
    char pids[8][16];
    int npids = 0, got_n, pos, k;
    HANDLE f;
    DWORD got = 0, err;
    LARGE_INTEGER size, off;
    BOOL truncated = FALSE;
    if (!path || !vid[0]) return -1;
    f = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING,
                    FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) {
        err = GetLastError();
        return err == ERROR_FILE_NOT_FOUND ? 0 : -1;
    }
    if (!GetFileSizeEx(f, &size)) { CloseHandle(f); return -1; }
    off.QuadPart = 0;
    if (size.QuadPart > (LONGLONG)(sizeof(buf) - 1)) {
        truncated = TRUE;
        off.QuadPart = size.QuadPart - (LONGLONG)(sizeof(buf) - 1);
        if (!SetFilePointerEx(f, off, NULL, FILE_BEGIN)) { CloseHandle(f); return -1; }
    }
    if (!ReadFile(f, buf, sizeof(buf) - 1, &got, NULL) ||
        (LONGLONG)got != size.QuadPart - off.QuadPart) { CloseHandle(f); return -1; }
    CloseHandle(f);
    if (got && buf[got - 1] != '\n') return -1;
    got_n = (int)got;
    pos = got_n;
    while (pos > 0) {
        int end = pos, beg, t1, t2, t3, i, dup = 0;
        while (end > 0 && (buf[end - 1] == '\r' || buf[end - 1] == '\n')) end--;
        if (end == 0) break;
        beg = end;
        while (beg > 0 && buf[beg - 1] != '\n') beg--;
        pos = beg;
        t1 = beg; while (t1 < end && buf[t1] != '\t') t1++;
        t2 = t1 + 1; while (t2 < end && buf[t2] != '\t') t2++;
        t3 = t2 + 1; while (t3 < end && buf[t3] != '\t') t3++;
        if (truncated && beg == 0) return -1; /* series not fully known */
        if (t1 >= end || t2 >= end || t3 >= end || t1 == beg || t2 == t1 + 1 ||
            t3 == t2 + 1 || t3 + 1 == end) return -1;
        for (i = t1 + 1; i < t2; i++) if (buf[i] < '0' || buf[i] > '9') return -1;
        for (i = t3 + 1; i < end; i++) if (buf[i] < '0' || buf[i] > '9') return -1;
        if (!(t3 - t2 == 3 && buf[t2 + 1] == 'p' && buf[t2 + 2] == 'y')) {
            i = t2 + 1;
            if (buf[i] == '-') i++;
            if (i == t3) return -1;
            for (; i < t3; i++) if (buf[i] < '0' || buf[i] > '9') return -1;
        }
        if (!field_eq(buf + beg, t1 - beg, vid)) break;
        if ((t3 - t2 - 1 == 1 && (buf[t2 + 1] == '0')) || (t3 - t2 - 1 == 2 && buf[t2 + 1] == '7' && buf[t2 + 2] == '5'))
            continue;                                    /* 0 и 75 - не сбой */
        if (t2 - t1 - 1 <= 0 || t2 - t1 - 1 >= 16) return -1;
        for (k = 0; k < npids; k++) {
            for (i = 0; i < t2 - t1 - 1 && pids[k][i] == buf[t1 + 1 + i]; i++) {}
            if (i == t2 - t1 - 1 && pids[k][i] == 0) dup = 1;
        }
        if (!dup && npids < 8) {
            for (i = 0; i < t2 - t1 - 1; i++) pids[npids][i] = buf[t1 + 1 + i];
            pids[npids][i] = 0;
            npids++;
        }
    }
    return npids;
}

static int put_num(char *line, int n, unsigned long long v)
{
    char num[24];
    int i = 0;
    do { num[i++] = (char)('0' + v % 10); v /= 10; } while (v && i < 23);
    while (i) line[n++] = num[--i];
    return n;
}

static void record_failure(const char *vid, DWORD pid, DWORD code)
{
    wchar_t *path = wjoin(g_dir, g_dir_len, L"launch-failures");
    char line[160];
    int n = 0, i;
    HANDLE f;
    DWORD written;
    FILETIME ft;
    ULARGE_INTEGER t;
    if (!path || !vid[0]) return;
    for (i = 0; vid[i] && n < VID_MAX; i++) line[n++] = vid[i];
    line[n++] = '\t';
    n = put_num(line, n, pid);
    line[n++] = '\t';
    n = put_num(line, n, code);
    line[n++] = '\t';
    GetSystemTimeAsFileTime(&ft);
    t.LowPart = ft.dwLowDateTime;
    t.HighPart = ft.dwHighDateTime;
    n = put_num(line, n, (t.QuadPart - 116444736000000000ULL) / 10000000ULL);
    line[n++] = '\r'; line[n++] = '\n';
    f = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_ALWAYS,
                    FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) return;
    WriteFile(f, line, (DWORD)n, &written, NULL);
    CloseHandle(f);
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
    BOOL from_current = FALSE;
    char vid[VID_MAX];
    ULONGLONG started;

#if defined(COURTMON_PERSONAL_TEST_BUILD)
    /* Secondary fail-closed guard before file reads, logs and process creation. */
    return EXIT_TEST_BLOCKED;
#endif
    g_heap = GetProcessHeap();
    self = self_path();
    if (!self) return EXIT_NO_MEMORY;
    vid[0] = 0;
    rc = read_pointer(L"current", &target);
    if (rc) {
        log_error("current unusable; offline verified recovery required, no fallback", rc, 0);
        return rc;
    }
    from_current = TRUE;
    vid_of(target, vid);
    if (!vid[0]) {
        log_error("current identity invalid; offline verified recovery required", EXIT_BAD_POINTER, 0);
        return EXIT_BAD_POINTER;
    }
    rc = count_failures(vid);
    if (rc < 0 || rc >= FAIL_LIMIT) {
        log_error("current startup history unknown/failing; offline verified recovery required",
                  EXIT_RECOVERY_REQUIRED, 0);
        return EXIT_RECOVERY_REQUIRED;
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
    started = GetTickCount64();
    ResumeThread(pi.hThread);
    CloseHandle(pi.hThread);
    if (attrs) DeleteProcThreadAttributeList(attrs);
    if (WaitForSingleObject(pi.hProcess, INFINITE) != WAIT_OBJECT_0) {
        log_error("WaitForSingleObject failed", EXIT_WAIT_FAIL, GetLastError());
        return EXIT_WAIT_FAIL;
    }
    GetExitCodeProcess(pi.hProcess, &code);
    if (from_current && GetTickCount64() - started < FAST_FAIL_MS && code != 0 && code != 1 && code != 2 &&
        code != 75)
        record_failure(vid, pi.dwProcessId, code);       /* сбой до или сразу после запуска Python (раздел 11.5) */
    CloseHandle(pi.hProcess);
    return (int)code;                 /* описатель задания закроется при выходе - KILL_ON_JOB_CLOSE */
}

void entry(void)
{
    ExitProcess((UINT)run());
}
