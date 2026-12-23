import Foundation
import XCTest
@testable import CourtCore

final class PersonalRegistryFilterTests: XCTestCase {
    func testSnapshotClassificationAtMoscowBoundary() throws {
        let now=try XCTUnwrap(ISO8601DateFormatter().date(from:"2026-12-22T22:30:00Z"))
        func row(_ number:String,_ hearing:String) -> PersonalReaderCase {
            PersonalReaderCase(number:number,court_name:"Synthetic court",instance:"test",next_hearing:hearing)
        }
        let cases=[row("past","2026-12-22 23:59"),row("today","2026-12-23"),
                   row("midnight","23.12.2026 00:00"),row("future","2026-12-24 10:00"),
                   row("missing",""),row("malformed","31.02.2026 09:00"),
                   row("unknown-timezone","2026-12-23T09:00:00Z")]
        func numbers(_ filter:PersonalRegistryFilter) -> [String] {
            cases.filter { filter.includes($0,today:now) }.map { $0.number }
        }
        XCTAssertEqual(numbers(.all),cases.map { $0.number })
        XCTAssertEqual(numbers(.upcoming),["today","midnight","future"])
        XCTAssertEqual(numbers(.pastDate),["past"])
        XCTAssertEqual(numbers(.withoutDate),["missing","malformed","unknown-timezone"])
        let groups=[PersonalRegistryFilter.upcoming,.pastDate,.withoutDate].flatMap(numbers)
        XCTAssertEqual(groups.count,cases.count)
        XCTAssertEqual(Set(groups),Set(cases.map { $0.number }))
        XCTAssertEqual(cases.count,7)
    }
}
