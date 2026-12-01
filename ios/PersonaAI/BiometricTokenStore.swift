import Foundation
import LocalAuthentication
import Security

enum BiometricStoreError: LocalizedError {
    case unavailable
    case keychain(OSStatus)
    case emptyToken

    var errorDescription: String? {
        switch self {
        case .unavailable: return "Face ID is unavailable or not enrolled. Pairing stays locked on this device."
        case let .keychain(status): return "Secure token storage failed (\(status)). Re-pair this iPhone."
        case .emptyToken: return "No paired-device credential is stored. Pair this iPhone again."
        }
    }
}

final class BiometricTokenStore {
    private let service = "com.independentai.persona"
    private let account = "paired-device-token"

    func biometricContext(reason: String) async throws -> LAContext {
        let context = LAContext()
        context.localizedFallbackTitle = ""
        context.touchIDAuthenticationAllowableReuseDuration = 0
        var error: NSError?
        guard context.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: &error) else {
            throw BiometricStoreError.unavailable
        }
        let succeeded = try await context.evaluatePolicy(.deviceOwnerAuthenticationWithBiometrics,
                                                         localizedReason: reason)
        guard succeeded else { throw BiometricStoreError.unavailable }
        return context
    }

    func save(_ token: String) throws {
        guard !token.isEmpty else { throw BiometricStoreError.emptyToken }
        var accessError: Unmanaged<CFError>?
        guard let access = SecAccessControlCreateWithFlags(
            nil,
            kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
            .biometryCurrentSet,
            &accessError
        ) else { throw BiometricStoreError.unavailable }

        let base: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(base as CFDictionary)
        var item = base
        item[kSecAttrAccessControl as String] = access
        item[kSecValueData as String] = Data(token.utf8)
        let status = SecItemAdd(item as CFDictionary, nil)
        guard status == errSecSuccess else { throw BiometricStoreError.keychain(status) }
    }

    func load(using context: LAContext) throws -> String {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
            kSecUseAuthenticationContext as String: context,
            kSecUseOperationPrompt as String: "Unlock Persona with Face ID",
        ]
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess, let data = result as? Data,
              let token = String(data: data, encoding: .utf8) else {
            if status == errSecItemNotFound { throw BiometricStoreError.emptyToken }
            throw BiometricStoreError.keychain(status)
        }
        return token
    }

    func delete() {
        SecItemDelete([
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ] as CFDictionary)
    }
}
