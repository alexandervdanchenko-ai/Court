/* Test-only macOS fd metadata probe. Never accepts or accesses a pathname.
 * No object writes, no credential data, no startup-admission status.
 * Empty/absent ACL evidence deliberately remains unknown until independently
 * proven on native APFS; an actual ACL entry is a definite refusal.
 */
#include <sys/types.h>
#include <sys/stat.h>
#include <sys/mount.h>
#include <sys/acl.h>
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    char *end = NULL;
    long id;
    struct stat st;
    struct statfs fs;
    acl_t acl;
    acl_entry_t entry;
    int has_entry = 0;
    if (argc != 2 || !argv[1][0]) return 2;
    errno = 0;
    id = strtol(argv[1], &end, 10);
    if (errno || *end || id < 3 || id > INT_MAX) return 2;
    if (fstat((int)id, &st) || !S_ISDIR(st.st_mode) ||
        st.st_uid != getuid() || getuid() != geteuid() || getuid() == 0 ||
        (st.st_mode & 07777) != 0700) return 2;
    if (fstatfs((int)id, &fs)) return 2;
    if (strncmp(fs.f_fstypename, "apfs", sizeof fs.f_fstypename) ||
        !(fs.f_flags & MNT_LOCAL) || (fs.f_flags & MNT_RDONLY)) return 2;
#ifdef MNT_IGNORE_OWNERSHIP
    if (fs.f_flags & MNT_IGNORE_OWNERSHIP) return 2;
#else
    /* Cannot claim ownership semantics without this SDK flag. */
    return 2;
#endif
    acl = acl_get_fd_np((int)id, ACL_TYPE_EXTENDED);
    if (acl) {
        has_entry = (acl_get_entry(acl, ACL_FIRST_ENTRY, &entry) == 0);
        acl_free(acl);
    }
    puts(has_entry ? "APFS_PRIVATE_ACL_PRESENT_REFUSED" : "APFS_PRIVATE_ACL_UNKNOWN_HOLD");
    return has_entry ? 3 : 4;
}
