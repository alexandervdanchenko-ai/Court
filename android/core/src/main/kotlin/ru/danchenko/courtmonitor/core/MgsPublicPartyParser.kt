package ru.danchenko.courtmonitor.core

import kotlinx.serialization.Serializable
import org.jsoup.nodes.Document
import org.jsoup.nodes.Element
import org.jsoup.nodes.TextNode

/** Confirmed published plaintiff/defendant labels from the exact MGS card.
 * Separate checkedAt: a later hearing check may lack a usable party block.
 * No claim that the public card lists all participants. Never sent to PC. */
@Serializable
data class MgsPublicParties(val plaintiffs:List<String>,val defendants:List<String>,val checkedAt:Long){
    override fun toString()="MgsPublicParties(redacted)"
    internal fun validated():MgsPublicParties {
        require(checkedAt in 1..4_102_444_800L && plaintiffs.isNotEmpty() && defendants.isNotEmpty())
        PersonalCaseDetails("unknown",null,null,"",plaintiffs,defendants,false).validated()
        return this
    }
}

/** Saved MGS public fixture structure: one Стороны .row, role in direct
 * p.table-bold-text, name in following direct text, br separates names.
 * Unknown role is never reclassified, unrelated elements never harvested. */
internal object MgsPublicPartyParser {
    private fun norm(raw:String)=raw.replace(Regex("[\\s\\u00a0]+")," ").trim()
    private fun visible(element:Element)= (listOf(element)+element.parents()).none {
        it.hasAttr("hidden") || it.attr("aria-hidden").equals("true",true) ||
            it.hasClass("g-hidden") || Regex("(?:display:none|visibility:hidden)",RegexOption.IGNORE_CASE)
                .containsMatchIn(it.attr("style").replace(Regex("\\s+"),""))
    }
    fun parse(doc:Document,now:Long):MgsPublicParties? {
        val rows=doc.select(".card-sud .row").filter{row->norm(row.selectFirst(".left")?.text().orEmpty())=="Стороны"}
        val row=rows.singleOrNull()?.takeIf(::visible) ?:return null
        val right=row.select("> .right").singleOrNull()?.takeIf(::visible) ?:return null
        val plaintiffs=mutableListOf<String>();val defendants=mutableListOf<String>()
        var role:String?=null;val buf=StringBuilder()
        fun flush():Boolean {
            val name=norm(buf.toString());buf.clear()
            if(name.isEmpty())return true
            if(role==null)return false
            if(Character.codePointCount(name,0,name.length)>512 || name.any{it.code<32||it.code==127||it.code in 0x202a..0x202e||it.code in 0x2066..0x2069})return false
            when(role){"Истец"->plaintiffs.add(name);"Ответчик"->defendants.add(name)}
            return true
        }
        for(node in right.childNodes())when(node){
            is TextNode->{
                val raw=node.wholeText
                if(raw.any{it.code<32 && it!='\n' && it!='\r' && it!='\t' || it.code==127 || it.code in 0x202a..0x202e || it.code in 0x2066..0x2069})return null
                buf.append(raw)
            }
            is Element->when(node.tagName()){
                "p"->{
                    if(!visible(node) || !node.hasClass("table-bold-text") || node.childrenSize()!=0 || !flush())return null
                    val label=norm(node.text())
                    if(!label.matches(Regex("[\\p{L} -]{1,64}")))return null
                    role=label
                }
                "br"->{if(!visible(node) || !flush())return null}
                else->return null
            }
            else->return null
        }
        if(!flush() || plaintiffs.isEmpty() || defendants.isEmpty())return null
        return MgsPublicParties(plaintiffs,defendants,now).validated()
    }
}
