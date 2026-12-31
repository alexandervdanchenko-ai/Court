import XCTest

/// Native synthetic row fixture only. Never launches CourtMobileCommercial.
final class SyntheticRowFixtureUITests: XCTestCase {
    private func assertLabel(_ identifier:String,_ expected:String,in app:XCUIApplication) {
        let item=app.descendants(matching:.any).matching(identifier:identifier).firstMatch
        for _ in 0..<4 {
            if item.exists && item.isHittable { break }
            let scroll=app.scrollViews.firstMatch
            guard scroll.exists && scroll.isHittable else { break }
            scroll.swipeUp()
        }
        XCTAssertTrue(item.waitForExistence(timeout:10) && item.isHittable,"SYNTHETIC_ROW_ELEMENT_UNAVAILABLE")
        let normalized: (String) -> String = { $0.split(whereSeparator: { $0.isWhitespace }).joined(separator:" ") }
        XCTAssertTrue(normalized(item.label)==normalized(expected),"SYNTHETIC_ROW_TEXT_MISMATCH")
    }

    func testSyntheticCaseAndHearingRows() {
        continueAfterFailure=false
        let app=XCUIApplication(bundleIdentifier:"org.synthetic.courtmonitor.row.fixture")
        app.launch()
        XCTAssertTrue(app.wait(for:.runningForeground,timeout:15),"SYNTHETIC_ROW_FIXTURE_LAUNCH_FAILED")
        assertLabel("fixture.display.contract","SYNTHETIC_DISPLAY_VALUES_PASS",in:app)
        assertLabel("fixture.blank.row","Номер дела не указан. Суд не указан. Дата следующего заседания в снимке не указана",in:app)
        assertLabel("fixture.blank.number","№ не указан",in:app)
        assertLabel("fixture.blank.court","Суд не указан",in:app)
        assertLabel("fixture.blank.instance","SYNTHETIC_INSTANCE_OMITTED",in:app)
        assertLabel("fixture.known.row","Номер дела: Учебное  дело. Суд: Учебный  суд. Инстанция: Учебная  инстанция. Дата заседания в снимке: 02.01.2030. Время: 00:00, время из снимка, часовой пояс не указан",in:app)
        assertLabel("fixture.known.number","№ Учебное  дело",in:app)
        assertLabel("fixture.known.court","Учебный  суд",in:app)
        assertLabel("fixture.known.instance","Учебная  инстанция",in:app)
        assertLabel("fixture.dateonly.row","Номер дела: Учебная запись. Суд: Учебный суд. Дата заседания в снимке: 03.01.2030. Время не указано",in:app)
        assertLabel("fixture.dateonly.number","№ Учебная запись",in:app)
        assertLabel("fixture.dateonly.court","Учебный суд",in:app)
        assertLabel("fixture.dateonly.instance","SYNTHETIC_INSTANCE_OMITTED",in:app)
        assertLabel("fixture.invalid.row","Номер дела: Учебная проверка. Суд: Учебный суд. Дата заседания в снимке не распознана",in:app)
    }
}
