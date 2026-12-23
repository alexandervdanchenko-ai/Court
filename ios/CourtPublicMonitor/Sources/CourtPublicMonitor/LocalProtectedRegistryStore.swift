#if os(iOS)
import CryptoKit
import Foundation
import Security

/// Private application-support location. No iCloud, shared app group,
/// Documents picker or caller-supplied path. All operations serial on actor.
public actor LocalProtectedRegistryStore {
    private static let keyService="ru.danchenko.courtmonitor.local-public-registry.v1"
    private static let keyAccount="device-aes256"
    public static let shared=LocalProtectedRegistryStore()
    private let directory:URL?

    private init() {
        directory=FileManager.default.urls(for:.applicationSupportDirectory,in:.userDomainMask).first?
            .appendingPathComponent("CourtPublicMonitorLocal",isDirectory:true)
    }

    private func resolve(create:Bool) throws -> (directory:URL,file:URL)? {
        guard var directory=directory else { throw LocalRegistryError.protectedDataUnavailable }
        let fm=FileManager.default
        if (try? fm.destinationOfSymbolicLink(atPath:directory.path)) != nil {
            throw LocalRegistryError.invalid
        }
        if !fm.fileExists(atPath:directory.path) {
            guard create else { return nil }
            try fm.createDirectory(at:directory,withIntermediateDirectories:true,
                                   attributes:[.protectionKey:FileProtectionType.complete])
        }
        let dirValues=try directory.resourceValues(forKeys:[.isDirectoryKey,.isSymbolicLinkKey])
        guard dirValues.isDirectory==true,dirValues.isSymbolicLink != true else {
            throw LocalRegistryError.invalid
        }
        let file=directory.appendingPathComponent("registry.aesgcm",isDirectory:false)
        if (try? fm.destinationOfSymbolicLink(atPath:file.path)) != nil {
            throw LocalRegistryError.invalid
        }
        if !create,!fm.fileExists(atPath:file.path) { return nil }
        if create {
            var values=URLResourceValues()
            values.isExcludedFromBackup=true
            try directory.setResourceValues(values)
        }
        guard try directory.resourceValues(forKeys:[.isExcludedFromBackupKey]).isExcludedFromBackup==true else {
            // No unexpected iCloud/device backup of user case metadata.
            throw LocalRegistryError.protectedDataUnavailable
        }
        return (directory,file)
    }

    private static var keyQuery:[String:Any] {
        [kSecClass as String:kSecClassGenericPassword,
         kSecAttrService as String:keyService,
         kSecAttrAccount as String:keyAccount,
         kSecAttrSynchronizable as String:false]
    }

    private func key(create:Bool) throws -> SymmetricKey {
        var lookup=Self.keyQuery
        lookup[kSecReturnData as String]=true
        lookup[kSecMatchLimit as String]=kSecMatchLimitOne
        var item:CFTypeRef?
        let status=SecItemCopyMatching(lookup as CFDictionary,&item)
        if status==errSecSuccess,let data=item as? Data,data.count==32 {
            return SymmetricKey(data:data)
        }
        // An existing ciphertext without its original key cannot be silently
        // reset or overwritten. Protected/locked Keychain errors fail closed.
        guard status==errSecItemNotFound,create else {
            throw LocalRegistryError.protectedDataUnavailable
        }
        let generated=SymmetricKey(size:.bits256)
        var query=Self.keyQuery
        query[kSecValueData as String]=generated.withUnsafeBytes { Data($0) }
        query[kSecAttrAccessible as String]=kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        guard SecItemAdd(query as CFDictionary,nil)==errSecSuccess else {
            throw LocalRegistryError.protectedDataUnavailable
        }
        return generated
    }

    private func validateExistingFile(_ file:URL) throws {
        let values=try file.resourceValues(forKeys:[.isRegularFileKey,.isSymbolicLinkKey,.fileSizeKey])
        guard values.isRegularFile==true,values.isSymbolicLink != true,
              let size=values.fileSize,(28...LocalRegistryCodec.maxCiphertext).contains(size) else {
            throw LocalRegistryError.invalid
        }
        let attributes=try FileManager.default.attributesOfItem(atPath:file.path)
        let protection=attributes[.protectionKey]
        guard (protection as? FileProtectionType) == .complete ||
              (protection as? String) == FileProtectionType.complete.rawValue else {
            throw LocalRegistryError.protectedDataUnavailable
        }
    }

    public func load() throws -> LocalRegistryState {
        guard let (_,file)=try resolve(create:false),
              FileManager.default.fileExists(atPath:file.path) else {
            // Nothing created on startup.
            return LocalRegistryState()
        }
        try validateExistingFile(file)
        let ciphertext=try Data(contentsOf:file)
        return try LocalRegistryCodec.open(ciphertext,key:key(create:false))
    }

    public func save(_ state:LocalRegistryState,replacing expected:LocalRegistryState) throws {
        try state.validate()
        guard let (_,file)=try resolve(create:true) else { throw LocalRegistryError.protectedDataUnavailable }
        let exists=FileManager.default.fileExists(atPath:file.path)
        if exists {
            try validateExistingFile(file)
            // Verify the old file before writing; a missing/wrong key,
            // corruption or inaccessible previous state must not erase it.
            let previous=try LocalRegistryCodec.open(Data(contentsOf:file),key:key(create:false))
            guard previous==expected else { throw LocalRegistryError.invalid }
        } else {
            guard expected==LocalRegistryState() else { throw LocalRegistryError.invalid }
        }
        let ciphertext=try LocalRegistryCodec.seal(state,key:key(create:!exists))
        try ciphertext.write(to:file,options:[.atomic,.completeFileProtection])
    }
}
#endif
