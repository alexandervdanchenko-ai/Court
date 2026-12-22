import CourtCore
import CryptoKit
import Foundation
import SwiftUI

/// Проверенная подписью часть лицензии из снимка компьютера.
struct LicenseInfo {
    var firm: String
    var paidUntil: Date?       // UTC; nil означает повреждённое или отсутствующее поле
    var status: String
    var lockMode: String       // «soft» для старых лицензий без lock_mode
    var installID: String?     // подписанный install_id; обязателен для activation/license ответа relay
    var signedBlob: String?    // исходный envelope для повторной проверки после перезапуска
    var firmID: Int? = nil
    var role: RoleInfo? = nil

    var paidUntilText: String {
        guard let paidUntil = paidUntil else { return "не указана" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "ru_RU")
        f.timeZone = TimeZone(secondsFromGMT: 0)
        f.dateFormat = "dd.MM.yyyy"
        return f.string(from: paidUntil)
    }
}

/// Подписанная роль из /api/license. Отсутствие worker не меняет формат courtmon-role/1.
struct RoleInfo {
    var nonce: String
    var primary: String
    var backup: [String]
    var worker: String?
    var signedBlob: String

    static func verify(blob: String, firmID: Int?, now: Date = Date()) -> RoleInfo? {
        guard let payload = License.verifiedPayload(blob: blob),
              payload["format"] as? String == "courtmon-role/1",
              let roleFirm = (payload["firm_id"] as? NSNumber)?.intValue,
              let expectedFirm = firmID, roleFirm == expectedFirm,
              let primary = payload["primary"] as? String, !primary.isEmpty,
              let backup = payload["backup"] as? [String],
              backup.allSatisfy({ !$0.isEmpty }), !backup.contains(primary),
              Set(backup).count == backup.count,
              let nonce = payload["nonce"] as? String, !nonce.isEmpty,
              let issued = License.parseTimestamp(payload["issued_at"] as? String) else { return nil }
        let expires = (payload["expires"] as? String).flatMap { License.parseTimestamp($0) }
            ?? issued.addingTimeInterval(7 * 86_400)
        guard expires > issued, issued <= now.addingTimeInterval(300), now < expires else { return nil }
        var worker: String? = nil
        if let rawWorker = payload["worker"] {
            guard let value = rawWorker as? String, !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  value != primary, !backup.contains(value) else { return nil }
            worker = value
        }
        return RoleInfo(nonce: nonce, primary: primary, backup: backup, worker: worker, signedBlob: blob)
    }

    func heartbeat(installID: String) -> RelayHeartbeatRole {
        RelayHeartbeatRole(nonce: nonce, primary: primary, backup: backup,
                           host: primary == installID ? primary : nil)
    }
}

enum License {
    static let graceDays = 5

    /// Тот же открытый ключ разработки, что SERVER_PUBLIC_KEY_PEM в courtmon/license.py.
    private static let serverPublicKeyPEM = """
    -----BEGIN PUBLIC KEY-----
    MCowBQYDK2VwAyEAuwKJ5BU1a9hnita4P+IgOKi4bltdK/MSVPZ9c+m53/0=
    -----END PUBLIC KEY-----
    """

    /// Проверить blob и вернуть сведения только при верной подписи Ed25519.
    /// JSONSerialization пишет не-ASCII символы непосредственно в UTF-8 (как ensure_ascii=False),
    /// sortedKeys и withoutEscapingSlashes воспроизводят канонический вид Python.
    /// Ошибка разбора или подписи не блокирует приложение: вызывающий код получает nil.
    static func verify(blob: String) -> LicenseInfo? {
        guard let payload = verifiedPayload(blob: blob) else { return nil }
        let mode = payload["lock_mode"] as? String
        return LicenseInfo(
            firm: payload["firm"] as? String ?? "",
            paidUntil: parsePaidUntil(payload["paid_until"] as? String),
            status: payload["status"] as? String ?? "",
            lockMode: mode == "hard" || mode == "soft" ? mode! : "soft",
            installID: payload["install_id"] as? String,
            signedBlob: blob,
            firmID: (payload["firm_id"] as? NSNumber)?.intValue)
    }

    static func verifiedPayload(blob: String) -> [String: Any]? {
        guard let data = blob.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data),
              let envelope = obj as? [String: Any],
              let payload = envelope["payload"] as? [String: Any],
              let signatureText = envelope["sig"] as? String,
              let signature = Data(base64Encoded: signatureText),
              JSONSerialization.isValidJSONObject(payload),
              let canonical = try? JSONSerialization.data(
                  withJSONObject: payload,
                  options: [.sortedKeys, .withoutEscapingSlashes]),
              let publicKey = serverPublicKey(),
              publicKey.isValidSignature(signature, for: canonical) else { return nil }
        return payload
    }

    /// Блокировка наступает от сервера сразу, а после оплаченного периода — по истечении пяти суток.
    static func isLocked(info: LicenseInfo, now: Date) -> Bool {
        if info.status == "blocked" { return true }
        guard let paidUntil = info.paidUntil else { return true }
        return now > paidUntil.addingTimeInterval(TimeInterval(graceDays * 86_400))
    }

    private static func parsePaidUntil(_ text: String?) -> Date? {
        parseTimestamp(text)
    }

    static func parseTimestamp(_ text: String?) -> Date? {
        guard let text = text else { return nil }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.calendar = Calendar(identifier: .gregorian)
        f.timeZone = TimeZone(secondsFromGMT: 0)
        f.isLenient = false
        for format in ["yyyy-MM-dd HH:mm:ss", "yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd"] {
            f.dateFormat = format
            if let date = f.date(from: text) { return date }
        }
        return nil
    }

    /// PEM содержит DER SPKI: 12-байтовый префикс алгоритма и 32 байта открытого ключа Ed25519.
    private static func serverPublicKey() -> Curve25519.Signing.PublicKey? {
        let base64 = serverPublicKeyPEM.components(separatedBy: .newlines)
            .filter { !$0.hasPrefix("-----") && !$0.isEmpty }
            .joined()
        let prefix = Data([0x30, 0x2a, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70, 0x03, 0x21, 0x00])
        guard let der = Data(base64Encoded: base64), der.count == prefix.count + 32,
              der.starts(with: prefix) else { return nil }
        return try? Curve25519.Signing.PublicKey(rawRepresentation: Data(der.suffix(32)))
    }
}

/// Снимок вместе с лицензией; общий CourtCore остаётся совместимым со старым форматом.
enum MobileSnapshotChannel {
    case legacy
    case relay
    case wifi
    case telegram
}

struct MobileSnapshot {
    var snapshot: Snapshot
    var license: LicenseInfo?
    var relayStamp: RelaySnapshotStamp? = nil
    var channel: MobileSnapshotChannel = .legacy
}

private struct SnapshotLicenseEnvelope: Decodable {
    var license: String?
}

/// Расшифровать снимок и отдельно извлечь необязательную лицензию.
/// Отсутствие поля, неверный тип поля или неверная подпись означают отсутствие блокировки.
func decodeMobileSnapshot(_ blob: Data, key: SyncKey, maxPlaintextBytes: Int = 64 * 1024 * 1024) throws -> MobileSnapshot {
    let json = try inflateRaw(try key.open(blob))
    guard json.count <= maxPlaintextBytes else { throw CoreError.badData("превышен размер снимка") }
    do {
        let snapshot = try JSONDecoder().decode(Snapshot.self, from: json)
        var info: LicenseInfo?
        if let licenseBlob = (try? JSONDecoder().decode(SnapshotLicenseEnvelope.self, from: json))?.license {
            info = License.verify(blob: licenseBlob)
        }
        return MobileSnapshot(snapshot: snapshot, license: info)
    } catch {
        throw CoreError.badData("формат снимка: \(error)")
    }
}

/// Полноэкранная жёсткая блокировка: данные остаются в Store и на диске, реестр не создаётся.
struct LockView: View {
    @EnvironmentObject var store: Store
    let info: LicenseInfo

    var body: some View {
        VStack(spacing: 20) {
            Spacer()
            Image(systemName: "lock.fill")
                .font(.system(size: 48))
                .foregroundStyle(.orange)
            Text("Доступ приостановлен")
                .font(.largeTitle.bold())
                .multilineTextAlignment(.center)
            if !info.firm.isEmpty {
                Text(info.firm).font(.title3).multilineTextAlignment(.center)
            }
            Text("Оплачено до: \(info.paidUntilText)")
                .foregroundStyle(.secondary)
            Text(info.status == "blocked"
                 ? "Подписка фирмы заблокирована. Оплатите подписку или обратитесь к разработчику."
                 : "Оплаченный период и льготные 5 дней истекли. Оплатите подписку или обратитесь к разработчику.")
                .multilineTextAlignment(.center)
            Text("Данные и журнал правок сохранены и не будут удалены. После оплаты дождитесь нового снимка на компьютере и обновите приложение.")
                .font(.callout)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
            Button {
                Task { await store.reload() }
            } label: {
                if store.loading {
                    ProgressView()
                } else {
                    Label("Проверить обновление", systemImage: "arrow.clockwise")
                }
            }
            .disabled(store.loading)
            Spacer()
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// Мягкая блокировка: предупреждение видно, но все снимки и просмотр дел остаются доступны.
struct LicenseBanner: View {
    let info: LicenseInfo

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: "exclamationmark.triangle.fill")
            Text(info.status == "blocked"
                 ? "Подписка заблокирована. Просмотр сохранён; оплатите подписку или обратитесь к разработчику."
                 : "Подписка и льготные 5 дней истекли. Просмотр сохранён; оплатите подписку или обратитесь к разработчику.")
        }
        .font(.footnote)
        .foregroundStyle(.orange)
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.thinMaterial)
    }
}
