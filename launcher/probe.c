/*
 * Тестовая программа для проверки запускателя на Windows (tools/packaging/launcher_check.py); в выпуск не входит.
 * Без CRT. Режим - первый аргумент после имени программы (разбор - только первого слова):
 *   args          печатает в stdout свою командную строку целиком
 *   env           печатает значение COURTMON_LAUNCHER
 *   cwd           печатает текущий каталог
 *   echo          копирует stdin в stdout до конца ввода (проверка каналов по наследованию)
 *   stderr        печатает "to-stderr" в stderr
 *   exit N        завершается с кодом N
 *   sleep         спит 10 минут (завершение через Job Object)
 *   spawn         запускает себя же в режиме sleep (DETACHED_PROCESS), печатает PID потомка и спит 10 минут
 * Сборка: cl /nologo /O1 /GS- probe.c /link /SUBSYSTEM:CONSOLE /ENTRY:entry /NODEFAULTLIB kernel32.lib
 */
#define WIN32_LEAN_AND_MEAN
#define UNICODE
#include <windows.h>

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

static void out(HANDLE h, const wchar_t *s, int n)
{
    static char buf[8192];      /* статические буферы: без CRT нет __chkstk для больших стековых массивов */
    DWORD w;
    int k = WideCharToMultiByte(CP_UTF8, 0, s, n, buf, sizeof(buf), NULL, NULL);
    if (k > 0) WriteFile(h, buf, (DWORD)k, &w, NULL);
}

static int wl(const wchar_t *s) { int n = 0; while (s[n]) n++; return n; }

static const wchar_t *after_arg0(const wchar_t *p)
{
    if (*p == L'"') { p++; while (*p && *p != L'"') p++; if (*p) p++; }
    else while (*p && *p != L' ' && *p != L'\t') p++;
    while (*p == L' ' || *p == L'\t') p++;
    return p;
}

static int starts(const wchar_t *p, const wchar_t *w)
{
    while (*w) { if (*p++ != *w++) return 0; }
    return *p == 0 || *p == L' ';
}

static int run(void)
{
    const wchar_t *cl = GetCommandLineW();
    const wchar_t *a = after_arg0(cl);
    HANDLE so = GetStdHandle(STD_OUTPUT_HANDLE);
    if (starts(a, L"args")) { out(so, cl, wl(cl)); return 0; }
    if (starts(a, L"env")) {
        static wchar_t v[2048]; DWORD n = GetEnvironmentVariableW(L"COURTMON_LAUNCHER", v, 2048);
        out(so, v, (int)n); return 0;
    }
    if (starts(a, L"cwd")) { static wchar_t v[2048]; DWORD n = GetCurrentDirectoryW(2048, v); out(so, v, (int)n); return 0; }
    if (starts(a, L"echo")) {
        static char b[4096]; HANDLE si = GetStdHandle(STD_INPUT_HANDLE); DWORD r, w;
        while (ReadFile(si, b, sizeof(b), &r, NULL) && r) WriteFile(so, b, r, &w, NULL);
        return 0;
    }
    if (starts(a, L"stderr")) { out(GetStdHandle(STD_ERROR_HANDLE), L"to-stderr", 9); return 0; }
    if (starts(a, L"exit")) {
        const wchar_t *p = a + 4; int v = 0; while (*p == L' ') p++;
        while (*p >= L'0' && *p <= L'9') v = v * 10 + (*p++ - L'0');
        return v;
    }
    if (starts(a, L"sleep")) { Sleep(600000); return 0; }
    if (starts(a, L"spawn")) {
        static wchar_t me[1024], cmd[1100]; STARTUPINFOW s; PROCESS_INFORMATION pi; int i, n;
        const wchar_t *tail = L"\" sleep";
        GetModuleFileNameW(NULL, me, 1024);
        n = wl(me); cmd[0] = L'"';
        for (i = 0; i < n; i++) cmd[1 + i] = me[i];
        for (i = 0; tail[i]; i++) cmd[1 + n + i] = tail[i];
        cmd[1 + n + i] = 0;
        memset(&s, 0, sizeof(s)); s.cb = sizeof(s);
        if (!CreateProcessW(me, cmd, NULL, NULL, FALSE, DETACHED_PROCESS, NULL, NULL, &s, &pi)) return 3;
        {
            wchar_t num[16]; int k = 0; DWORD v = pi.dwProcessId; wchar_t rev[16]; int m = 0;
            do { rev[m++] = (wchar_t)(L'0' + v % 10); v /= 10; } while (v);
            while (m) num[k++] = rev[--m];
            num[k++] = L'\n';
            out(so, num, k);
        }
        Sleep(600000);
        return 0;
    }
    return 2;
}

void entry(void) { ExitProcess((UINT)run()); }
