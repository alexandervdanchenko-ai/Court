import Foundation
import XCTest

// Native synthetic number-view test; never launches real product or reader.
final class SyntheticNumberFixtureUITests: XCTestCase {
    private func assertLabel(_ identifier: String, _ expected: String, in app: XCUIApplication) {
        let item = app.descendants(matching: .any).matching(identifier: identifier).firstMatch
        for _ in 0..<4 {
            if item.exists && item.isHittable { break }
            let scroll = app.scrollViews.firstMatch
            guard scroll.exists && scroll.isHittable else { break }
            scroll.swipeUp()
        }
        XCTAssertTrue(item.waitForExistence(timeout: 10) && item.isHittable, "SYNTHETIC_NUMBER_ELEMENT_UNAVAILABLE")
        let normalized: (String) -> String = { $0.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ") }
        XCTAssertTrue(normalized(item.label) == normalized(expected), "SYNTHETIC_NUMBER_TEXT_MISMATCH")
    }

    private func assertVisualContract(in app: XCUIApplication) {
        let item = app.descendants(matching: .any).matching(identifier: "fixture.number.visual").firstMatch
        XCTAssertTrue(item.waitForExistence(timeout: 10), "SYNTHETIC_NUMBER_VISUAL_MARKER_UNAVAILABLE")
        let predicate = NSPredicate(format: "label == %@", "SYNTHETIC_NUMBER_VISUAL_PASS")
        let expectation = XCTNSPredicateExpectation(predicate: predicate, object: item)
        XCTAssertEqual(XCTWaiter.wait(for: [expectation], timeout: 20), .completed, "SYNTHETIC_NUMBER_VISUAL_MISMATCH")
        XCTAssertTrue(item.isHittable && item.label == "SYNTHETIC_NUMBER_VISUAL_PASS",
                      "SYNTHETIC_NUMBER_VISUAL_MARKER_MISMATCH")
    }

    func testNumberDesignatorInActualRow() {
        continueAfterFailure = false
        let app = XCUIApplication(bundleIdentifier: "org.synthetic.courtmonitor.number.fixture")
        app.launch()
        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 15), "SYNTHETIC_NUMBER_FIXTURE_LAUNCH_FAILED")
        assertLabel("fixture.number.contract", "SYNTHETIC_NUMBER_CONTRACT_PASS", in: app)
        assertVisualContract(in: app)
        assertLabel("fixture.bare.row", "Номер дела: 2-1/2030. Суд: Учебный суд. Дата следующего заседания в снимке не указана", in: app)
        assertLabel("fixture.bare.number", "№ 2-1/2030", in: app)
        assertLabel("fixture.prefixed.row", "Номер дела: № 2-1/2030. Суд: Учебный суд. Дата следующего заседания в снимке не указана", in: app)
        assertLabel("fixture.prefixed.number", "№ 2-1/2030", in: app)
        assertLabel("fixture.attached.row", "Номер дела: №2-1/2030. Суд: Учебный суд. Дата следующего заседания в снимке не указана", in: app)
        assertLabel("fixture.attached.number", "№ 2-1/2030", in: app)
        assertLabel("fixture.interior.row", "Номер дела: А № Б. Суд: Учебный суд. Дата следующего заседания в снимке не указана", in: app)
        assertLabel("fixture.interior.number", "№ А № Б", in: app)
        assertLabel("fixture.empty.row", "Номер дела не указан. Суд: Учебный суд. Дата следующего заседания в снимке не указана", in: app)
        assertLabel("fixture.empty.number", "№ не указан", in: app)
        assertLabel("fixture.whitespace.row", "Номер дела не указан. Суд: Учебный суд. Дата следующего заседания в снимке не указана", in: app)
        assertLabel("fixture.whitespace.number", "№ не указан", in: app)
        // A lone designator is missing; meaningful spoken values above stay unchanged.
        assertLabel("fixture.prefixOnly.row", "Номер дела не указан. Суд: Учебный суд. Дата следующего заседания в снимке не указана", in: app)
        assertLabel("fixture.prefixOnly.number", "№ не указан", in: app)
    }
}
