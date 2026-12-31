/* Stage6 read-only fixture diagnostic. Never grants storage admission.
 * fgetattrlist returns only evidence: omitted is NOT zero entries.
 * Only descriptor metadata is read; no path, ACL contents or UUIDs printed.
 */
#include <sys/types.h>
#include <sys/stat.h>
#include <sys/mount.h>
#include <sys/acl.h>
#include <sys/kauth.h>
#include <sys/attr.h>
#include <errno.h>
#include <limits.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static const char *classify(const unsigned char *buf, size_t capacity) {
    uint32_t total, magic, count;
    attribute_set_t returned;
    attrreference_t ref;
    const size_t base = sizeof(total) + sizeof(returned);
    const size_t header = offsetof(struct kauth_filesec, fsec_acl) +
                          offsetof(struct kauth_acl, acl_ace);
    const size_t count_offset = offsetof(struct kauth_filesec, fsec_acl) +
                                offsetof(struct kauth_acl, acl_entrycount);
    size_t off;
    if (capacity < base) return "malformed";
    memcpy(&total, buf, sizeof total);
    if (total < base || total > capacity) return "malformed";
    memcpy(&returned, buf + sizeof total, sizeof returned);
    if (!(returned.commonattr & ATTR_CMN_EXTENDED_SECURITY))
        return "omitted";
    if (total < base + sizeof ref) return "malformed";
    memcpy(&ref, buf + base, sizeof ref);
    if (ref.attr_dataoffset < (int32_t)sizeof ref) return "malformed";
    off = base + (size_t)ref.attr_dataoffset;
    if (off > total || ref.attr_length < header || ref.attr_length > total - off)
        return "malformed";
    memcpy(&magic, buf + off + offsetof(struct kauth_filesec, fsec_magic), sizeof magic);
    memcpy(&count, buf + off + count_offset, sizeof count);
    if (magic != KAUTH_FILESEC_MAGIC) return "malformed";
    if (count == KAUTH_FILESEC_NOACL)
        return ref.attr_length == header ? "explicit_noacl" : "malformed";
    if (count > KAUTH_ACL_MAX_ENTRIES ||
        ref.attr_length != header + (size_t)count * sizeof(struct kauth_ace))
        return "malformed";
    if (count == 0) return "explicit_zero";
    return "positive_entries";
}
static const char *extended_attr(int fd) {
    struct attrlist attrs = {0};
    unsigned char buf[16384] = {0};
    attrs.bitmapcount = ATTR_BIT_MAP_COUNT;
    attrs.commonattr = ATTR_CMN_RETURNED_ATTRS | ATTR_CMN_EXTENDED_SECURITY;
    /* Never use FSOPT_PACK_INVAL_ATTRS: placeholder bytes aren't evidence. */
    if (fgetattrlist(fd, &attrs, buf, sizeof buf, FSOPT_REPORT_FULLSIZE))
        return "query_error";
    return classify(buf, sizeof buf);
}
static const char *direct_acl(int fd) {
    acl_entry_t entry;
    errno = 0;
    acl_t acl = acl_get_fd_np(fd, ACL_TYPE_EXTENDED);
    int err = errno;
    if (!acl) return err == ENOENT ? "null_enoent" : "query_error";
    int present = (acl_get_entry(acl, ACL_FIRST_ENTRY, &entry) == 0);
    acl_free(acl);
    return present ? "positive_entries" : "empty_or_error";
}
static int selftest(void) {
    unsigned char buf[512] = {0};
    uint32_t total, magic = KAUTH_FILESEC_MAGIC, count;
    attribute_set_t returned = {0};
    attrreference_t ref = {0};
    const size_t base = sizeof(total) + sizeof(returned);
    const size_t off = base + sizeof(ref);
    const size_t header = offsetof(struct kauth_filesec, fsec_acl) +
                          offsetof(struct kauth_acl, acl_ace);
    const size_t count_offset = offsetof(struct kauth_filesec, fsec_acl) +
                                offsetof(struct kauth_acl, acl_entrycount);
    total = (uint32_t)base;
    memcpy(buf, &total, sizeof total);
    if (strcmp(classify(buf,sizeof buf),"omitted")) return 5;
    returned.commonattr = ATTR_CMN_EXTENDED_SECURITY;
    memcpy(buf+sizeof total,&returned,sizeof returned);
    if (strcmp(classify(buf,sizeof buf),"malformed")) return 5;
    total = (uint32_t)(off+header);
    memcpy(buf,&total,sizeof total);
    ref.attr_dataoffset = (int32_t)sizeof ref;
    ref.attr_length = (uint32_t)header;
    memcpy(buf+base,&ref,sizeof ref);
    memcpy(buf+off+offsetof(struct kauth_filesec,fsec_magic),&magic,sizeof magic);
    count = 0;
    memcpy(buf+off+count_offset,&count,sizeof count);
    if (strcmp(classify(buf,sizeof buf),"explicit_zero")) return 5;
    count = KAUTH_FILESEC_NOACL;
    memcpy(buf+off+count_offset,&count,sizeof count);
    if (strcmp(classify(buf,sizeof buf),"explicit_noacl")) return 5;
    count = 1;
    memcpy(buf+off+count_offset,&count,sizeof count);
    if (strcmp(classify(buf,sizeof buf),"malformed")) return 5;
    ref.attr_length += sizeof(struct kauth_ace);
    total += sizeof(struct kauth_ace);
    memcpy(buf,&total,sizeof total);
    memcpy(buf+base,&ref,sizeof ref);
    if (strcmp(classify(buf,sizeof buf),"positive_entries")) return 5;
    ref.attr_dataoffset = -1;
    memcpy(buf+base,&ref,sizeof ref);
    if (strcmp(classify(buf,sizeof buf),"malformed")) return 5;
    puts("PARSER_SYNTHETIC_PASS");
    return 0;
}
int main(int argc, char **argv) {
    char *end = NULL;
    long id;
    struct stat st, after;
    struct statfs fs;
    if (argc != 2 || !argv[1][0]) return 2;
    if (!strcmp(argv[1],"--selftest")) return selftest();
    errno = 0;
    id = strtol(argv[1], &end, 10);
    if (errno || *end || id < 3 || id > INT_MAX) return 2;
    if (fstat((int)id, &st) || !S_ISDIR(st.st_mode) ||
        st.st_uid != getuid() || getuid() != geteuid() || getuid() == 0 ||
        (st.st_mode & 07777) != 0700) return 2;
    if (fstatfs((int)id, &fs) ||
        strncmp(fs.f_fstypename, "apfs", sizeof fs.f_fstypename) ||
        !(fs.f_flags & MNT_LOCAL) || (fs.f_flags & MNT_RDONLY)) return 2;
#ifdef MNT_IGNORE_OWNERSHIP
    if (fs.f_flags & MNT_IGNORE_OWNERSHIP) return 2;
#else
    return 2;
#endif
    const char *direct = direct_acl((int)id);
    const char *attr = extended_attr((int)id);
    if (fstat((int)id, &after) || after.st_dev != st.st_dev ||
        after.st_ino != st.st_ino || after.st_uid != st.st_uid ||
        after.st_mode != st.st_mode || after.st_ctimespec.tv_sec != st.st_ctimespec.tv_sec ||
        after.st_ctimespec.tv_nsec != st.st_ctimespec.tv_nsec) return 2;
    printf("ACL_EVIDENCE_HOLD direct=%s attr=%s\n",direct,attr);
    return 4; /* even explicit zero/noacl is evidence only, not admission */
}
