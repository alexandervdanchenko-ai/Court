import XCTest

// Native synthetic UI automation only. These tests are geometry and accessibility
// tree proxies, NOT evidence of audible VoiceOver or visual no-clipping acceptance.
final class SyntheticAccessibilityFixtureUITests: XCTestCase {
    private let known = "Номер дела: SYNTH-01-LONG-REFERENCE-1234567890. Суд: Учебный суд с намеренно длинным тестовым наименованием для проверки переноса строки. Инстанция: Первая инстанция, синтетический пример. Дата заседания в снимке: 01.01.2027. Время: 00:01, местное время суда, часовой пояс не указан"
    private let dateOnly = "Номер дела: SYNTH-02. Суд: Учебный суд. Дата заседания в снимке: 01.01.2027. Время не указано"

    private func launch(ax5:Bool) -> XCUIApplication {
        continueAfterFailure=false
        let app=XCUIApplication()
        app.launchArguments=ax5 ? ["--fixture-ax5"] : []
        app.launch()
        return app
    }

    private func row(_ label:String,in app:XCUIApplication) -> XCUIElement {
        let q=app.descendants(matching:.any).matching(NSPredicate(format:"label == %@",label))
        let element=q.firstMatch
        for _ in 0..<12 {
            if element.exists && element.isHittable { break }
            app.swipeUp()
        }
        XCTAssertTrue(element.waitForExistence(timeout:5),"Exact synthetic row label missing")
        XCTAssertTrue(element.isHittable,"Expected row not visible to accessibility automation")
        return element
    }

    private func countHeading(_ n:Int,in app:XCUIApplication) {
        let predicate=NSPredicate(format:"label BEGINSWITH %@ AND label MATCHES %@",
                                  "Назначения в снимке",".*\\b\(n)\\b.*")
        let element=app.descendants(matching:.any).matching(predicate).firstMatch
        XCTAssertTrue(element.waitForExistence(timeout:5),"Expected synthetic calendar count \(n)")
    }

    private func choose(_ title:String,in app:XCUIApplication) {
        let picker=app.descendants(matching:.any)
            .matching(NSPredicate(format:"identifier == %@","synthetic-calendar-period-picker")).firstMatch
        XCTAssertTrue(picker.waitForExistence(timeout:5))
        XCTAssertTrue(picker.isHittable)
        picker.tap()
        let option=app.descendants(matching:.any).matching(NSPredicate(format:"label == %@",title)).firstMatch
        XCTAssertTrue(option.waitForExistence(timeout:5),"Synthetic period option missing")
        XCTAssertTrue(option.isHittable)
        option.tap()
    }

    func testCalendarPeriodCounts() {
        let app=launch(ax5:false)
        countHeading(4,in:app)
        choose("Сегодня (МСК)",in:app)
        countHeading(2,in:app)
        choose("7 календарных дней (МСК)",in:app)
        countHeading(3,in:app)
        choose("Сегодня и далее (МСК)",in:app)
        countHeading(4,in:app)
    }

    func testLongRowWidthAndDynamicTypeHeight() {
        let normal=launch(ax5:false)
        let normalFrame=row(known,in:normal).frame
        XCTAssertGreaterThan(normalFrame.height,0)
        XCTAssertLessThanOrEqual(normalFrame.width,321,"Expected bounded 320pt fixture row")
        normal.terminate()

        let large=launch(ax5:true)
        let largeFrame=row(known,in:large).frame
        XCTAssertGreaterThan(largeFrame.height,normalFrame.height,"AX5 should expand long row")
        XCTAssertGreaterThan(largeFrame.width,0)
        XCTAssertLessThanOrEqual(largeFrame.width,321,"Large text row must remain horizontally bounded")
        XCTAssertGreaterThanOrEqual(largeFrame.minX,large.frame.minX-1)
        XCTAssertLessThanOrEqual(largeFrame.maxX,large.frame.maxX+1)
    }

    func testReadOnlyExactRowSemantics() {
        let app=launch(ax5:false)
        XCTAssertEqual(row(known,in:app).label,known)
        XCTAssertEqual(app.buttons.matching(NSPredicate(format:"label == %@",known)).count,0,
                       "Read-only synthetic row must not appear as a button")
        XCTAssertEqual(row(dateOnly,in:app).label,dateOnly)
        XCTAssertEqual(app.buttons.matching(NSPredicate(format:"label == %@",dateOnly)).count,0)
    }
}
