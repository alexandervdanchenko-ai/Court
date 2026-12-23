import XCTest
@testable import CourtCore

final class PersonalReaderSelectionTests:XCTestCase {
    func testSelectionNeverCrossesAuthenticatedSnapshot() throws {
        let first=PersonalReaderCase(number:"synthetic-one",court_name:"Synthetic court",
                                     instance:"test",next_hearing:"2026-12-25")
        let second=PersonalReaderCase(number:"synthetic-two",court_name:"Another synthetic court",
                                      instance:"test",next_hearing:"")
        func snapshot(_ rows:[PersonalReaderCase],node:String="synthetic-node",upload:String="synthetic-upload") -> PersonalReaderSnapshot {
            PersonalReaderSnapshot(v:3,node:node,upload_id:upload,generated:1,cases:rows)
        }
        let original=snapshot([first,second])
        let selected=try XCTUnwrap(PersonalReaderSelection(record:second,snapshot:original))
        XCTAssertEqual(selected.resolve(in:original),second)
        XCTAssertNil(selected.resolve(in:snapshot([first,second],upload:"synthetic-new")))
        XCTAssertNil(selected.resolve(in:snapshot([first,second],node:"synthetic-other")))
        XCTAssertNil(selected.resolve(in:snapshot([first])))
        XCTAssertNil(PersonalReaderSelection(record:second,snapshot:snapshot([first])))
        let duplicate=snapshot([first,first])
        XCTAssertEqual(PersonalReaderSelection(record:first,snapshot:duplicate)?.resolve(in:duplicate),first)
    }
}
