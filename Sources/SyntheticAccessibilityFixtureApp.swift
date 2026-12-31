import SwiftUI

// Synthetic fixture host ONLY. Never add to the production app target.
@main
struct SyntheticAccessibilityFixtureApp: App {
    private var large:Bool {
        ProcessInfo.processInfo.arguments.contains("--fixture-ax5")
    }

    var body: some Scene {
        WindowGroup {
            PersonalAccessibilityPreviewFixture()
                .environment(\.locale,Locale(identifier:"ru_RU"))
                .dynamicTypeSize(large ? .accessibility5 : .large)
                .preferredColorScheme(.light)
                .frame(width:320)
                .frame(maxWidth:.infinity,maxHeight:.infinity)
        }
    }
}
