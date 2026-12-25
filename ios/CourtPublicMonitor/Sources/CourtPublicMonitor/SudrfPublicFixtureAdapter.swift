import CourtCore
import Foundation
import SwiftSoup

/// Separate fixture-stage SUDRF adapter. No default transport and not
/// registered in the current Mosgorsud manual monitor or local registry.
public struct SudrfCardIdentity:Equatable,Sendable {
    public let url:String
    public let number:String
    public let court:String
    public let instance:String
    public let uid:String?
    public let courtZone:String
}
public struct SudrfCardFacts:Equatable,Sendable {
    public let identity:SudrfCardIdentity
    public let status:String
    public let result:String
    public let events:[PublicHearing]
    public let checkedAt:Int64
}
public struct SudrfFixtureResult:Sendable {
    public let status:PublicCheckStatus
    public let proposal:SudrfCardFacts?
    public let lastGood:SudrfCardFacts?
}

public enum SudrfPublicFixtureAdapter {
    private static let maxHTML=MosgorsudPublicParser.maxHTML

    public static func canonical(_ raw:String)->String? {
        guard let safe=PublicCaseLink.canonical(raw),
              let parts=URLComponents(string:safe),
              let host=parts.host,host.hasSuffix(".sudrf.ru"),
              parts.path=="/modules.php",parts.query!=nil else { return nil }
        return safe
    }
    /// Only the evidenced Moscow region / Second KSOYU zone. No inferred
    /// timezone for otherwise supported public cards in unknown regions.
    public static func verifiedZone(_ url:String)->String? {
        guard let safe=canonical(url),let host=URLComponents(string:safe)?.host else { return nil }
        return host.hasSuffix(".mo.sudrf.ru") || host.hasSuffix("--mo.sudrf.ru") || host=="2kas.sudrf.ru" ?
            "Europe/Moscow" : nil
    }
    private static func norm(_ raw:String)->String { raw.split(whereSeparator:{ $0.isWhitespace }).joined(separator:" ") }
    private static func lower(_ raw:String)->String { norm(raw).lowercased().replacingOccurrences(of:"ё",with:"е") }
    private static func exact(_ value:String,_ pattern:String)->Bool {
        value.range(of:pattern,options:.regularExpression)==(value.startIndex..<value.endIndex)
    }
    private static func number(_ value:String)->String? {
        let cleaned=norm(value).replacingOccurrences(of:"^(?:ДЕЛО|МАТЕРИАЛ|ЖАЛОБА|ПРОИЗВОДСТВО)\\s*№\\s*",
                                                             with:"",options:[.regularExpression,.caseInsensitive])
            .replacingOccurrences(of:" ",with:"").lowercased()
        return exact(cleaned,"[а-яёa-z0-9][а-яёa-z0-9/()-]{1,60}/[0-9]{4}") ? cleaned : nil
    }
    private static func normalizedUID(_ value:String)->String? {
        var cleaned=value.uppercased().replacingOccurrences(of:"[‐‑‒–—―−]",with:"-",options:.regularExpression)
            .filter { !$0.isWhitespace }
        if cleaned.count>=4 {
            let start=cleaned.index(cleaned.startIndex,offsetBy:2)
            let end=cleaned.index(start,offsetBy:2)
            if let latin=["РС":"RS","ОС":"OS","МС":"MS","КС":"KS"][String(cleaned[start..<end])] {
                cleaned.replaceSubrange(start..<end,with:latin)
            }
        }
        return PublicCaseLink.validUid(cleaned) ? cleaned : nil
    }
    private static func instance(_ title:String)->String? {
        let value=lower(title)
        if value.contains("кассац") || value.contains("вступивш") { return "Кассация" }
        if value.contains("апелляц") { return "Апелляция" }
        if value.contains("первая инстанция") || value.contains("материал") { return "Первая инстанция" }
        return nil
    }
    private static func eventType(_ label:String)->String {
        switch lower(label) {
        case "заседание","судебное заседание": return "hearing"
        case "предварительное заседание","предварительное судебное заседание": return "preliminary"
        case "беседа": return "conversation"
        case "собеседование": return "interview"
        case "подготовка дела","подготовка дела к судебному разбирательству","подготовка к судебному разбирательству": return "preparation"
        default: return "unknown"
        }
    }
    private static func groups(_ raw:String,_ pattern:String)throws->[String] {
        let regex=try NSRegularExpression(pattern:pattern,options:.caseInsensitive)
        let ns=raw as NSString
        return regex.matches(in:raw,range:NSRange(location:0,length:ns.length)).compactMap { match in
            let group=match.range(at:1)
            return group.location==NSNotFound ? nil : ns.substring(with:group).lowercased()
        }
    }
    private static func charset(_ value:String)throws->String.Encoding {
        switch value {
        case "utf-8","utf8": return .utf8
        case "windows-1251","cp1251": return .windowsCP1251
        default: throw MonitorFailure.status(.partial)
        }
    }
    private static func decode(_ body:Data,contentType:String)throws->String {
        guard !body.isEmpty,body.count<=maxHTML else { throw MonitorFailure.status(.partial) }
        let http=try groups(contentType,"charset\\s*=\\s*[\"']?([a-z0-9_-]+)").map(charset)
        let prefix=String(decoding:body.prefix(8192),as:UTF8.self)
        let meta=try groups(prefix,"<meta[^>]*charset\\s*=\\s*[\"']?([a-z0-9_-]+)").map(charset)
        let encodings=Set((http+meta).map { $0.rawValue })
        guard encodings.count<=1,let text=String(data:body,encoding:(http+meta).first ?? .utf8) else {
            throw MonitorFailure.status(.partial)
        }
        let html=text.hasPrefix("\u{FEFF}") ? String(text.dropFirst()) : text
        guard html.utf8.filter({ $0==60 }).count<=60_000 else { throw MonitorFailure.status(.partial) }
        return html
    }
    private static func text(_ element:Element?)throws->String {
        guard let element=element else { return "" }
        return norm(try element.text())
    }
    private static func rows(_ table:Element)throws->[[String]] {
        try table.select("tr").array().filter { row in
            guard let nearest=row.parents().array().first(where:{ $0.tagName()=="table" }) else { return false }
            return nearest===table
        }.map { row in
            try row.children().array().filter { $0.tagName()=="td" || $0.tagName()=="th" }.map { try text($0) }
        }.filter { !$0.isEmpty }
    }
    private static func column(_ headers:[String],_ choices:[String])throws->Int? {
        for label in choices {
            let matches=headers.indices.filter { headers[$0].contains(label) }
            if matches.count>1 { throw MonitorFailure.status(.partial) }
            if let first=matches.first { return first }
        }
        return nil
    }
    private static func makeEvent(date:String,time:String,label:String,room:String,result:String)throws->PublicHearing {
        guard exact(date,"[0-9]{2}\\.[0-9]{2}\\.[0-9]{4}"),!label.isEmpty,label.utf8.count<=512,
              room.utf8.count<=248,result.utf8.count<=512,
              time.isEmpty || exact(time,"(?:[01]?[0-9]|2[0-3]):[0-5][0-9]"),
              let parsed=PersonalHearingDate.parse(date+(time.isEmpty ? "" : " "+time)) else {
            throw MonitorFailure.status(.partial)
        }
        let components=PersonalAgenda.calendar.dateComponents([.year,.month,.day],from:parsed.date)
        guard let y=components.year,(1900...9998).contains(y),let m=components.month,let d=components.day else {
            throw MonitorFailure.status(.partial)
        }
        return PublicHearing(date:String(format:"%04d-%02d-%02d",y,m,d),
                             time:parsed.hasKnownTime ? PersonalAgenda.timeText(parsed.date) : nil,
                             eventType:eventType(label),stage:label,room:room,result:result)
    }
    private static func parse(url:String,zone:String,html:String,expected:SudrfCardIdentity?,now:Int64)throws->SudrfCardFacts {
        let doc=try SwiftSoup.parse(html)
        if !(try doc.select("input[name=captcha],iframe[title*=SmartCaptcha],iframe[src*=smartcaptcha],.smart-captcha")).isEmpty() {
            throw MonitorFailure.status(.manualRequired)
        }
        try doc.select("script,style,svg,noscript,.mobile-lawcase,.block-mobile,[class*=mobile-lawcase],[class*=block-mobile]").remove()
        let visible=try doc.text()
        if visible.range(of:"Я не робот|подтвердите, что вы не робот|проверочн\\w* код|проверк\\w* браузер|Доступ ограничен|Access denied|DDoS",
                         options:[.regularExpression,.caseInsensitive]) != nil { throw MonitorFailure.status(.manualRequired) }
        if visible.range(of:"Информация временно недоступна|сведения временно недоступны|раздел временно недоступен|ошибка сервера",
                         options:[.regularExpression,.caseInsensitive]) != nil { throw MonitorFailure.status(.partial) }
        let modern=try doc.select("#case_window").array().filter { !(try $0.select(".case-num")).isEmpty() }
        let classic=try doc.select("#content").array().filter { !(try $0.select(".casenumber")).isEmpty() }
        guard modern.count+classic.count==1,let card=modern.first ?? classic.first else {
            throw MonitorFailure.status(.partial)
        }
        let isModern = !modern.isEmpty
        let nums=try card.select(isModern ? ".case-num" : ".casenumber").array().map { try text($0) }
        guard nums.count==1,let rawNumber=nums.first,let actualNumber=number(rawNumber) else {
            throw MonitorFailure.status(.partial)
        }
        let heading=try doc.select(".heading_title").array()
        let courtElements=heading.isEmpty ? try doc.select("title").array() : heading
        let courts=try courtElements.map { try text($0) }
        guard courts.count==1,let courtName=courts.first,!courtName.isEmpty,courtName.utf8.count<=512 else { throw MonitorFailure.status(.partial) }
        let instanceRoot:Element=isModern ? doc : card
        let instanceNames=try instanceRoot.select(isModern ? ".name-instanse" : ".title").array()
            .map { try text($0) }.compactMap(instance)
        guard Set(instanceNames).count==1,let actualInstance=instanceNames.first else { throw MonitorFailure.status(.partial) }
        var tabs=[String:String]()
        for tab in try card.select(isModern ? "li[id^=tab_id_]" : "li[id^=tab]").array() {
            let raw=try tab.attr("id")
            let key=String(raw.dropFirst(isModern ? "tab_id_".count : "tab".count))
            guard exact(key,isModern ? "[A-Za-z0-9_]+" : "[0-9]+") else { continue }
            let name=try lower(text(tab))
            if let old=tabs[key],old != name { throw MonitorFailure.status(.partial) }
            tabs[key]=name
        }
        var panels=[(String,Element)]()
        for panel in try card.select(isModern ? "div[id^=tab_content_]" : "div[id^=cont]").array() {
            let raw=try panel.attr("id")
            let key=String(raw.dropFirst(isModern ? "tab_content_".count : "cont".count))
            if let name=tabs[key] { panels.append((name,panel)) }
        }
        var info=[String:String]()
        let known=Set(["уникальный идентификатор дела","состояние дела","результат рассмотрения","решение","решение суда"])
        for (name,panel) in panels where ["дело","материал","производство","жалоба"].contains(name) {
            for table in try panel.select("table").array() {
                for values in try rows(table) {
                    guard values.count==2 else { continue }
                    let field=lower(values[0])
                    guard known.contains(field) else { continue }
                    if let previous=info[field],previous != values[1] { throw MonitorFailure.status(.partial) }
                    info[field]=values[1]
                }
            }
        }
        let rawUid=info["уникальный идентификатор дела"] ?? ""
        let seenUid=rawUid.isEmpty ? nil : normalizedUID(rawUid)
        if !rawUid.isEmpty,seenUid==nil { throw MonitorFailure.status(.partial) }
        let urlUid=URLComponents(string:url)?.queryItems?.first(where: {
            ["case_uid","_uid"].contains($0.name) && $0.value.map({ PublicCaseLink.validUid($0) })==true
        })?.value
        if let urlUid=urlUid,seenUid != urlUid { throw MonitorFailure.status(.identityMismatch) }
        let actual=SudrfCardIdentity(url:url,number:actualNumber,court:courtName,instance:actualInstance,uid:seenUid,courtZone:zone)
        if let expected=expected {
            guard expected.url==url,expected.number==actualNumber,lower(expected.court)==lower(courtName),
                  expected.instance==actualInstance,expected.courtZone==zone,
                  expected.uid.map({ $0==seenUid }) ?? true else { throw MonitorFailure.status(.identityMismatch) }
        }
        var events=[PublicHearing]()
        var explicitEmpty=false,foundTable=false
        for (name,panel) in panels where name.contains("движение") || name.contains("слушания") || name.contains("заседания") {
            if try panel.text().range(of:"Судебные заседания не назначены|заседаний не назначено|движение дела отсутствует",
                                      options:[.regularExpression,.caseInsensitive]) != nil { explicitEmpty=true }
            for table in try panel.select("table").array() {
                let body=try rows(table).drop(while:{ $0.count==1 })
                guard let header=body.first else { continue }
                let keys=header.map(lower)
                guard let n=try column(keys,["наименование события","событие"]),
                      let d=try column(keys,["дата события","дата"]),
                      let r=try column(keys,["результат события","результат"]) else { continue }
                let t=try column(keys,["время"])
                let h=try column(keys,["место проведения","место","зал"])
                let data=body.dropFirst()
                if data.isEmpty { continue }
                foundTable=true
                for row in data {
                    guard row.count==keys.count else { throw MonitorFailure.status(.partial) }
                    let value=try makeEvent(date:row[d],time:t.map { row[$0] } ?? "",label:row[n],
                                            room:h.map { row[$0] } ?? "",result:row[r])
                    if let prior=events.first(where:{ $0.key==value.key }),prior != value { throw MonitorFailure.status(.partial) }
                    if !events.contains(value) { events.append(value) }
                    guard events.count<=4096 else { throw MonitorFailure.status(.partial) }
                }
            }
        }
        guard foundTable || explicitEmpty,!(foundTable && explicitEmpty) else { throw MonitorFailure.status(.partial) }
        let status=info["состояние дела"] ?? ""
        let result=["результат рассмотрения","решение","решение суда"].compactMap { info[$0] }.first { !$0.isEmpty } ?? ""
        guard status.utf8.count<=512,result.utf8.count<=512,!status.isEmpty || !result.isEmpty || !events.isEmpty else {
            throw MonitorFailure.status(.partial)
        }
        events.sort { ($0.date,$0.time ?? "",$0.stage)<($1.date,$1.time ?? "",$1.stage) }
        return SudrfCardFacts(identity:expected ?? actual,status:status,result:result,events:events,checkedAt:now)
    }
    /// Evaluate only a supplied public response. No request or redirect method.
    public static func evaluate(url:String,response:PublicHTTPResponse,expected:SudrfCardIdentity?=nil,
                                previous:SudrfCardFacts?=nil,now:Int64)->SudrfFixtureResult {
        let safe=canonical(url)
        let old:SudrfCardFacts?=previous.flatMap { value in expected==value.identity && safe==value.identity.url ? value : nil }
        func outcome(_ status:PublicCheckStatus)->SudrfFixtureResult {
            SudrfFixtureResult(status:status,proposal:nil,lastGood:old)
        }
        guard let safe=safe,let zone=verifiedZone(safe) else { return outcome(.unsupported) }
        guard response.finalURL.absoluteString==safe,!(300...399).contains(response.status) else { return outcome(.identityMismatch) }
        if [401,403,429].contains(response.status) { return outcome(.manualRequired) }
        guard response.status==200 else { return outcome(.unavailable) }
        guard let contentType=response.contentType,
              ["text/html","application/xhtml+xml"].contains(contentType.components(separatedBy:";")[0].trimmingCharacters(in:.whitespaces).lowercased()),
              (1...4_102_444_800).contains(now),old.map({ now >= $0.checkedAt }) ?? true else { return outcome(.partial) }
        do {
            let html=try decode(response.data,contentType:contentType)
            let facts=try parse(url:safe,zone:zone,html:html,expected:expected,now:now)
            if expected==nil {
                return SudrfFixtureResult(status:.needsConfirmation,proposal:facts,lastGood:nil)
            }
            if let old=old {
                let keys=Set(facts.events.map { $0.key })
                guard old.events.allSatisfy({ keys.contains($0.key) }),
                      old.status.isEmpty || !facts.status.isEmpty,
                      old.result.isEmpty || !facts.result.isEmpty else { return outcome(.partial) }
                if old.status==facts.status,old.result==facts.result,old.events==facts.events {
                    return SudrfFixtureResult(status:.unchanged,proposal:nil,lastGood:facts)
                }
            }
            return SudrfFixtureResult(status:.verified,proposal:nil,lastGood:facts)
        } catch MonitorFailure.status(let status) { return outcome(status) }
        catch { return outcome(.partial) }
    }
}
