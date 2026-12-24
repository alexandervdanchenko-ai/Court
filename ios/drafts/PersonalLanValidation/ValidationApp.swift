import SwiftUI
import PersonalLanWireDraft

// Offline compile-only harness. It does NOT create a session or exchange data.
@main
struct CourtMobileWireValidationApp: App {
    // Refer to the reviewed public API so the independent target must resolve
    // the real dependency. No invitations, keys or real records are loaded.
    private let reviewedAPI: [Any.Type] = [
        EphemeralLanInvite.self,
        EphemeralLanSession.self,
        EphemeralLanPublicCardPresentation.self
    ]

    var body: some Scene {
        WindowGroup {
            VStack(alignment: .leading, spacing: 8) {
                Text("CourtMonitor").font(.largeTitle.bold())
                Text("Offline validation target").font(.headline)
                Text("Reviewed API types: \(reviewedAPI.count)")
                Text("No connection, account, real case data or payment.")
                    .foregroundStyle(.secondary)
                SyntheticPublicCardPreview()
            }
            .padding(.horizontal,16)
            .preferredColorScheme(.light)
        }
    }
}
