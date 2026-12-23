import CourtCore
import Foundation
import SwiftSoup

/// A manually selected public KAD card. This is not a trusted browser capture:
/// a separate future native wrapper must authenticate the committed main frame.
public struct KadManualSelection:Sendable,CustomStringConvertible {
    public let url:String
    public let number:String
    private let caseRef:String
    public var description:String { "KadManualSelection(redacted)" }

    public init?(url:String,number:String,caseRef:String,uid:String?=nil) {
        guard uid==nil,PublicCaseLink.validRef(caseRef),
              let canonical=KadManualFixtureAdapter.canonical(url),
              let expected=KadManualFixtureAdapter.normalizedNumber(number) else { return nil }
        self.url=canonical; self.number=expected; self.caseRef=caseRef
    }
}

public struct KadManualHearing:Equatable,Sendable {
    public let date:String
    public let localTime:String?
    public let place:String
}

public struct KadManualProduction:Equatable,Sendable {
    public let instance:String
    public let court:String
    public let registrationDate:String?
    public let result:String
    public let announcedHearing:KadManualHearing?
}

public struct KadManualPreview:Equatable,Sendable,CustomStringConvertible {
    public let number:String
    public let productions:[KadManualProduction]
    public let visibleChronologyRows:Int
    public var description:String { "KadManualPreview(redacted)" }
}

public struct KadManualFixtureResult:Sendable {
    public let status:PublicCheckStatus
    public let preview:KadManualPreview?
}

/// Fixture parser only. No browser, script, direct request, credentials,
/// private cabinet, persistent cache or calendar update. Header announcements
/// and visible-row count do not establish completeness of KAD chronology.
public enum KadManualFixtureAdapter {
    private static let maxHTML=MosgorsudPublicParser.maxHTML

    public static func canonical(_ raw:String)->String? {
        guard let safe=PublicCaseLink.canonical(raw),
              let parts=URLComponents(string:safe),
              parts.host=="kad.arbitr.ru",parts.path.hasPrefix("/Card/"),parts.query==nil else { return nil }
        return safe
    }

    private static func norm(_ raw:String)->String { raw.split(whereSeparator:{ $0.isWhitespace }).joined(separator:" ") }

    private static func matchGroups(_ raw:String,_ pattern:String)throws->[[String]] {
        let regex=try NSRegularExpression(pattern:pattern,options:.caseInsensitive)
        let ns=raw as NSString
        return regex.matches(in:raw,range:NSRange(location:0,length:ns.length)).map { match in
            (0..<match.numberOfRanges).map { index in
                let range=match.range(at:index)
                return range.location==NSNotFound ? "" : ns.substring(with:range)
            }
        }
    }

    static func normalizedNumber(_ raw:String)->String? {
        let cleaned=norm(raw).replacingOccurrences(of:" ",with:"")
        guard let match=(try? matchGroups(cleaned,"[АA]([0-9]{1,3})-([0-9]{1,12})/([0-9]{4})"))?.first,
              match.count==4,match[0]==cleaned else { return nil }
        return "А"+match[1]+"-"+match[2]+"/"+match[3]
    }

    private static func text(_ element:Element?)throws->String {
        guard let element=element else { return "" }
        return norm(try element.text())
    }

    private static func visible(_ element:Element)throws->Bool {
        for node in [element]+element.parents().array() {
            let aria=try node.attr("aria-hidden")
            if node.hasAttr("hidden") || node.hasClass("g-hidden") || aria.lowercased()=="true" { return false }
            let style=try node.attr("style").replacingOccurrences(of:"\\s+",with:"",options:.regularExpression)
            if style.range(of:"display:none|visibility:hidden",options:[.regularExpression,.caseInsensitive]) != nil {
                return false
            }
        }
        return true
    }

    private static func day(_ raw:String,time:String="")throws->(String,String?) {
        guard let parsed=PersonalHearingDate.parse(raw+(time.isEmpty ? "" : " "+time)) else {
            throw MonitorFailure.status(.partial)
        }
        let date=PersonalAgenda.calendar.dateComponents([.year,.month,.day],from:parsed.date)
        guard let year=date.year,(1900...9998).contains(year),let month=date.month,let day=date.day else {
            throw MonitorFailure.status(.partial)
        }
        return (String(format:"%04d-%02d-%02d",year,month,day),
                parsed.hasKnownTime ? PersonalAgenda.timeText(parsed.date) : nil)
    }

    private static func announcement(_ raw:String)throws->KadManualHearing? {
        if raw.isEmpty { return nil }
        let pattern="Следующее заседание:\\s*([0-9]{2}\\.[0-9]{2}\\.[0-9]{4})(?:\\s*,\\s*([0-9]{1,2}:[0-9]{2}))?\\s*(?:,\\s*(.{0,160}))?"
        guard let match=try matchGroups(raw,pattern).first,match.count==4,match[0]==raw else {
            throw MonitorFailure.status(.partial)
        }
        let place=norm(match[3])
        if match[2].isEmpty,place.range(of:"^[0-9]+:",options:.regularExpression) != nil {
            throw MonitorFailure.status(.partial)
        }
        let (date,time)=try day(match[1],time:match[2])
        return KadManualHearing(date:date,localTime:time,place:place)
    }

    /// The caller must pass the actual committed main-frame URL from a
    /// trusted capture wrapper. This function does not implement that
    /// native origin proof: an arbitrary string/file is not such proof.
    /// Even a valid synthetic capture is always partial, never monitoring.
    public static func preview(selection:KadManualSelection,verifiedMainFrameURL:String?,
                               html:Data,explicitUserAction:Bool)->KadManualFixtureResult {
        func failure(_ status:PublicCheckStatus)->KadManualFixtureResult {
            KadManualFixtureResult(status:status,preview:nil)
        }
        guard explicitUserAction else { return failure(.manualRequired) }
        guard let actual=verifiedMainFrameURL,canonical(actual)==selection.url else {
            return failure(.identityMismatch)
        }
        guard !html.isEmpty,html.count<=maxHTML,let raw=String(data:html,encoding:.utf8),
              raw.utf8.filter({ $0==60 }).count<=60_000 else { return failure(.partial) }
        do {
            let doc=try SwiftSoup.parse(raw)
            try doc.select("script,style,noscript,svg,template").remove()
            let challenges=try doc.select(".b-pravocaptcha-modal_wrapper,#captcha,.b-checking").array().filter { try visible($0) }
            let password=try doc.select("input[type=password]").array().contains { try visible($0) }
            if password { return failure(.manualRequired) }
            for element in challenges {
                let challengeText=try text(element)
                if !challengeText.isEmpty || !element.children().isEmpty() { return failure(.manualRequired) }
            }
            let headers=try doc.select(".b-case-header,#b-case-header").array().filter { try visible($0) }
            guard headers.count==1,let header=headers.first else {
                if !challenges.isEmpty { return failure(.manualRequired) }
                if try doc.text().range(of:"502 bad gateway|503 service unavailable|504 gateway timeout|internal server error|ошибка соединения|сайт временно недоступен",
                                        options:[.regularExpression,.caseInsensitive]) != nil {
                    return failure(.unavailable)
                }
                return failure(.partial)
            }
            let candidates=Set(try header.select(".js-case-header-case_num").array().filter { try visible($0) }
                .map { try text($0) }.compactMap(normalizedNumber))
            guard !candidates.isEmpty else { return failure(.partial) }
            guard candidates==Set([selection.number]) else { return failure(.identityMismatch) }
            guard try doc.select("#chrono_list_content").size()==1 else { return failure(.partial) }
            let rows=try doc.select("#chrono_list_content .b-chrono-item-header").array().filter { element in
                guard try visible(element),!element.hasClass("b-chrono-item-header--vks") else { return false }
                return !(try element.select(".b-case-instance")).isEmpty()
            }
            guard !rows.isEmpty,rows.count<=2000 else { return failure(.partial) }
            var seen=Set<String>()
            var productions=[KadManualProduction]()
            for row in rows {
                let id=try row.attr("data-id")
                guard !id.isEmpty,id.utf8.count<=128,seen.insert(id).inserted else { return failure(.partial) }
                let instances=try row.select(".l-col strong").array()
                let courts=try row.select(".instantion-name").array()
                guard instances.count==1,courts.count==1 else { return failure(.partial) }
                let instance=try text(instances[0]),court=try text(courts[0])
                guard !instance.isEmpty,!court.isEmpty,instance.utf8.count<=256,court.utf8.count<=512 else { return failure(.partial) }
                let regText=try text(row.select(".b-reg-date").first())
                let dates=Set(try matchGroups(regText,"[0-9]{2}\\.[0-9]{2}\\.[0-9]{4}").map { $0[0] })
                guard dates.count<=1,regText.isEmpty || !dates.isEmpty else { return failure(.partial) }
                let registered=try dates.first.map { try day($0).0 }
                let result=try text(row.select("h2.b-case-result a").first())
                guard result.utf8.count<=512 else { return failure(.partial) }
                let announcements=try row.select(".b-instanceAdditional").array()
                guard announcements.count<=1 else { return failure(.partial) }
                let hearing=try announcement(text(announcements.first))
                productions.append(KadManualProduction(instance:instance,court:court,registrationDate:registered,
                                                       result:result,announcedHearing:hearing))
            }
            let visibleCount=try doc.select("#chrono_list_content .b-chrono-item").array().filter { try visible($0) }.count
            // Header local clock has no independently verified court timezone
            // and is not an authoritative system calendar event.
            return KadManualFixtureResult(status:.partial,preview:KadManualPreview(
                number:selection.number,productions:productions,visibleChronologyRows:visibleCount))
        } catch MonitorFailure.status(let status) { return failure(status) }
        catch { return failure(.partial) }
    }
}
