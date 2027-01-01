import Foundation
import XCTest

// Native synthetic view test; never launches the product or its real reader.
final class SyntheticMissingHearingFixtureUITests: XCTestCase {
    private func assertLabel(_ identifier: String, _ expected: String, in app: XCUIApplication) {
        let item = app.descendants(matching: .any).matching(identifier: identifier).firstMatch
        for _ in 0..<4 {
            if item.exists && item.isHittable { break }
            let scroll = app.scrollViews.firstMatch
            guard scroll.exists && scroll.isHittable else { break }
            scroll.swipeUp()
        }
        XCTAssertTrue(item.waitForExistence(timeout: 10) && item.isHittable, "SYNTHETIC_HEARING_ELEMENT_UNAVAILABLE")
        let normalized: (String) -> String = { $0.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ") }
        XCTAssertTrue(normalized(item.label) == normalized(expected), "SYNTHETIC_HEARING_TEXT_MISMATCH")
    }

    private func assertVisualContract(in app: XCUIApplication) {
        let item = app.descendants(matching: .any).matching(identifier: "fixture.hearing.visual").firstMatch
        XCTAssertTrue(item.waitForExistence(timeout: 10), "SYNTHETIC_HEARING_VISUAL_MARKER_UNAVAILABLE")
        let predicate = NSPredicate(format: "label == %@", "SYNTHETIC_HEARING_VISUAL_PASS")
        let expectation = XCTNSPredicateExpectation(predicate: predicate, object: item)
        XCTAssertEqual(XCTWaiter.wait(for: [expectation], timeout: 20), .completed, "SYNTHETIC_HEARING_VISUAL_MISMATCH")
        XCTAssertTrue(item.isHittable && item.label == "SYNTHETIC_HEARING_VISUAL_PASS",
                      "SYNTHETIC_HEARING_VISUAL_MARKER_MISMATCH")
    }

    func testMissingHearingWhitespaceInActualRow() {
        continueAfterFailure = false
        let app = XCUIApplication(bundleIdentifier: "org.synthetic.courtmonitor.hearing.fixture")
        app.launch()
        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 15), "SYNTHETIC_HEARING_FIXTURE_LAUNCH_FAILED")
        assertLabel("fixture.hearing.contract", "SYNTHETIC_HEARING_CONTRACT_PASS", in: app)
        assertVisualContract(in: app)
        assertLabel("fixture.empty.row", "Номер дела не указан. Суд не указан. Дата следующего заседания в снимке не указана", in: app)
        assertLabel("fixture.empty.missing", "SYNTHETIC_HEARING_MISSING", in: app)
        assertLabel("fixture.empty.instance", "SYNTHETIC_INSTANCE_OMITTED", in: app)
        assertLabel("fixture.whitespace.row", "Номер дела: Учебная запись. Суд: Учебный суд. Дата следующего заседания в снимке не указана", in: app)
        assertLabel("fixture.whitespace.missing", "SYNTHETIC_HEARING_MISSING", in: app)
        assertLabel("fixture.whitespace.instance", "SYNTHETIC_INSTANCE_OMITTED", in: app)
        assertLabel("fixture.invalid.row", "Номер дела: Учебная проверка. Суд: Учебный суд. Инстанция: Учебная инстанция. Дата заседания в снимке не распознана", in: app)
        assertLabel("fixture.invalid.missing", "SYNTHETIC_HEARING_NOT_MISSING", in: app)
        assertLabel("fixture.invalid.instance", "Учебная инстанция", in: app)
        assertLabel("fixture.whitespaceAgenda.row", "Номер дела: Учебная запись. Суд: Учебный суд. Дата следующего заседания в снимке не указана", in: app)
        assertLabel("fixture.whitespaceAgenda.missing", "SYNTHETIC_HEARING_MISSING", in: app)
        assertLabel("fixture.whitespaceAgenda.instance", "SYNTHETIC_INSTANCE_OMITTED", in: app)
    }
}
