import CourtCore
import SwiftUI
import UIKit

// Light palette: owner-approved CourtMonitor concept 02 (neutral canvas, plum accent).
// Dark values are separate semantic colours, not an inverted screenshot.
enum CourtDesign {
    static func rgb(_ value: UInt32) -> UIColor {
        UIColor(red: CGFloat((value >> 16) & 255) / 255,
                green: CGFloat((value >> 8) & 255) / 255,
                blue: CGFloat(value & 255) / 255, alpha: 1)
    }
    static func adaptive(_ light: UInt32, _ dark: UInt32) -> Color {
        Color(uiColor: UIColor { traits in CourtDesign.rgb(traits.userInterfaceStyle == .dark ? dark : light) })
    }

    static let graphite = Color(uiColor: rgb(0x43434A))
    // Compatibility name for existing views; the light semantic accent is plum.
    static let burgundy = adaptive(0x5B3980, 0xF5A5B9)
    static let brandRule = adaptive(0x5B3980, 0xF5A5B9)
    static let canvas = adaptive(0xF5F5F7, 0x181D24)
    static let surface = adaptive(0xFFFFFF, 0x252B34)
    static let header = adaptive(0xFFFFFF, 0x39404B)
    static let raised = adaptive(0xF4F4F6, 0x303743)
    static let line = adaptive(0xE4E4E8, 0x48515E)
    static let text = adaptive(0x1E1E20, 0xF4F6F8)
    static let muted = adaptive(0x606169, 0xC0C9D4)
    static let selected = adaptive(0xEEE9F4, 0x3D4856)

    static var moscowCalendar: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Europe/Moscow") ?? .current
        calendar.locale = Locale(identifier: "ru_RU")
        return calendar
    }

    // Some courts only publish a date. Never present midnight as an appointment.
    static func hasKnownTime(_ raw: String?) -> Bool {
        DateParse.hasKnownTime(raw)
    }
    static func hearingLabel(_ c: Snapshot.Case) -> String? {
        guard let date = c.hearingDate else { return nil }
        return hasKnownTime(c.next_hearing) ? DateParse.ru(date) : DateParse.ru(date, time: false) + " · время не указано"
    }
    static func hearingClock(_ c: Snapshot.Case) -> String {
        guard let date = c.hearingDate, hasKnownTime(c.next_hearing) else { return "Время не указано" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "ru_RU")
        f.timeZone = moscowCalendar.timeZone
        f.dateFormat = "HH:mm"
        return f.string(from: date)
    }
}

struct CourtBrandHeader: View {
    let title: String
    let subtitle: String

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 8) {
                Image(systemName: "building.columns")
                Text("CourtMonitor").fontWeight(.semibold)
            }
            .font(.footnote)
            .foregroundStyle(CourtDesign.muted)
            Text(title)
                .font(.title2.weight(.bold))
                .foregroundStyle(CourtDesign.text)
                .accessibilityAddTraits(.isHeader)
            if !subtitle.isEmpty {
                Text(subtitle)
                    .font(.subheadline)
                    .foregroundStyle(CourtDesign.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(CourtDesign.header)
        .overlay(alignment: .bottom) {
            Rectangle().fill(CourtDesign.brandRule).frame(height: 3)
        }
    }
}

struct CourtSectionHeading: View {
    let title: String
    var detail: String? = nil

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(title).font(.headline).foregroundStyle(CourtDesign.text)
                .accessibilityAddTraits(.isHeader)
            Spacer(minLength: 4)
            if let detail = detail {
                Text(detail).font(.footnote).foregroundStyle(CourtDesign.muted)
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 11)
    }
}

struct CourtEmptyState: View {
    let icon: String
    let title: String
    let message: String

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Image(systemName: icon)
                .font(.title2)
                .foregroundStyle(CourtDesign.burgundy)
                .accessibilityHidden(true)
            Text(title).font(.headline).foregroundStyle(CourtDesign.text)
            Text(message).font(.subheadline).foregroundStyle(CourtDesign.muted)
        }
        .padding(20)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(CourtDesign.surface)
    }
}

struct CourtStatusLabel: View {
    let icon: String
    let title: String
    var emphasis: Bool = false

    var body: some View {
        Label(title, systemImage: icon)
            .font(.caption.weight(.medium))
            .foregroundStyle(emphasis ? CourtDesign.burgundy : CourtDesign.muted)
            .fixedSize(horizontal: false, vertical: true)
    }
}

struct CourtCaseHero: View {
    let c: Snapshot.Case

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            CourtBrandHeader(title: "№ \(c.shortNumber)", subtitle: c.court ?? "Суд не указан")
            VStack(alignment: .leading, spacing: 7) {
                if let hearing = CourtDesign.hearingLabel(c) {
                    Text("Ближайшее заседание").font(.caption.weight(.semibold)).foregroundStyle(CourtDesign.muted)
                    Label(hearing, systemImage: "calendar")
                        .font(.headline)
                        .foregroundStyle(CourtDesign.burgundy)
                } else {
                    Text("Дата заседания в данных не указана").font(.subheadline).foregroundStyle(CourtDesign.muted)
                }
                if let value = c.last_checked, !value.isEmpty {
                    CourtStatusLabel(icon: "clock", title: "Проверено: \(value)")
                }
                if c.check_status == "error" || c.check_status == "partial" {
                    CourtStatusLabel(icon: "exclamationmark.triangle", title: "Проверка неполная или с ошибкой", emphasis: true)
                }
            }
            .padding(.horizontal, 16)
            .padding(.bottom, 14)
        }
        .background(CourtDesign.surface)
    }
}
