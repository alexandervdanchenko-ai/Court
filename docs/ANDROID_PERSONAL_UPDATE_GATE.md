# Personal Android update admission

This gate is for the private personal Android build, not a Play Store or commercial signing policy. It never signs, installs or delivers an APK.

- Package id remains `ru.danchenko.courtmonitor.personal`.
- The latest delivered reference APK is pinned by SHA-256 and its public signing certificate in `android/personal/update-contract.properties`. The record does not assert which APK is currently installed on a physical phone.
- Candidate versionCode must increase over the delivered baseline; the next candidate is 2 (`0.1.1-personal`). Update the public metadata only after a compatible candidate has actually been delivered, and advance the next versionCode.
- Disposable development signing keys stay separate. Do not copy, export, regenerate or commit an existing signing key. Build a future deliverable only with the previously authorized existing signer after its public certificate is checked using Gradle signingReport.
- Before delivery, independently verify both the previously delivered reference APK and the candidate using the read-only SDK tools. A mismatched signer, package id, version or baseline hash rejects the candidate. A matching report does not prove a real phone installation.

Example (replace all paths with explicitly selected local files):

```powershell
python android/tools/verify_personal_update.py --prior OLD.apk --candidate NEW.apk --java PATH_TO_JAVA --build-tools PATH_TO_ANDROID_BUILD_TOOLS
```

Do not deliver the current disposable APK just because compilation succeeded. The gate is an additional admission requirement, alongside the native functional tests. Real phone acceptance, if authorized later, must be an in-place update preserving data; never uninstall to work around incompatible signing.
