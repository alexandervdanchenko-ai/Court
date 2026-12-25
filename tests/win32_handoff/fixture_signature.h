#ifndef COURTMON_TEST_FIXTURE_SIGNATURE_H
#define COURTMON_TEST_FIXTURE_SIGNATURE_H

#include <bcrypt.h>
#ifdef _MSC_VER
#pragma comment(lib, "bcrypt.lib")
#endif

/* Single-threaded parent, one synthetic fixture at a time. Never export a
 * private key. This locally generated signature tests byte continuity only.
 * It authenticates neither a vendor nor the child's mapped image. */
static BCRYPT_ALG_HANDLE fixture_alg;
static BCRYPT_KEY_HANDLE fixture_public;
static UCHAR fixture_sig[64]; /* CNG ECDSA P-256: r || s */

static void destroy_fixture(void)
{
    if (fixture_public) BCryptDestroyKey(fixture_public);
    if (fixture_alg) BCryptCloseAlgorithmProvider(fixture_alg, 0);
    fixture_public = NULL;
    fixture_alg = NULL;
    SecureZeroMemory(fixture_sig, sizeof(fixture_sig));
}

/* pin_image opens a synchronous file for exclusive use by this caller.
 * Rewind on every pass; never reopen by pathname or trust an earlier hash. */
static BOOL fixture_hash(HANDLE pinned, UCHAR digest[32])
{
    BCRYPT_ALG_HANDLE alg = NULL;
    BCRYPT_HASH_HANDLE hash = NULL;
    UCHAR block[16384];
    LARGE_INTEGER size, origin = {0};
    LONGLONG remaining;
    DWORD count;
    BOOL ok = FALSE;

    if (!pinned || pinned == INVALID_HANDLE_VALUE ||
        GetFileType(pinned) != FILE_TYPE_DISK ||
        !GetFileSizeEx(pinned, &size) || size.QuadPart <= 0 ||
        !SetFilePointerEx(pinned, origin, NULL, FILE_BEGIN)) return FALSE;
    if (BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, NULL, 0) != 0 ||
        BCryptCreateHash(alg, &hash, NULL, 0, NULL, 0, 0) != 0) goto done;

    remaining = size.QuadPart;
    while (remaining > 0) {
        DWORD want = remaining > (LONGLONG)sizeof(block) ?
                     (DWORD)sizeof(block) : (DWORD)remaining;
        if (!ReadFile(pinned, block, want, &count, NULL) || !count || count > want ||
            BCryptHashData(hash, block, count, 0) != 0) goto done;
        remaining -= count;
    }
    ok = ReadFile(pinned, block, 1, &count, NULL) && count == 0 &&
         BCryptFinishHash(hash, digest, 32, 0) == 0;
done:
    if (hash) BCryptDestroyHash(hash);
    if (alg) BCryptCloseAlgorithmProvider(alg, 0);
    return ok;
}

static BOOL verify_fixture(HANDLE pinned)
{
    UCHAR digest[32];
    return fixture_public && fixture_hash(pinned, digest) &&
           BCryptVerifySignature(fixture_public, NULL, digest, 32, fixture_sig, 64, 0) == 0;
}

static BOOL fixture_rejected(BCRYPT_KEY_HANDLE key, UCHAR digest[32], UCHAR sig[64])
{
    /* Require STATUS_INVALID_SIGNATURE, not a generic provider error. */
    return (ULONG)BCryptVerifySignature(key, NULL, digest, 32, sig, 64, 0) == 0xC000A000UL;
}

static BOOL sign_fixture(HANDLE pinned)
{
    BCRYPT_KEY_HANDLE signer = NULL, other = NULL;
    UCHAR digest[32], wrong_sig[64];
    UCHAR blob[sizeof(BCRYPT_ECCKEY_BLOB) + 64];
    ULONG length = 0;
    BOOL ok = FALSE;

    if (fixture_alg || fixture_public || !fixture_hash(pinned, digest)) return FALSE;
    if (BCryptOpenAlgorithmProvider(&fixture_alg, BCRYPT_ECDSA_P256_ALGORITHM, NULL, 0) != 0 ||
        BCryptGenerateKeyPair(fixture_alg, &signer, 256, 0) != 0 ||
        BCryptFinalizeKeyPair(signer, 0) != 0 ||
        BCryptSignHash(signer, NULL, digest, 32, fixture_sig, 64, &length, 0) != 0 ||
        length != 64 ||
        BCryptExportKey(signer, NULL, BCRYPT_ECCPUBLIC_BLOB, blob, (ULONG)sizeof(blob),
                        &length, 0) != 0 || length != sizeof(blob) ||
        BCryptImportKeyPair(fixture_alg, NULL, BCRYPT_ECCPUBLIC_BLOB, &fixture_public,
                            blob, length, 0) != 0 ||
        BCryptGenerateKeyPair(fixture_alg, &other, 256, 0) != 0 ||
        BCryptFinalizeKeyPair(other, 0) != 0 ||
        !fixture_rejected(other, digest, fixture_sig)) goto done;

    CopyMemory(wrong_sig, fixture_sig, sizeof(wrong_sig));
    wrong_sig[31] ^= 1;
    if (!fixture_rejected(fixture_public, digest, wrong_sig)) goto done;
    digest[0] ^= 1;
    ok = fixture_rejected(fixture_public, digest, fixture_sig) && verify_fixture(pinned);
done:
    if (other && BCryptDestroyKey(other) != 0) ok = FALSE;
    if (signer && BCryptDestroyKey(signer) != 0) ok = FALSE;
    if (!ok) destroy_fixture();
    return ok;
}

#endif
