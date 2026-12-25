#ifndef COURTMON_TEST_PUBLISHER_CHAIN_H
#define COURTMON_TEST_PUBLISHER_CHAIN_H

#include "publisher_policy.h"
#include <windows.h>
#include <bcrypt.h>
#include <wincrypt.h>
#include <wintrust.h>
#include <softpub.h>
#include <string.h>
#ifdef _MSC_VER
#pragma comment(lib, "wintrust.lib")
#pragma comment(lib, "crypt32.lib")
#endif

/* Require the actual leaf extension. An absent EKU can mean unrestricted
 * usage to Windows, which is insufficient for this narrower lab policy. */
static BOOL publisher_code_eku(PCCERT_CONTEXT leaf)
{
    union {
        CERT_ENHKEY_USAGE usage;
        BYTE buffer[8192];
    } decoded;
    DWORD size = (DWORD)sizeof(decoded);
    if (!CertGetEnhancedKeyUsage(leaf, CERT_FIND_EXT_ONLY_ENHKEY_USAGE_FLAG,
                                 &decoded.usage, &size) ||
        size < sizeof(CERT_ENHKEY_USAGE) || size > sizeof(decoded) ||
        !decoded.usage.rgpszUsageIdentifier || decoded.usage.cUsageIdentifier > 64)
        return FALSE;
    for (DWORD i = 0; i < decoded.usage.cUsageIdentifier; ++i) {
        const char *oid = decoded.usage.rgpszUsageIdentifier[i];
        if (oid && strcmp(oid, szOID_PKIX_KP_CODE_SIGNING) == 0) return TRUE;
    }
    return FALSE;
}

/* Parsing this isolated predicate never establishes Windows trust. */
static BOOL publisher_leaf(PCCERT_CONTEXT leaf, const BYTE *pin)
{
    BYTE digest[32];
    DWORD size = (DWORD)sizeof(digest);
    return leaf && leaf->pbCertEncoded && leaf->cbCertEncoded && leaf->cbCertEncoded <= 65536 &&
           publisher_code_eku(leaf) &&
           CryptHashCertificate2(BCRYPT_SHA256_ALGORITHM, 0, NULL,
                                 leaf->pbCertEncoded, leaf->cbCertEncoded, digest, &size) &&
           size == sizeof(digest) && exact_leaf(pin, digest);
}

/* Borrow a live state ONLY after WinVerifyTrust returned ERROR_SUCCESS.
 * Caller owns WTD_STATEACTION_CLOSE and the independent 32-byte DER pin.
 * This checks the selected embedded message, not other nested signatures
 * or additional WIN_CERTIFICATE records. Enforce file-level policy separately.
 * No chain building, network retrieval, timestamp or revocation overrides. */
static BOOL publisher_chain(HANDLE state, const BYTE *pin)
{
    CRYPT_PROVIDER_DATA *data;
    CRYPT_PROVIDER_SGNR *signer;
    CRYPT_PROVIDER_CERT *cert;
    PCCERT_CHAIN_CONTEXT chain;
    PCERT_SIMPLE_CHAIN path;
    PCCERT_CONTEXT leaf, selected;
    DWORD count = 0, bytes = (DWORD)sizeof(count);

    if (!state || state == INVALID_HANDLE_VALUE || !pin) return FALSE;
    /* WinVerifyTrust is statically linked. Borrow its loaded module. */
    typedef CRYPT_PROVIDER_DATA *(WINAPI *get_data_fn)(HANDLE);
    HMODULE module = GetModuleHandleW(L"wintrust.dll");
    FARPROC symbol = module ? GetProcAddress(module, "WTHelperProvDataFromStateData") : NULL;
    get_data_fn get_data = NULL;
    if (!symbol || sizeof(symbol) != sizeof(get_data)) return FALSE;
    memcpy(&get_data, &symbol, sizeof(get_data));
    data = get_data(state);
    if (!data || data->dwError || data->csSigners != 1 || !data->pasSigners ||
        !data->hMsg || !CryptMsgGetParam(data->hMsg, CMSG_SIGNER_COUNT_PARAM,
                                         0, &count, &bytes) ||
        bytes != sizeof(count) || count != 1) return FALSE;
    signer = &data->pasSigners[0];
    if (!signer || signer->dwError || signer->dwSignerType != 0 ||
        !signer->psSigner || !signer->pasCertChain ||
        !signer->csCertChain || signer->csCertChain > 32) return FALSE;
    chain = signer->pChainContext;
    if (!chain || chain->TrustStatus.dwErrorStatus || chain->cChain != 1 ||
        !chain->rgpChain) return FALSE;
    path = chain->rgpChain[0];
    if (!path || path->TrustStatus.dwErrorStatus || !path->rgpElement ||
        path->cElement != signer->csCertChain) return FALSE;
    for (DWORD i = 0; i < path->cElement; ++i) {
        PCERT_CHAIN_ELEMENT element = path->rgpElement[i];
        if (!element || element->TrustStatus.dwErrorStatus || !element->pCertContext)
            return FALSE;
    }
    cert = &signer->pasCertChain[0];
    if (!cert || cert->dwError || !cert->pCert) return FALSE;
    selected = cert->pCert;
    leaf = path->rgpElement[0]->pCertContext;
    if (!leaf->pbCertEncoded || !leaf->cbCertEncoded || leaf->cbCertEncoded > 65536 ||
        !selected->pbCertEncoded || selected->cbCertEncoded != leaf->cbCertEncoded ||
        memcmp(selected->pbCertEncoded, leaf->pbCertEncoded, leaf->cbCertEncoded)) return FALSE;
    return publisher_leaf(leaf, pin);
}

#endif
