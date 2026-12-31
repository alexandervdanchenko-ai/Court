import CourtCore
import Foundation
import SwiftUI

/// Separate synthetic-only fixture; no product root, reader, origin or storage.
private struct SyntheticRow: Identifiable {
    let id:String
    let record:PersonalReaderCase
    let agenda:Bool

    init(_ id:String,_ json:String,agenda:Bool=false) {
        self.id=id
        self.agenda=agenda
        guard let value=try? JSONDecoder().decode(PersonalReaderCase.self,from:Data(json.utf8)) else {
            preconditionFailure("SYNTHETIC_ROW_INVALID")
        }
        self.record=value
    }
}

@main
struct SyntheticRowFixtureApp: App {
    var body: some Scene {
        WindowGroup {
            SyntheticRowFixtureRoot()
        }
    }
}

@MainActor
private struct SyntheticRowFixtureRoot: View {
    private let reference=PersonalHearingDate.parse("2030-01-02")!.date
    private let rows=[
        SyntheticRow("blank",#"{"number":" \t ","court_name":"\u00a0","instance":"\n","next_hearing":""}"#),
        SyntheticRow("known",#"{"number":"  Учебное  дело  ","court_name":" Учебный  суд ","instance":" Учебная  инстанция ","next_hearing":"2030-01-02 00:00"}"#),
        SyntheticRow("dateonly",#"{"number":"Учебная запись","court_name":"Учебный суд","instance":"","next_hearing":"2030-01-03"}"#,agenda:true),
        SyntheticRow("invalid",#"{"number":"Учебная проверка","court_name":"Учебный суд","instance":"","next_hearing":"2030-02-31"}"#)
    ]

    private var exactDisplayValues:Bool {
        let blank=PersonalCaseRowDisplay(rows[0].record)
        let known=PersonalCaseRowDisplay(rows[1].record)
        let dateOnly=PersonalCaseRowDisplay(rows[2].record)
        let invalid=PersonalCaseRowDisplay(rows[3].record)
        return blank.number=="№ не указан" && blank.court=="Суд не указан" && blank.instance==nil &&
            known.number=="№ Учебное  дело" && known.court=="Учебный  суд" && known.instance=="Учебная  инстанция" &&
            dateOnly.number=="№ Учебная запись" && dateOnly.court=="Учебный суд" && dateOnly.instance==nil &&
            invalid.number=="№ Учебная проверка" && invalid.court=="Учебный суд" && invalid.instance==nil
    }

    var body: some View {
        ScrollView {
            VStack(alignment:.leading,spacing:8) {
                // Exact native Swift string contract, independent of AX whitespace behavior.
                Text(exactDisplayValues ? "SYNTHETIC_DISPLAY_VALUES_PASS" : "SYNTHETIC_DISPLAY_VALUES_FAIL")
                    .accessibilityIdentifier("fixture.display.contract")
                ForEach(rows) { item in
                    let display=PersonalCaseRowDisplay(item.record)
                    PersonalCasePresentationRow(c:item.record,agenda:item.agenda,reference:reference)
                        .accessibilityIdentifier("fixture."+item.id+".row")
                    // Fixture-only evidence for exact strings used by the real Text nodes.
                    // Product combined AX labels deliberately ignore child elements.
                    Text(display.number).accessibilityIdentifier("fixture."+item.id+".number")
                    Text(display.court).accessibilityIdentifier("fixture."+item.id+".court")
                    Text(display.instance ?? "SYNTHETIC_INSTANCE_OMITTED")
                        .accessibilityIdentifier("fixture."+item.id+".instance")
                    Divider()
                }
            }.padding(12)
        }
    }
}
