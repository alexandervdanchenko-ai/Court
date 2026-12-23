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
    fun validRef(raw:String?)=raw!=null && refPattern.matches(raw)
    fun validUid(raw:String?)=raw==null || uidPattern.matches(raw)
    fun safeUrl(raw:String?):String? {
        if(raw==null || raw.length !in 1..512 || raw.any{it.code !in 33..126 || it=='%' || it=='\\'})return null
        return try{
            val u=URI(raw)
            val host=u.host ?: return null
            val path=u.rawPath ?: return null
            val query=u.rawQuery
            if (u.scheme!="https" || u.userInfo!=null || u.port!=-1 || u.fragment!=null ||
                u.rawAuthority!=host || host!=host.lowercase())return null
            val allowed=when {
                host=="kad.arbitr.ru" -> query==null && path.startsWith("/Card/") && uuid.matches(path.removePrefix("/Card/"))
                host in setOf("mos-gorsud.ru","www.mos-gorsud.ru") -> query==null && mgPath.matches(path)
                host in setOf("vsrf.ru","www.vsrf.ru") -> {
                    val id=path.removePrefix("/lk/practice/claims/")
                    query==null && path.startsWith("/lk/practice/claims/") &&
                        (uuid.matches(id) || Regex("[0-9]{1,20}(?:-[0-9]{1,20}){0,3}").matches(id))
                }
                host.endsWith(".sudrf.ru") && host.removeSuffix(".sudrf.ru").split('.').all{dnsLabel.matches(it)} ->
                    path=="/modules.php" && sudrfQuery(query)
                else -> false
            }
            raw.takeIf{allowed}
        }catch(_:Exception){null}
    }
    private fun sudrfQuery(raw:String?):Boolean {
        if(raw==null)return false
        val values=mutableMapOf<String,String>()
        for(field in raw.split('&')){
            val parts=field.split('=',limit=2)
            if(parts.size!=2 || parts[0].isEmpty() || parts[1].isEmpty() || values.put(parts[0],parts[1])!=null)return false
        }
        if(values["name"]!="sud_delo" || values["name_op"]!="case" ||
            ("delo_id" in values && "_deloId" in values) || ("new" in values && "_new" in values))return false
        val ids=listOf("case_id","case_uid","_uid").filter{it in values}
        if(ids.size!=1)return false
        return values.all{(k,v)->when(k){
            "name","name_op" -> true
            "case_id" -> Regex("[0-9]{1,20}").matches(v) && v.any{it!='0'}
            "case_uid","_uid" -> uuid.matches(v) || uidPattern.matches(v)
            "delo_id","_deloId","srv_num" -> Regex("[0-9]{1,10}").matches(v) && v.any{it!='0'}
            "new","_new","_hideJudge" -> v in setOf("0","1")
            else -> false
        }}
    }
    fun eligible(case:PersonalReaderCase):Boolean =
        validRef(case.caseRef) && safeUrl(case.publicUrl)!=null && validUid(case.uid)
}
