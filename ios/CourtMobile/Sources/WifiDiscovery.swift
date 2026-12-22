import CourtCore
import Foundation

enum WifiDiscoveryError: Error, LocalizedError {
    case notFound
    case failed

    var errorDescription: String? {
        switch self {
        case .notFound: return "Компьютер с нужным узлом не найден по Bonjour. Адрес из QR продолжает работать без discovery."
        case .failed: return "Bonjour discovery завершился ошибкой. Используйте адрес из QR."
        }
    }
}

/// mDNS даёт только неподтверждённый адрес. Доверие по-прежнему возникает из QR SPKI pin при TLS handshake.
/// Состояние и все delegate-вызовы закреплены за main run loop. Это позволяет безопасно захватить объект
/// в @Sendable timeout closure, не изолируя требования NetServiceBrowserDelegate к главному актору.
final class WifiDiscovery: NSObject, NetServiceBrowserDelegate, NetServiceDelegate, @unchecked Sendable {
    private var browser: NetServiceBrowser?
    private var services: [NetService] = []
    private var expectedNode = ""
    private var continuation: CheckedContinuation<URL, Error>?

    func discover(expectedNode: String, timeout: TimeInterval = 4) async throws -> URL {
        dispatchPrecondition(condition: .onQueue(.main))
        guard PairInfo.validNode(expectedNode), continuation == nil else { throw WifiDiscoveryError.failed }
        self.expectedNode = expectedNode
        return try await withCheckedThrowingContinuation { continuation in
            self.continuation = continuation
            let browser = NetServiceBrowser()
            self.browser = browser
            browser.delegate = self
            browser.schedule(in: .main, forMode: .common)
            browser.searchForServices(ofType: "_courtmon._tcp", inDomain: "local.")
            DispatchQueue.main.asyncAfter(deadline: .now() + max(0.1, timeout)) { [weak self] in
                self?.finish(.failure(WifiDiscoveryError.notFound))
            }
        }
    }

    func netServiceBrowser(_ browser: NetServiceBrowser, didFind service: NetService, moreComing: Bool) {
        dispatchPrecondition(condition: .onQueue(.main))
        guard !services.contains(where: { $0 === service }) else { return }
        services.append(service)
        service.delegate = self
        service.schedule(in: .main, forMode: .common)
        service.resolve(withTimeout: 3)
    }

    func netServiceBrowser(_ browser: NetServiceBrowser, didRemove service: NetService, moreComing: Bool) {
        dispatchPrecondition(condition: .onQueue(.main))
        services.removeAll { $0 === service }
    }

    func netServiceBrowser(_ browser: NetServiceBrowser, didNotSearch errorDict: [String: NSNumber]) {
        dispatchPrecondition(condition: .onQueue(.main))
        finish(.failure(WifiDiscoveryError.failed))
    }

    func netServiceDidResolveAddress(_ sender: NetService) {
        dispatchPrecondition(condition: .onQueue(.main))
        if let url = Self.validEndpoint(sender, expectedNode: expectedNode) {
            finish(.success(url))
        }
    }

    func netService(_ sender: NetService, didNotResolve errorDict: [String: NSNumber]) {
        dispatchPrecondition(condition: .onQueue(.main))
        services.removeAll { $0 === sender }
    }

    private func finish(_ result: Result<URL, Error>) {
        dispatchPrecondition(condition: .onQueue(.main))
        guard let continuation = continuation else { return }
        self.continuation = nil
        browser?.stop()
        browser?.remove(from: .main, forMode: .common)
        browser = nil
        for service in services {
            service.delegate = nil
            service.stop()
            service.remove(from: .main, forMode: .common)
        }
        services.removeAll()
        continuation.resume(with: result)
    }

    private static func validEndpoint(_ service: NetService, expectedNode: String) -> URL? {
        guard let txtData = service.txtRecordData(),
              let host = service.hostName?.trimmingCharacters(in: CharacterSet(charactersIn: ".")),
              !host.isEmpty, service.port > 0 else { return nil }
        let txt = NetService.dictionary(fromTXTRecord: txtData)
        func string(_ key: String) -> String? {
            txt[key].flatMap { String(data: $0, encoding: .utf8) }
        }
        // service.name намеренно не читается: это не доверенный node и не название фирмы.
        guard string("v") == "2", string("node") == expectedNode,
              PairInfo.validNode(expectedNode), string("path") == "/" else { return nil }
        var components = URLComponents()
        components.scheme = "https"
        components.host = host
        components.port = service.port
        components.path = "/"
        guard let url = components.url, PairInfo.validWifiURL(url) != nil else { return nil }
        return url
    }
}
