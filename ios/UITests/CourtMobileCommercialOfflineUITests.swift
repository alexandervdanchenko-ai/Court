import XCTest

/// A UI smoke test of the actual commercial application, not a replaced root view.
/// No argument, environment, keychain, fixture or endpoint injects access.
final class CourtMobileCommercialOfflineUITests: XCTestCase {
    private let unconfigured = "Адрес сервера не настроен в этой версии"
    private let concealed = "Сведения не показаны"
    private let accountUnconfigured = "В этой версии приложения не настроен адрес сервера. Подключение пока недоступно."

    private func exact(_ label: String, in app: XCUIApplication) -> XCUIElement {
        app.descendants(matching: .any)
            .matching(NSPredicate(format: "label == %@", label)).firstMatch
    }

    private func containsPrefix(_ prefix: String, in app: XCUIApplication) -> Bool {
        app.descendants(matching: .any)
            .matching(NSPredicate(format: "label BEGINSWITH %@", prefix)).firstMatch.exists
    }

    private func choose(_ label: String, in app: XCUIApplication) {
        let button = app.tabBars.buttons.matching(NSPredicate(format: "label == %@", label)).firstMatch
        guard button.waitForExistence(timeout: 10), button.isHittable else {
            XCTFail("OFFLINE_TAB_UNAVAILABLE")
            return
        }
        button.tap()
    }

    private func assertNoPresentedCourtData(_ app: XCUIApplication) {
        for title in ["Дела в снимке", "Дела в выборке", "Назначения в снимке",
                      "Назначения в выборке", "Снимка пока нет", "Доступ подтверждён сервером"] {
            XCTAssertFalse(exact(title, in: app).exists, "OFFLINE_POSITIVE_STATE_VISIBLE")
        }
        for prefix in ["Номер дела: ", "№ ", "Снимок на ", "Доступ подтверждён: ",
                       "Подписка до ", "Разрешение телефона до "] {
            XCTAssertFalse(containsPrefix(prefix, in: app), "OFFLINE_CONFIRMED_DATA_VISIBLE")
        }
    }

    private func assertConcealedList(tab: String, header: String, in app: XCUIApplication) {
        choose(tab, in: app)
        XCTAssertTrue(exact(header, in: app).waitForExistence(timeout: 10),
                      "OFFLINE_LIST_HEADER_MISSING")
        XCTAssertTrue(exact(unconfigured, in: app).waitForExistence(timeout: 10),
                      "OFFLINE_UNCONFIGURED_STATUS_MISSING")
        XCTAssertTrue(exact(concealed, in: app).waitForExistence(timeout: 10),
                      "OFFLINE_CONCEALED_STATE_MISSING")
        let warning = exact(accountUnconfigured, in: app)
        let impossible = exact("Подключите телефон в разделе «Аккаунт».", in: app)
        XCTAssertFalse(impossible.exists, "OFFLINE_UNAVAILABLE_PAIRING_INSTRUCTION_VISIBLE")
        for _ in 0..<2 {
            if warning.exists && warning.isHittable { break }
            let scroll = app.scrollViews.firstMatch
            guard scroll.exists && scroll.isHittable else { break }
            scroll.swipeUp()
        }
        XCTAssertTrue(warning.waitForExistence(timeout: 10) && warning.isHittable,
                      "OFFLINE_LIST_CONNECTION_WARNING_MISSING")
        XCTAssertFalse(impossible.exists, "OFFLINE_UNAVAILABLE_PAIRING_INSTRUCTION_VISIBLE")
        assertNoPresentedCourtData(app)
        XCTAssertFalse(exact("Период заседаний", in: app).exists, "OFFLINE_AGENDA_CONTROLS_VISIBLE")
    }

    private func assertAccount(_ app: XCUIApplication) {
        choose("Аккаунт", in: app)
        XCTAssertTrue(exact("Личный аккаунт", in: app).waitForExistence(timeout: 10),
                      "OFFLINE_ACCOUNT_HEADER_MISSING")
        XCTAssertTrue(exact("Статус подписки не подтверждён", in: app)
                        .waitForExistence(timeout: 10), "OFFLINE_ACCOUNT_NOT_UNCONFIRMED")
        XCTAssertTrue(exact(unconfigured, in: app).waitForExistence(timeout: 10),
                      "OFFLINE_ACCOUNT_STATUS_MISSING")
        assertNoPresentedCourtData(app)
        let message = exact(accountUnconfigured, in: app)
        // The entire account screen is a real ScrollView. Inspect the bottom too.
        for _ in 0..<2 {
            if message.exists && message.isHittable { break }
            let scroll = app.scrollViews.firstMatch
            guard scroll.exists && scroll.isHittable else { break }
            scroll.swipeUp()
        }
        XCTAssertTrue(message.waitForExistence(timeout: 10) && message.isHittable,
                      "OFFLINE_ACCOUNT_CONNECTION_WARNING_MISSING")
        XCTAssertEqual(app.secureTextFields.count, 0, "OFFLINE_PAIR_ENTRY_ENABLED")
        for control in ["Код подключения", "Применить код", "Сканировать QR подключения",
                        "Отключить на этом телефоне", "Обновить статус"] {
            XCTAssertFalse(exact(control, in: app).exists, "OFFLINE_CONNECTION_CONTROL_VISIBLE")
        }
        assertNoPresentedCourtData(app)
    }

    func testCommercialUnconfiguredRelaunch() {
        continueAfterFailure = false
        let app = XCUIApplication(bundleIdentifier: "ru.danchenko.courtmonitor.commercial")
        app.launch()
        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 15), "OFFLINE_INITIAL_LAUNCH_FAILED")
        assertConcealedList(tab: "Дела", header: "Реестр дел", in: app)
        assertConcealedList(tab: "Заседания", header: "Заседания", in: app)
        assertAccount(app)
        app.terminate()
        app.launch()
        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 15), "OFFLINE_RELAUNCH_FAILED")
        assertAccount(app)
        assertConcealedList(tab: "Дела", header: "Реестр дел", in: app)
    }
}
