package ru.danchenko.courtmonitor.core

import java.net.URI

/** Independent phone-side allowlist: never send a public check to arbitrary QR/PC URLs. */
object PublicMonitorLink {
    private val uuid=Regex("[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
    private val uidPattern=Regex("[0-9]{2}[A-Z]{2}[0-9]{4}-[0-9]{2}-[0-9]{4}-[0-9]{6}-[0-9]{2}")
    private val refPattern=Regex("[a-f0-9]{64}")
    private val slug="[a-z0-9-]{1,64}"
    private val mgPath=Regex("(?:(?:/(?:rs|ms)/$slug)|/mgs)/services/cases/$slug/details/("+uuid.pattern+")")
    private val dnsLabel=Regex("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
    private val privateCourtHosts=setOf("ej","ej2","lk","login","auth","esia","ejustice","cabinet")
    fun validRef(raw:String?)=raw!=null && refPattern.matches(raw)
    fun validUid(raw:String?)=raw==null || uidPattern.matches(raw)
    fun safeUrl(raw:String?):String? {
        if(raw==null || raw.length !in 1..512 || raw.any{it.code !in 33..126 || it=='%' || it=='\\' || it=='#' || it=='@'})return null
        return try{
            val u=URI(raw)
            val rawHost=u.host ?: return null
            val host=rawHost.lowercase(java.util.Locale.ROOT)
            val path=u.rawPath ?: return null
            val query=u.rawQuery
            if (!u.scheme.equals("https",ignoreCase=true) || u.userInfo!=null || u.port!=-1 || u.fragment!=null ||
                u.rawAuthority?.lowercase(java.util.Locale.ROOT)!=host)return null
            val allowed=when {
                host=="kad.arbitr.ru" -> query==null && path.startsWith("/Card/") && uuid.matches(path.removePrefix("/Card/"))
                host in setOf("mos-gorsud.ru","www.mos-gorsud.ru") -> query==null && mgPath.matches(path)
                host in setOf("vsrf.ru","www.vsrf.ru") -> {
                    val id=path.removePrefix("/lk/practice/claims/")
                    query==null && path.startsWith("/lk/practice/claims/") &&
                        (uuid.matches(id) || Regex("[0-9]{1,20}(?:-[0-9]{1,20}){0,3}").matches(id))
                }
                isSudrfHost(host) ->
                    path=="/modules.php" && sudrfQuery(query)
                else -> false
            }
            if(allowed)"https://"+host+path+(query?.let{"?"+it}?:"") else null
        }catch(_:Exception){null}
    }
    private fun isSudrfHost(host:String)=host.endsWith(".sudrf.ru") &&
        host.removeSuffix(".sudrf.ru").split('.').all{dnsLabel.matches(it)&&it !in privateCourtHosts}

    // The portal issues both a numeric locator and an opaque case_uid. Keep
    // both exact fields in the request and do not collapse them to one.
    internal fun validSudrfLocators(keys:Set<String>):Boolean {
        val ids=keys.intersect(setOf("case_id","case_uid","_uid"))
        return ids.size==1 || ids==setOf("case_id","case_uid")
    }

    /** Manual paste only. Search context on a verified Moscow court detail
     * path is unnecessary and may contain a participant name. Never store it.
     * Sync validator remains strict and all app fetches use canonical HTTPS. */
    fun fromUserInput(raw:String?):String? {
        val pasted=raw?.trim()?.takeIf{it.length in 1..4096} ?: return null
        if(pasted.any{it.code<32 || it.code==127})return null
        // Decode one HTML-escaped query separator layer only for a public
        // SUDRF module path. Other URL input stays unchanged and strict.
        val input=try{
            val base=URI(pasted.substringBefore('?'))
            val host=base.host?.lowercase(java.util.Locale.ROOT)
            if(host!=null && isSudrfHost(host) && base.rawPath=="/modules.php" && '?' in pasted){
                pasted.substringBefore('?')+"?"+pasted.substringAfter('?')
                    .replace("\\&amp;","&").replace("&amp;","&")
            }else pasted
        }catch(_:Exception){return null}
        if(input.any{it=='\\'})return null
        return try{
            val uri=URI(input)
            val host=uri.host?.lowercase(java.util.Locale.ROOT) ?: return null
            if(uri.scheme?.lowercase(java.util.Locale.ROOT) !in setOf("http","https") || uri.userInfo!=null || uri.port!=-1 ||
                uri.fragment!=null || uri.rawAuthority?.lowercase(java.util.Locale.ROOT)!=host)return null
            val path=uri.rawPath ?: return null
            val query=uri.rawQuery
            val base="https://"+host+path
            if(host in setOf("mos-gorsud.ru","www.mos-gorsud.ru") && query!=null){
                if(!mgPath.matches(path))return null
                val keys=mutableSetOf<String>()
                val accepted=setOf("participant","courtAlias","caseNumber","back")
                for(field in query.split('&')){
                    val parts=field.split('=',limit=2)
                    if(parts.size!=2 || parts[0] !in accepted || !keys.add(parts[0]))return null
                }
                safeUrl(base)
            }else safeUrl(base+(query?.let{"?"+it}?:""))
        }catch(_:Exception){null}
    }
    private fun sudrfQuery(raw:String?):Boolean {
        if(raw==null)return false
        val values=mutableMapOf<String,String>()
        val fields=raw.split('&')
        if(fields.size !in 3..12)return false
        for(field in fields){
            val parts=field.split('=',limit=2)
            if(parts.size!=2 || parts[0].isEmpty() || parts[1].isEmpty() || values.put(parts[0],parts[1])!=null)return false
        }
        if(values["name"]!="sud_delo" || values["name_op"]!="case" ||
            ("delo_id" in values && "_deloId" in values) || ("new" in values && "_new" in values))return false
        if(!validSudrfLocators(values.keys))return false
        return values.all{(k,v)->when(k){
            "name","name_op" -> true
            "case_id" -> Regex("[0-9]{1,20}").matches(v) && v.any{it!='0'}
            "case_uid","_uid" -> uuid.matches(v) || uidPattern.matches(v)
            "delo_id","_deloId","srv_num" -> Regex("[0-9]{1,10}").matches(v) && v.any{it!='0'}
            "new","_new" -> Regex("[0-9]{1,10}").matches(v)
            "_hideJudge" -> v in setOf("0","1")
            else -> false
        }}
    }
    fun eligible(case:PersonalReaderCase):Boolean =
        validRef(case.caseRef) && safeUrl(case.publicUrl)!=null && validUid(case.uid)
}
