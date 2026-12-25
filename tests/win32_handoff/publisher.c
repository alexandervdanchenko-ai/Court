/* Negative-only diagnostic on this inert running EXE. No launch API.
   The harness holds a separate read handle across process creation. */
#define _WIN32_WINNT 0x0A00
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <wchar.h>
#include "publisher_chain.h"
#include <imagehlp.h>
#include "publisher_der.h"
#include "identity.h"
#define PSAPI_VERSION 2
#include <psapi.h>
#pragma comment(lib, "imagehlp.lib")
#pragma comment(lib, "bcrypt.lib")

static BOOL digest_file(HANDLE file, BYTE out[32])
{
    LARGE_INTEGER size, zero = {0};
    BYTE buf[16384];
    DWORD got;
    BCRYPT_ALG_HANDLE alg = NULL;
    BCRYPT_HASH_HANDLE hash = NULL;
    BOOL ok = FALSE;
    if (!GetFileSizeEx(file, &size) || size.QuadPart <= 0 ||
        size.QuadPart > 32*1024*1024 || !SetFilePointerEx(file, zero, NULL, FILE_BEGIN))
        return FALSE;
    if (BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, NULL, 0) ||
        BCryptCreateHash(alg, &hash, NULL, 0, NULL, 0, 0)) goto cleanup;
    while (size.QuadPart > 0) {
        if (!ReadFile(file, buf, sizeof(buf), &got, NULL) || !got || got > size.QuadPart ||
            BCryptHashData(hash, buf, got, 0)) goto cleanup;
        size.QuadPart -= got;
    }
    ok = ReadFile(file, buf, 1, &got, NULL) && !got &&
         !BCryptFinishHash(hash, out, 32, 0);
cleanup:
    if (hash) BCryptDestroyHash(hash);
    if (alg) BCryptCloseAlgorithmProvider(alg, 0);
    return SetFilePointerEx(file, zero, NULL, FILE_BEGIN) && ok;
}

static BOOL distinct_files(HANDLE first, HANDLE second)
{
    FILE_ID_INFO a,b;
    return GetFileInformationByHandleEx(first, FileIdInfo, &a, sizeof(a)) &&
        GetFileInformationByHandleEx(second, FileIdInfo, &b, sizeof(b)) &&
        (a.VolumeSerialNumber != b.VolumeSerialNumber ||
         memcmp(&a.FileId, &b.FileId, sizeof(a.FileId)) != 0);
}

static BOOL same_file(HANDLE pinned, const wchar_t *path)
{
    FILE_ID_INFO a,b;
    HANDLE second = pin_image(path);
    if (second == INVALID_HANDLE_VALUE) return FALSE;
    BOOL same = GetFileInformationByHandleEx(pinned, FileIdInfo, &a, sizeof(a)) &&
        GetFileInformationByHandleEx(second, FileIdInfo, &b, sizeof(b)) &&
        a.VolumeSerialNumber == b.VolumeSerialNumber &&
        !memcmp(&a.FileId, &b.FileId, sizeof(a.FileId));
    return CloseHandle(second) && same;
}

static BOOL main_image(HANDLE pinned)
{
    /* Inspect the specific main module allocation, not any matching DLL. */
    HMODULE base = GetModuleHandleW(NULL);
    MEMORY_BASIC_INFORMATION region;
    wchar_t nt[32768], name[32768], path[32768];
    HANDLE self = GetCurrentProcess();
    DWORD length = ARRAYSIZE(path);
    if (!base || VirtualQueryEx(self, base, &region, sizeof(region)) != sizeof(region) ||
        region.AllocationBase != base || region.State != MEM_COMMIT || region.Type != MEM_IMAGE ||
        !QueryFullProcessImageNameW(self, 0, path, &length) || !length || length >= ARRAYSIZE(path) ||
        !same_file(pinned, path)) return FALSE;
    DWORD n = GetFinalPathNameByHandleW(pinned, nt, ARRAYSIZE(nt), VOLUME_NAME_NT);
    return n && n < ARRAYSIZE(nt) &&
        GetMappedFileNameW(self, base, name, ARRAYSIZE(name)) == n &&
        !memcmp(name, nt, n * sizeof(wchar_t));
}

static BOOL single_embedded(HANDLE file)
{
    DWORD count = 0, index = 0;
    WIN_CERTIFICATE header = {0};
    LARGE_INTEGER zero = {0};
    return SetFilePointerEx(file, zero, NULL, FILE_BEGIN) &&
        ImageEnumerateCertificates(file, CERT_SECTION_TYPE_ANY, &count, &index, 1) &&
        count == 1 && ImageGetCertificateHeader(file, index, &header) &&
        header.wRevision == WIN_CERT_REVISION_2_0 &&
        header.wCertificateType == WIN_CERT_TYPE_PKCS_SIGNED_DATA &&
        header.dwLength > 8;
}

static struct publisher_evidence inspect(HANDLE file, const wchar_t *path,
                                         const BYTE expected[32], const BYTE *pin)
{
    struct publisher_evidence e = {0};
    WINTRUST_FILE_INFO info = {0};
    WINTRUST_DATA data = {0};
    WINTRUST_SIGNATURE_SETTINGS settings = {0};
    GUID action = WINTRUST_ACTION_GENERIC_VERIFY_V2;
    BYTE digest[32];
    e.trust = e.closed = -1;
    e.before = same_file(file, path) && digest_file(file, digest) && !memcmp(digest, expected, 32);
    e.main_mapping = main_image(file);
    if (!e.before || !e.main_mapping) return e;
    info.cbStruct = sizeof(info);
    info.pcwszFilePath = path;
    info.hFile = file;
    settings.cbStruct = sizeof(settings);
    settings.dwFlags = WSS_VERIFY_SPECIFIC | WSS_GET_SECONDARY_SIG_COUNT;
    settings.dwIndex = 0;
    settings.cSecondarySigs = settings.dwVerifiedSigIndex = MAXDWORD;
    data.cbStruct = sizeof(data);
    data.dwUIChoice = WTD_UI_NONE;
    data.fdwRevocationChecks = WTD_REVOKE_WHOLECHAIN;
    data.dwUnionChoice = WTD_CHOICE_FILE;
    data.pFile = &info;
    data.dwStateAction = WTD_STATEACTION_VERIFY;
    data.dwProvFlags = WTD_CACHE_ONLY_URL_RETRIEVAL | WTD_REVOCATION_CHECK_CHAIN |
                       WTD_DISABLE_MD2_MD4;
    data.pSignatureSettings = &settings;
    e.trust = WinVerifyTrust((HWND)INVALID_HANDLE_VALUE, &action, &data);
    e.provider_state = data.hWVTStateData && data.hWVTStateData != INVALID_HANDLE_VALUE;
    e.secondary = settings.cSecondarySigs;
    e.verified_index = settings.dwVerifiedSigIndex;
    e.pin_configured = pin && exact_leaf(pin, pin);
    if (e.trust == 0 && e.provider_state && !e.secondary && !e.verified_index &&
        e.pin_configured)
        e.chain_matches = publisher_chain(data.hWVTStateData, pin);
    data.dwStateAction = WTD_STATEACTION_CLOSE;
    e.closed = WinVerifyTrust((HWND)INVALID_HANDLE_VALUE, &action, &data);
    if (e.trust == 0) e.one_embedded = single_embedded(file);
    e.after = same_file(file, path) && digest_file(file, digest) &&
              !memcmp(digest, expected, 32) && main_image(file);
    return e;
}

static BOOL leaf_controls(void)
{
    PCCERT_CONTEXT a = CertCreateCertificateContext(X509_ASN_ENCODING, code_a, sizeof(code_a));
    PCCERT_CONTEXT b = CertCreateCertificateContext(X509_ASN_ENCODING, code_b, sizeof(code_b));
    PCCERT_CONTEXT tls = CertCreateCertificateContext(X509_ASN_ENCODING, tls_only, sizeof(tls_only));
    BOOL ok = a && b && tls && publisher_leaf(a, code_a_hash) &&
        publisher_code_eku(b) && !publisher_leaf(b, code_a_hash) &&
        !publisher_leaf(tls, tls_only_hash) && !publisher_leaf(a, NULL);
    if (a) CertFreeCertificateContext(a);
    if (b) CertFreeCertificateContext(b);
    if (tls) CertFreeCertificateContext(tls);
    return ok;
}

int wmain(int argc, wchar_t **argv)
{
    wchar_t path[32768], twin[32768];
    BYTE expected[32], actual[32];
    const wchar_t digits[] = L"0123456789ABCDEF";
    DWORD n = GetModuleFileNameW(NULL, path, ARRAYSIZE(path));
    if (argc != 3 || wcscmp(argv[1], L"--negative-only") || wcslen(argv[2]) != 64 ||
        !n || n >= ARRAYSIZE(path) || wcscpy_s(twin, ARRAYSIZE(twin), path)) return 2;
    wchar_t *tail = wcsrchr(twin, L'\\');
    if (!tail || wcscpy_s(tail+1, ARRAYSIZE(twin)-(size_t)(tail+1-twin), L"twin.bin")) return 2;
    for (size_t i = 0; i < 32; ++i) {
        const wchar_t *a = wcschr(digits, argv[2][2*i]);
        const wchar_t *b = wcschr(digits, argv[2][2*i+1]);
        if (!a || !b) return 2;
        expected[i] = (BYTE)((a-digits)*16 + (b-digits));
    }
    if (!leaf_controls()) return 6;
    HANDLE file = pin_image(path), copy = pin_image(twin);
    if (file == INVALID_HANDLE_VALUE || copy == INVALID_HANDLE_VALUE) {
        if (file != INVALID_HANDLE_VALUE) CloseHandle(file);
        if (copy != INVALID_HANDLE_VALUE) CloseHandle(copy);
        return 3;
    }
    int result = 4;
    if (!digest_file(copy, actual) || memcmp(actual, expected, 32) ||
        !distinct_files(file, copy) || same_file(file, twin) || main_image(copy)) goto done;
    struct publisher_evidence mismatch = inspect(file, twin, expected, NULL);
    if (mismatch.before || permit_publisher(&mismatch)) goto done;
    actual[0] ^= 1;
    struct publisher_evidence altered = inspect(file, path, actual, NULL);
    if (altered.before || permit_publisher(&altered)) goto done;
    /* Deliberately no publisher pin. No route accepts one via CLI or environment. */
    struct publisher_evidence e = inspect(file, path, expected, NULL);
    printf("before=%d mapped=%d after=%d trust=0x%08lX close=0x%08lX permit=%d\n",
           e.before, e.main_mapping, e.after, (unsigned long)e.trust,
           (unsigned long)e.closed, permit_publisher(&e));
    if (e.before && e.main_mapping && e.after && e.trust == TRUST_E_NOSIGNATURE &&
        e.closed == 0 && !permit_publisher(&e)) {
        puts("PASS: unsigned main image refused; no launch authority");
        result = 0;
    }
done:
    if (!CloseHandle(copy)) result = 5;
    if (!CloseHandle(file)) result = 5;
    return result;
}
