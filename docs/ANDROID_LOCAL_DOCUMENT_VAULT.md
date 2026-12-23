# Personal Android local document vault – foundation only

A separate Kotlin/JVM core candidate, not wired to application UI, SAF, PC
synchronization or cloud. Link documents exclusively to immutable local
`LocalCaseRecord.id` UUID, never directly to a mutable public case number,
source URL, remotely supplied ref or guessed identity. An app adapter must
verify that the explicitly selected case exists and is not deleted. The
registry and vault remain separate from any PC copy/lease.

- Explicit import stream only, no scheduled downloads, no automatic private
  electronic-material download, no file access without user action.
- Supported initial test types PDF, PNG, JPEG. Match exact MIME and extension
  and a conservative header/signature; this is **not** full parsing, malware
  detection, or proof that embedded active content is safe. Never execute files.
- Initial test implementation reads at most 16 MiB per import (including
  unknown-length streams); reject larger, malformed, empty or size-mismatched
  files without storing partial content. No truncation. Production must use
  streaming authenticated encryption and bounded buffers with native tests
  for large legal files; do not treat this cap as a final product limitation.
- SHA-256, byte count, original display name, MIME, timestamp and opaque UUID
  in encrypted metadata. Dedupe within exact case only and validate existing
  original before claiming duplicate. No cross-case dedupe or leaks.
- AES-GCM encrypt metadata and original separately; dedicated app-private
  Android Keystore AES key, provider-generated nonce and authenticated
  case/document/record type. No plaintext temporary files, no filename or
  raw file content in toString. A caller of readOriginal gets a bounded
  decrypted byte array and must clear it after use. Listing decrypts metadata
  only; file paths contain opaque IDs only.
- An atomic committed directory is the visibility boundary; exact staging
  cleanup on an ordinary failure, no partial index. Atomic rename unsupported
  means refusal. Files are forced before rename; platform directory durability,
  abrupt process/power loss cleanup and Android key invalidation need native
  tests. Hidden encrypted crash leftovers are not automatically deleted.
- Reject symlinked root, case or committed directory and original/metadata file.
  Security boundary assumes exclusive singleton owner in Android app-private
  storage; cannot defend against same-UID writes, root access or other app
  instances racing directory changes. No arbitrary path input. Production
  adapter must select noBackupFilesDir, exclude Android backup/share, use
  dedicated non-exportable Keystore key, and enforce user intent and case
  lifecycle for read/delete/recovery. Caller owns supplied stream.
- Future SAF adapter: ACTION_OPEN_DOCUMENT for explicit user selection,
  ContentResolver stream with actual MIME/length if known, no provider URI
  retained after import, no broad storage permission, no automatic remote
  download or cloud/PC upload. On case removal ask user what to do with local
  files; do not silently delete them. No export/sharing until explicit user
  action and verified policy.

