package ru.danchenko.courtmonitor.core

import java.io.*
import java.nio.file.*
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.security.MessageDigest
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

private val documentId = Regex("[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
private const val DOCUMENT_LIMIT = 16 * 1024 * 1024
private const val META_LIMIT = 4096
private const val MAX_EPOCH = 4102444800L
private const val TAG_OVERHEAD = 28 // 12-byte nonce and 16-byte tag
data class LocalDocument(
    val caseId: String, val id: String, val displayName: String, val mime: String,
    val size: Int, val sha256: String, val importedAt: Long,
) {
    override fun toString() = "LocalDocument(redacted)"
}
enum class DocumentDelete { REMOVED, REMOVED_PENDING_CLEANUP }

data class DocumentImport(val document: LocalDocument, val duplicate: Boolean) {
    override fun toString() = "DocumentImport(duplicate=$duplicate)"
}

/**
 * Standalone single-process local document vault. A trusted app adapter supplies an
 * app-private directory and a dedicated non-exportable AES key (not a pairing key).
 * No network, URI handling, content execution, or background work. Only explicit
 * user import. A committed directory contains encrypted metadata and original bytes.
 * Metadata listing does not decrypt the originals. No plaintext temporary files.
 *
 * The Android adapter must use noBackupFilesDir, Android Keystore and one singleton,
 * and must enforce that caseId selects an existing LocalCaseRecord.id. It must not
 * expose originals via provider/sharing automatically. Unsupported atomic rename
 * fails closed. Crash during staging may leave an encrypted hidden directory;
 * recovery/cleanup and native filesystem/Keystore tests remain adapter work.
 */
class LocalDocumentVault(
    private val root: Path,
    private val key: SecretKey,
    private val caseExists: (String) -> Boolean,
    private val now: () -> Long,
    private val maxBytes: Int = DOCUMENT_LIMIT,
) {
    init {
        require(maxBytes in 1..DOCUMENT_LIMIT)
        require(key.algorithm == "AES")
        require(Files.isDirectory(root, NOFOLLOW_LINKS) && !Files.isSymbolicLink(root))
    }
    private fun checkedCase(caseId: String): Path {
        require(documentId.matches(caseId) && caseExists(caseId)) { "Invalid local case" }
        return root.resolve(caseId)
    }
    private fun checkDir(p:Path) {
        require(Files.isDirectory(p,NOFOLLOW_LINKS) && !Files.isSymbolicLink(p)) { "Invalid vault directory" }
    }
    private fun requireName(name:String):String {
        require(name.length in 1..180 && name == name.trim() && !name.startsWith(".") &&
            !name.endsWith(".") && name.none { it in "/\\:<>|?*\"" || Character.isISOControl(it) ||
              it.code in 0x202a..0x202e || it.code in 0x2066..0x2069 }) { "Invalid document name" }
        return name
    }
    private fun mimeFor(name:String):String = when(name.substringAfterLast('.',"").lowercase(java.util.Locale.ROOT)) {
        "pdf" -> "application/pdf"
        "png" -> "image/png"
        "jpg","jpeg" -> "image/jpeg"
        else -> throw IllegalArgumentException("Unsupported document type")
    }
    private fun validSignature(type:String,b:ByteArray):Boolean = when(type) {
        "application/pdf" -> b.size>=10 && b.copyOfRange(0,5).contentEquals("%PDF-".toByteArray(Charsets.US_ASCII))
        "image/png" -> b.size>=8 && b.copyOfRange(0,8).contentEquals(byteArrayOf(-119,80,78,71,13,10,26,10))
        "image/jpeg" -> b.size>=4 && b[0]==(-1).toByte() && b[1]==(-40).toByte() &&
            b[b.size-2]==(-1).toByte() && b.last()==(-39).toByte()
        else -> false
    }
    private fun digest(b:ByteArray):String = MessageDigest.getInstance("SHA-256").digest(b)
        .joinToString("") { "%02x".format(java.util.Locale.ROOT,it.toInt() and 255) }
    private fun aad(caseId:String,id:String,kind:String) = "courtmon.local-document.v1/$caseId/$id/$kind".toByteArray(Charsets.US_ASCII)
    private fun encrypt(data:ByteArray,aad:ByteArray):ByteArray {
        val c=Cipher.getInstance("AES/GCM/NoPadding")
        // Provider-generated IV works with Android Keystore randomized encryption.
        c.init(Cipher.ENCRYPT_MODE,key); c.updateAAD(aad)
        val nonce=c.iv; require(nonce.size==12)
        return nonce+c.doFinal(data)
    }
    private fun decrypt(data:ByteArray,aad:ByteArray):ByteArray {
        require(data.size>=TAG_OVERHEAD)
        val c=Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.DECRYPT_MODE,key,GCMParameterSpec(128,data.copyOfRange(0,12))); c.updateAAD(aad)
        return c.doFinal(data,12,data.size-12)
    }
    private fun readBounded(input:InputStream,limit:Int):ByteArray {
        val out=ByteArrayOutputStream(minOf(limit,8192))
        val buf=ByteArray(8192)
        while(true){
            val n=input.read(buf)
            if(n<0)break
            require(n>0 && n<=limit-out.size()) { "Document exceeds size limit" }
            out.write(buf,0,n)
        }
        return out.toByteArray()
    }
    private fun readBlob(path:Path,limit:Int):ByteArray {
        require(Files.isRegularFile(path,NOFOLLOW_LINKS) && !Files.isSymbolicLink(path))
        return Files.newInputStream(path,NOFOLLOW_LINKS).use{readBounded(it,limit)}
    }
    private fun writeBlob(path:Path,bytes:ByteArray){
        // Directory is newly created by this process in app-private storage.
        require(!Files.exists(path,NOFOLLOW_LINKS))
        Files.newByteChannel(path,StandardOpenOption.CREATE_NEW,StandardOpenOption.WRITE,NOFOLLOW_LINKS).use { ch ->
            val buf=java.nio.ByteBuffer.wrap(bytes)
            while(buf.hasRemaining()) ch.write(buf)
            (ch as? java.nio.channels.FileChannel)?.force(true)
        }
    }
    private fun encode(meta:LocalDocument):ByteArray {
        val b=ByteArrayOutputStream()
        DataOutputStream(b).use{d->
            d.writeInt(1); d.writeUTF(meta.caseId); d.writeUTF(meta.id); d.writeUTF(meta.displayName)
            d.writeUTF(meta.mime); d.writeInt(meta.size); d.writeUTF(meta.sha256); d.writeLong(meta.importedAt)
        }
        return b.toByteArray().also{require(it.size<=META_LIMIT)}
    }
    private fun metadata(dir:Path,caseId:String,id:String):LocalDocument {
        checkDir(dir)
        val b=decrypt(readBlob(dir.resolve("meta.bin"),META_LIMIT+TAG_OVERHEAD),aad(caseId,id,"meta"))
        try {
            return DataInputStream(ByteArrayInputStream(b)).use{d->
                require(d.readInt()==1)
                val m=LocalDocument(d.readUTF(),d.readUTF(),d.readUTF(),d.readUTF(),d.readInt(),d.readUTF(),d.readLong())
                require(d.read()==-1 && m.caseId==caseId && m.id==id && m.size in 1..DOCUMENT_LIMIT &&
                    m.sha256.matches(Regex("[0-9a-f]{64}")) && m.importedAt in 1..MAX_EPOCH)
                require(mimeFor(requireName(m.displayName))==m.mime)
                m
            }
        }finally{b.fill(0)}
    }
    @Synchronized fun list(caseId:String):List<LocalDocument> {
        val dir=checkedCase(caseId)
        if(!Files.exists(dir,NOFOLLOW_LINKS))return emptyList()
        checkDir(dir)
        return Files.newDirectoryStream(dir).use { entries ->
            entries.filter{documentId.matches(it.fileName.toString())}
                .map{metadata(it,caseId,it.fileName.toString())}.sortedByDescending{it.importedAt}
        }
    }
    /** All entries, including interrupted encrypted staging or deletion, block
     * removal of the local parent case until explicit recovery. No implicit deletion. */
    @Synchronized fun hasStoredEntries(caseId:String):Boolean {
        val dir=checkedCase(caseId)
        if(!Files.exists(dir,NOFOLLOW_LINKS))return false
        checkDir(dir)
        return Files.newDirectoryStream(dir).use{it.iterator().hasNext()}
    }
    /** The caller explicitly supplies an already opened stream and user consent; no path traversal or URL access. */
    @Synchronized fun importDocument(caseId:String,name:String,declaredMime:String,source:InputStream,
        confirmed:Boolean,expectedSize:Long?=null):DocumentImport {
        require(confirmed) { "Import requires user consent" }
        val dir=checkedCase(caseId)
        val label=requireName(name); val mime=mimeFor(label)
        require(declaredMime==mime)
        require(expectedSize==null || expectedSize in 1..maxBytes.toLong())
        val content=readBounded(source,maxBytes)
        try {
            require(content.isNotEmpty() && (expectedSize==null || content.size.toLong()==expectedSize) &&
                validSignature(mime,content)) { "Document type or size mismatch" }
            val hash=digest(content)
            // Deduplicate only within the exact local case, never infer a related case.
            list(caseId).firstOrNull{it.sha256==hash && it.size==content.size}?.let {
                // Refuse to claim duplicate if existing encrypted original was lost/tampered.
                val previous=readOriginal(caseId,it.id)
                try { require(previous.contentEquals(content)) }finally{previous.fill(0)}
                return DocumentImport(it,true)
            }
            val stamp=now(); require(stamp in 1..MAX_EPOCH)
            if(!Files.exists(dir,NOFOLLOW_LINKS)) Files.createDirectory(dir)
            checkDir(dir)
            val id=UUID.randomUUID().toString()
            val m=LocalDocument(caseId,id,label,mime,content.size,hash,stamp)
            val target=dir.resolve(id)
            require(!Files.exists(target,NOFOLLOW_LINKS))
            val stage=Files.createTempDirectory(dir,".pending-")
            var committed=false
            try {
                val encoded=encode(m)
                try {writeBlob(stage.resolve("meta.bin"),encrypt(encoded,aad(caseId,id,"meta")))}
                finally{encoded.fill(0)}
                writeBlob(stage.resolve("original.bin"),encrypt(content,aad(caseId,id,"original")))
                require(caseExists(caseId)) { "Case no longer available" }
                Files.move(stage,target,StandardCopyOption.ATOMIC_MOVE)
                committed=true
                return DocumentImport(m,false)
            }finally{
                if(!committed) {
                    // Only exact files in a freshly created staging directory.
                    try { Files.deleteIfExists(stage.resolve("original.bin")) }finally{
                        try { Files.deleteIfExists(stage.resolve("meta.bin")) }finally{Files.deleteIfExists(stage)}
                    }
                }
            }
        }finally{content.fill(0)}
    }
    /** Atomically remove from the visible list, then remove only exact encrypted files.
     * A failed cleanup is reported explicitly; no claim of physical secure erase.
     * No unrelated or hidden staging directories are inspected or removed.
     */
    @Synchronized fun deleteDocument(caseId:String,id:String,confirmed:Boolean):DocumentDelete {
        require(confirmed && documentId.matches(id)) { "Deletion requires confirmation" }
        val base=checkedCase(caseId);checkDir(base)
        val dir=base.resolve(id)
        metadata(dir,caseId,id)
        val names=Files.newDirectoryStream(dir).use { entries->entries.map{it.fileName.toString()}.toSet() }
        require(names==setOf("meta.bin","original.bin")) { "Unexpected vault entries" }
        for(name in names)require(Files.isRegularFile(dir.resolve(name),NOFOLLOW_LINKS)&&!Files.isSymbolicLink(dir.resolve(name)))
        val tomb=base.resolve(".deleted-"+id)
        require(!Files.exists(tomb,NOFOLLOW_LINKS))
        Files.move(dir,tomb,StandardCopyOption.ATOMIC_MOVE)
        return try {
            Files.delete(tomb.resolve("original.bin"))
            Files.delete(tomb.resolve("meta.bin"))
            Files.delete(tomb)
            DocumentDelete.REMOVED
        }catch(_:IOException){DocumentDelete.REMOVED_PENDING_CLEANUP}
         catch(_:SecurityException){DocumentDelete.REMOVED_PENDING_CLEANUP}
    }

    /** Caller explicitly requests one original; no implicit export/share or external viewer. */
    @Synchronized fun readOriginal(caseId:String,id:String):ByteArray {
        require(documentId.matches(id))
        val base=checkedCase(caseId);checkDir(base)
        val dir=base.resolve(id);val m=metadata(dir,caseId,id)
        val content=decrypt(readBlob(dir.resolve("original.bin"),m.size+TAG_OVERHEAD),aad(caseId,id,"original"))
        if(content.size!=m.size || digest(content)!=m.sha256 || !validSignature(m.mime,content)){
            content.fill(0);throw IllegalStateException("Invalid stored original")
        }
        return content
    }
}

