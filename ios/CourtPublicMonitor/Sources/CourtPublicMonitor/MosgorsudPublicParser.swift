import CourtCore
import Foundation
import SwiftSoup

public enum PublicCheckStatus:String,Sendable {
    case verified, unchanged, needsConfirmation, unsupported, manualRequired
    case unavailable, identityMismatch, partial, cancelled, cooldown
}

public struct PublicCaseIdentity:Equatable,Sendable {
    public let url:String
    public let number:String
    public let court:String
    public let uid:String?
}

public struct PublicHearing:Equatable,Hashable,Sendable {
    public let date:String
    public let time:String?
    public let eventType:String
    public let stage:String
    public let room:String
    public let result:String

    // No inferred hearing type from a case category or missing label.
    var key:String { date+"|"+(time ?? "")+"|"+stage }
}

public struct PublicObservation:Equatable,Sendable {
    public let identity:PublicCaseIdentity
    public let status:String
    public let result:String
    public let hearings:[PublicHearing]
    public let checkedAt:Int64
}

public struct PublicCheckResult:Sendable {
    public let status:PublicCheckStatus
    /// First verified source identity is a proposal. Caller must explicitly
    /// confirm it before storing as a monitored case or applying updates.
    public let proposal:PublicObservation?
    public let lastGood:PublicObservation?
}

enum MonitorFailure:Error {
    case status(PublicCheckStatus)
}

/// A single supported public source. No search by participant/name, no KAD
/// request, no private cabinet. No HTML rendering, scripts or subresources.
public enum MosgorsudPublicParser {
    public static let maxHTML=2*1024*1024

    public static func canonical(_ raw:String) -> String? {
        guard let safe=PublicCaseLink.canonical(raw),
              let parts=URLComponents(string:safe),
              let host=parts.host,["mos-gorsud.ru","www.mos-gorsud.ru"].contains(host),
              parts.query==nil else { return nil }
        return "https://www.mos-gorsud.ru"+parts.percentEncodedPath
    }

    private static func normalized(_ text:String) -> String {
        text.split(whereSeparator:{ $0.isWhitespace }).joined(separator:" ")
    }

    private static func match(_ text:String,_ regex:String)->Bool {
        text.range(of:regex,options:.regularExpression)==(text.startIndex..<text.endIndex)
    }

    private static func number(_ raw:String)->String? {
        let value=normalized(raw)
            .components(separatedBy:"~")[0].components(separatedBy:"∼")[0]
            .components(separatedBy:" (")[0].replacingOccurrences(of:" ",with:"")
            .lowercased()
        guard match(value,"[0-9а-яa-z]{1,5}[-/][0-9а-яa-z/-]{1,50}/[0-9]{4}") else { return nil }
        return value.replacingOccurrences(of:"(?<![0-9])0+(?=[0-9])",with:"",options:.regularExpression)
    }

    private static func court(_ raw:String)->String {
        normalized(raw).lowercased().replacingOccurrences(of:"ё",with:"е")
            .replacingOccurrences(of:"\\s*\\([^)]*\\)\\s*",with:" ",options:.regularExpression)
            .replacingOccurrences(of:"\\s+(?:г\\.\\s*москвы|города москвы)$",with:"",options:.regularExpression)
            .trimmingCharacters(in:.whitespacesAndNewlines)
    }

    private static func uid(_ raw:String)->String? {
        var value=raw.uppercased().replacingOccurrences(of:"[‐‑‒–—―−]",with:"-",options:.regularExpression)
            .filter { !$0.isWhitespace }
        if value.count>=4 {
            let i=value.index(value.startIndex,offsetBy:2)
            let j=value.index(i,offsetBy:2)
            if let latin=["РС":"RS","ОС":"OS","МС":"MS","КС":"KS"][String(value[i..<j])] {
                value.replaceSubrange(i..<j,with:latin)
            }
        }
        return PublicCaseLink.validUid(value) ? value : nil
    }

    private static func hearingType(_ stage:String)->String {
        switch normalized(stage).lowercased() {
        case "заседание","судебное заседание": return "hearing"
        case "предварительное заседание","предварительное судебное заседание": return "preliminary"
        case "беседа": return "conversation"
        case "собеседование": return "interview"
        case "подготовка дела","подготовка дела к судебному разбирательству": return "preparation"
        default: return "unknown"
        }
    }

    private static func text(_ element:Element?) throws -> String {
        guard let element=element else { return "" }
        return normalized(try element.text())
    }

    private static func parseHearing(_ date:String,stage:String,room:String,result:String) throws -> PublicHearing {
        guard let hearing=PersonalHearingDate.parse(date) else { throw MonitorFailure.status(.partial) }
        let parts=PersonalAgenda.calendar.dateComponents([.year,.month,.day],from:hearing.date)
        guard let year=parts.year,(1900...9998).contains(year),let month=parts.month,let day=parts.day,
              stage.utf8.count<=512,room.utf8.count<=248,result.utf8.count<=512 else {
            throw MonitorFailure.status(.partial)
        }
        return PublicHearing(date:String(format:"%04d-%02d-%02d",year,month,day),
                             time:hearing.hasKnownTime ? PersonalAgenda.timeText(hearing.date) : nil,
                             eventType:hearingType(stage),stage:stage,room:room,result:result)
    }

    /// Parse only a response already bound to the exact requested HTTPS
    /// MGS card URL. First observation requires human identity confirmation.
    static func parse(url:String,body:Data,expected:PublicCaseIdentity?,now:Int64) throws -> PublicObservation {
        guard canonical(url)==url,body.count>0,body.count<=maxHTML,
              let html=String(data:body,encoding:.utf8),(1...4_102_444_800).contains(now) else {
            throw MonitorFailure.status(.partial)
        }
        // Cheap input budget before constructing a DOM, then only fixed selectors.
        guard html.utf8.filter({ $0==60 }).count<=60_000 else { throw MonitorFailure.status(.partial) }
        let doc=try SwiftSoup.parse(html)
        if !(try doc.select("input[name=captcha],iframe[title*=SmartCaptcha],iframe[src*=smartcaptcha],.smart-captcha")).isEmpty() {
            throw MonitorFailure.status(.manualRequired)
        }
        try doc.select("script,style,svg,noscript,.copy__copy,.copy__copied,.hint").remove()
        let visible=try doc.text()
        if visible.range(of:"Я не робот|подтвердите, что вы не робот|проверк\\w* браузер|Доступ ограничен|Access denied|DDoS",
                         options:[.regularExpression,.caseInsensitive]) != nil {
            throw MonitorFailure.status(.manualRequired)
        }
        if visible.range(of:"сведения временно недоступны|раздел временно недоступен|ошибка сервера|сервис временно недоступен",
                         options:[.regularExpression,.caseInsensitive]) != nil {
            throw MonitorFailure.status(.partial)
        }
        let cards=try doc.select(".card-sud").array()
        guard cards.count==1 else { throw MonitorFailure.status(.partial) }
        let breadcrumbs=try doc.select("ul.breadcrumb li").array().map { try text($0) }.filter {
            $0.range(of:"(?<![\\p{L}\\p{N}_])суд(?![\\p{L}\\p{N}_])",options:[.regularExpression,.caseInsensitive]) != nil
        }
        let courts=Set(breadcrumbs.map(court))
        guard courts.count==1,let courtName=breadcrumbs.first,!courtName.isEmpty,courtName.utf8.count<=512 else {
            throw MonitorFailure.status(.partial)
        }
        var info=[String:String]()
        for row in try cards[0].select(".row").array() {
            let left=try row.select(".left").array(),right=try row.select(".right").array()
            guard left.count==1,right.count==1 else { continue }
            let key=try text(left[0])
            // Keep only explicit public case identity/status fact fields;
            // never read a party, document, note or unknown row into info.
            let numberField=(key.hasPrefix("Номер дела") || key.hasPrefix("Номер жалобы")) &&
                !key.contains("связанного") && !key.contains("инстанции")
            guard numberField || ["Уникальный идентификатор дела","Состояние дела","Результат рассмотрения",
                                  "Решение по заявлению","Решение суда"].contains(key) else { continue }
            let value=try text(right[0])
            if let old=info[key],old != value { throw MonitorFailure.status(.partial) }
            info[key]=value
        }
        let rawNumbers=info.filter {
            ($0.key.hasPrefix("Номер дела") || $0.key.hasPrefix("Номер жалобы")) &&
            !$0.key.contains("связанного") && !$0.key.contains("инстанции")
        }.values
        let parsedNumbers=rawNumbers.compactMap(number)
        let numbers=Set(parsedNumbers)
        guard parsedNumbers.count==rawNumbers.count,numbers.count==1,let actualNumber=numbers.first else { throw MonitorFailure.status(.partial) }
        let rawUid=info["Уникальный идентификатор дела"]
        let actualUid=rawUid.flatMap(uid)
        if let raw=rawUid,!raw.isEmpty,actualUid==nil { throw MonitorFailure.status(.partial) }
        let actual=PublicCaseIdentity(url:url,number:actualNumber,court:courtName,uid:actualUid)
        if let prior=expected {
            guard canonical(prior.url)==url,number(prior.number)==actualNumber,court(prior.court)==court(courtName),
                  prior.uid.map({ $0==actualUid }) ?? true else {
                throw MonitorFailure.status(.identityMismatch)
            }
        }
        var hearings=[PublicHearing]()
        var explicitEmpty=false,foundHearingTable=false
        let tabs=try doc.select("li.tablist__tab").array()
        for panel in try doc.select("li.tablist__panel").array() {
            let panelID=try panel.attr("data-tab")
            guard !panelID.isEmpty else { continue }
            let linked=try tabs.filter { try $0.attr("data-tab")==panelID }
            guard linked.count==1,let tab=linked.first else { continue }
            let name=try text(tab).lowercased()
            guard name.contains("заседани") else { continue }
            if try panel.text().range(of:"судебные заседания не назначены|заседаний не назначено",options:[.regularExpression,.caseInsensitive]) != nil {
                explicitEmpty=true
            }
            for table in try panel.select("table").array() {
                let keys=try table.select("thead th").array().map { try text($0).lowercased() }
                guard let dateIndex=keys.firstIndex(where:{ $0=="дата" || $0=="дата и время" }),
                      let resultIndex=keys.firstIndex(of:"результат"),
                      keys.contains("зал") || keys.contains("стадия"),Set(keys).count==keys.count else { continue }
                let rows=try table.select("tbody > tr").array()
                if rows.isEmpty { continue }
                foundHearingTable=true
                for row in rows {
                    let cells=try row.children().array().filter { $0.tagName()=="td" }.map { try text($0) }
                    guard cells.count==keys.count else { throw MonitorFailure.status(.partial) }
                    let stage=keys.firstIndex(of:"стадия").map { cells[$0] } ?? ""
                    let room=keys.firstIndex(of:"зал").map { cells[$0] } ?? ""
                    var date=cells[dateIndex]
                    if let timeIndex=keys.firstIndex(of:"время"),!cells[timeIndex].isEmpty {
                        date+=" "+cells[timeIndex]
                    }
                    let event=try parseHearing(date,stage:stage,room:room,result:cells[resultIndex])
                    if let prior=hearings.first(where:{ $0.key==event.key }),prior != event {
                        throw MonitorFailure.status(.partial)
                    }
                    if !hearings.contains(event) { hearings.append(event) }
                    guard hearings.count<=4096 else { throw MonitorFailure.status(.partial) }
                }
            }
        }
        guard foundHearingTable || explicitEmpty,!(foundHearingTable && explicitEmpty) else {
            throw MonitorFailure.status(.partial)
        }
        let status=info["Состояние дела"] ?? ""
        let result=["Результат рассмотрения","Решение по заявлению","Решение суда"]
            .compactMap { info[$0] }.first { !$0.isEmpty } ?? ""
        guard !status.isEmpty || !result.isEmpty,status.utf8.count<=512,result.utf8.count<=512 else {
            throw MonitorFailure.status(.partial)
        }
        hearings.sort { ($0.date,$0.time ?? "",$0.stage)<($1.date,$1.time ?? "",$1.stage) }
        // A new observed UID is not silently saved over an existing consent.
        return PublicObservation(identity:expected ?? actual,status:status,result:result,hearings:hearings,checkedAt:now)
    }
}
