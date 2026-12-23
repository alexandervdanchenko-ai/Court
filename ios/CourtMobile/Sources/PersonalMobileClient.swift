#if COURTMON_PERSONAL_MOBILE
import CourtCore
import Foundation
import Security
import SwiftUI

/// A QR cannot choose a network origin. The commercial signed app must supply
/// its authorized HTTPS base URL in its own Info.plist. It is absent by default.
enum PersonalMobileConfig {
    static var origin: String? {
        guard let value=Bundle.main.object(forInfoDictionaryKey:"CourtPersonalOrigin") as? String,
              value.hasPrefix("https://") else { return nil }
        return value
    }
}

private final class PersonalNoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session:URLSession,task:URLSessionTask,
                    willPerformHTTPRedirection response:HTTPURLResponse,newRequest request:URLRequest,
                    completionHandler:@escaping (URLRequest?)->Void) {
        completionHandler(nil)
    }
}

enum PersonalMobileTransport {
    static func fetch(pair:PersonalReaderPair,previous:PersonalReaderCursor?) async throws -> PersonalReaderResult {
        let config=URLSessionConfiguration.ephemeral
        config.urlCache=nil; config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.httpCookieStorage=nil; config.httpShouldSetCookies=false
        config.urlCredentialStorage=nil
        config.timeoutIntervalForRequest=20; config.timeoutIntervalForResource=30
        let redirect=PersonalNoRedirect()
        let session=URLSession(configuration:config,delegate:redirect,delegateQueue:nil)
        defer { session.finishTasksAndInvalidate() }
        do {
            let request=try PersonalReaderProtocol.request(for:pair)
            let (bytes,response)=try await session.bytes(for:request)
            guard let http=response as? HTTPURLResponse,http.url==request.url else {
                throw PersonalReadError.invalidResponse
            }
            if [401,403].contains(http.statusCode) { throw PersonalReadError.accessDenied }
            guard http.statusCode==200 else { throw PersonalReadError.unavailable }
            guard http.mimeType=="application/json",
                  http.expectedContentLength<=Int64(PersonalReaderProtocol.maxResponseBytes) else {
                throw PersonalReadError.invalidResponse
            }
            var body=Data()
            for try await byte in bytes {
                guard body.count<PersonalReaderProtocol.maxResponseBytes else { throw PersonalReadError.invalidResponse }
                body.append(byte)
            }
            return try PersonalReaderProtocol.decode(body,pair:pair,previous:previous)
        } catch let failure as PersonalReadError { throw failure }
        catch is CancellationError { throw CancellationError() }
        catch { throw PersonalReadError.unavailable }
    }
}

/// Single atomic keychain item contains the paired code and authenticated high
/// water cursor, never a plaintext court snapshot. No legacy service/account.
private struct PersonalSavedPair: Codable, CustomStringConvertible, CustomDebugStringConvertible {
    let code: String
    let cursor: PersonalReaderCursor?
    var description:String { "PersonalSavedPair(redacted)" }
    var debugDescription:String { description }
}

private enum PersonalMobileKeychain {
    static let service="ru.danchenko.courtmonitor.personal-v3"
    static let account="read-only-pair"
    static var query:[String:Any] {
        [kSecClass as String:kSecClassGenericPassword,
         kSecAttrService as String:service,kSecAttrAccount as String:account]
    }
    static func load() throws -> PersonalSavedPair? {
        var q=query
        q[kSecReturnData as String]=true
        q[kSecMatchLimit as String]=kSecMatchLimitOne
        var item:AnyObject?
        let status=SecItemCopyMatching(q as CFDictionary,&item)
        if status==errSecItemNotFound { return nil }
        guard status==errSecSuccess,let data=item as? Data,data.count<=4096 else {
            throw PersonalReadError.invalidPair
        }
        do { return try JSONDecoder().decode(PersonalSavedPair.self,from:data) }
        catch { throw PersonalReadError.invalidPair }
    }
    static func save(_ value:PersonalSavedPair) throws {
        let blob=try JSONEncoder().encode(value)
        guard blob.count<=4096 else { throw PersonalReadError.invalidPair }
        let status=SecItemUpdate(query as CFDictionary,
                                 [kSecValueData as String:blob,kSecAttrAccessible as String:kSecAttrAccessibleWhenUnlockedThisDeviceOnly] as CFDictionary)
        if status==errSecSuccess { return }
        guard status==errSecItemNotFound else { throw PersonalReadError.invalidPair }
        var q=query
        q[kSecValueData as String]=blob
        q[kSecAttrAccessible as String]=kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        guard SecItemAdd(q as CFDictionary,nil)==errSecSuccess else { throw PersonalReadError.invalidPair }
    }
    static func delete() throws {
        let status=SecItemDelete(query as CFDictionary)
        guard status==errSecSuccess || status==errSecItemNotFound else { throw PersonalReadError.invalidPair }
    }
}

/// Commercial view state never initializes legacy Store or PhoneMonitor. The
/// snapshot exists only in memory. Every foreground presentation requires a
/// successful new authorization; on offline/expiry/revoke the UI is hidden.
@MainActor
final class PersonalMobileReader: ObservableObject {
    @Published private(set) var snapshot: PersonalReaderSnapshot?
    @Published private(set) var access: PersonalReaderAccess?
    @Published private(set) var paired=false
    @Published private(set) var loading=false
    @Published private(set) var message:String?
    @Published private(set) var checked=false

    private var generation=UUID()
    private var activeTask:Task<Void,Never>?
    private var expiryTask:Task<Void,Never>?

    var configured:Bool { PersonalMobileConfig.origin != nil }

    func restore() {
        refresh()
    }

    private func conceal() {
        snapshot=nil; access=nil; checked=false
        expiryTask?.cancel(); expiryTask=nil
    }

    func suspend() {
        generation=UUID(); activeTask?.cancel(); activeTask=nil
        loading=false
        conceal()
    }

    func disconnect() {
        suspend()
        do {
            try PersonalMobileKeychain.delete()
            paired=false
            message="Данные телефона скрыты. Для полного отзыва доступа используйте личный кабинет ПК."
        } catch {
            // Do not falsely claim deletion of a credential.
            paired=true
            message="Не удалось стереть локальный ключ. Доступ скрыт; отзовите подключение на ПК."
        }
    }

    func pair(_ text:String) {
        suspend()
        guard let origin=PersonalMobileConfig.origin else {
            message="Сервер личной синхронизации не настроен для этой сборки."
            return
        }
        do {
            _=try PersonalReaderPair(code:text,trustedOrigin:origin)
            // Persist only after the new code has been positively confirmed by
            // the server and authenticated snapshot decoding completed.
            start(candidate:PersonalSavedPair(code:text,cursor:nil),isReplacement:true)
        } catch { message=PersonalReadError.invalidPair.localizedDescription }
    }

    func refresh() {
        suspend()
        guard configured else {
            message="Сервер личной синхронизации не настроен для этой сборки."
            return
        }
        do {
            guard let record=try PersonalMobileKeychain.load() else {
                paired=false; message=nil; return
            }
            paired=true
            start(candidate:record,isReplacement:false)
        } catch {
            paired=true
            message="Не удалось прочитать защищённое подключение. Данные не показаны."
        }
    }

    func refreshAndWait() async {
        refresh()
        let task=activeTask
        await task?.value
    }

    private func start(candidate:PersonalSavedPair,isReplacement:Bool) {
        guard let origin=PersonalMobileConfig.origin else { return }
        let epoch=generation
        loading=true; message=nil
        activeTask=Task { [weak self] in
            guard let self=self else { return }
            defer { if self.generation==epoch { self.loading=false; self.activeTask=nil } }
            do {
                let pair=try PersonalReaderPair(code:candidate.code,trustedOrigin:origin)
                let result=try await PersonalMobileTransport.fetch(pair:pair,previous:candidate.cursor)
                guard !Task.isCancelled,self.generation==epoch else { return }
                // Crash/relaunch cannot reset the high-water mark to zero.
                try PersonalMobileKeychain.save(PersonalSavedPair(code:candidate.code,cursor:result.cursor))
                self.paired=true
                self.checked=true
                self.snapshot=result.snapshot
                self.access=result.access
                self.scheduleExpiry(epoch:epoch,until:result.access.access_until)
            } catch {
                guard !Task.isCancelled,self.generation==epoch else { return }
                self.conceal()
                if (error as? PersonalReadError) == .accessDenied && !isReplacement {
                    do { try PersonalMobileKeychain.delete(); self.paired=false }
                    catch { self.paired=true }
                }
                self.message=(error as? PersonalReadError ?? .unavailable).localizedDescription
            }
        }
    }

    // Revocation cannot be instant while offline; keep no stale view on screen
    // longer than this short live check interval, even before token expiry.
    private func scheduleExpiry(epoch:UUID,until:Int64) {
        let seconds=max(0,min(60,Double(until)-Date().timeIntervalSince1970))
        expiryTask=Task { [weak self] in
            do { try await Task.sleep(nanoseconds:UInt64(seconds*1_000_000_000)) }
            catch { return }
            guard let self=self,self.generation==epoch,!Task.isCancelled else { return }
            self.conceal()
            self.refresh()
        }
    }
}
#endif
