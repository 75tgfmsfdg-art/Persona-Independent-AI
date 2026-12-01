import Foundation
import LocalAuthentication
import SwiftUI

@MainActor
final class PersonaModel: ObservableObject {
    @Published var serverAddress = UserDefaults.standard.string(forKey: "persona.server") ?? ""
    @Published var pairingCode = ""
    @Published var deviceName = "iPhone"
    @Published var isPaired = UserDefaults.standard.bool(forKey: "persona.paired")
    @Published var isLocked = true
    @Published var isWorking = false
    @Published var status = "Scan the QR shown on your desktop to connect this iPhone."
    @Published var assistantName = "Persona"
    @Published var sessions: [SessionSummary] = []
    @Published var selectedSessionID: String?
    @Published var messages: [SessionMessage] = []
    @Published var draft = ""
    @Published var allowCloud = false
    @Published var allowSensitiveCloud = false
    @Published var routeSummary = ""

    private let tokenStore = BiometricTokenStore()
    private var token: String?
    private var client: APIClient?
    private var lastActivity = Date()
    private let idleLockSeconds: TimeInterval = 180

    func pairFromQR(_ value: String) {
        guard let scannedURL = URL(string: value),
              scannedURL.scheme?.lowercased() == "https",
              let host = scannedURL.host,
              var components = URLComponents(url: scannedURL, resolvingAgainstBaseURL: false) else {
            status = "That QR code is not a valid HTTPS Persona link."
            return
        }
        var fragment = URLComponents()
        fragment.query = components.fragment ?? ""
        guard let code = fragment.queryItems?.first(where: { $0.name == "pair" })?.value,
              !code.isEmpty else {
            status = "This QR has no active pairing code. Create a fresh one on the desktop."
            return
        }
        components.path = "/"
        components.query = nil
        components.fragment = nil
        guard let origin = components.url?.absoluteString,
              !host.isEmpty else {
            status = "Could not read the server address from this QR."
            return
        }
        serverAddress = origin
        pairingCode = code
        UserDefaults.standard.set(origin, forKey: "persona.server")
        Task { await beginPairing() }
    }

    func beginPairing() async {
        guard !isWorking else { return }
        isWorking = true
        defer { isWorking = false }
        do {
            let api = try makeClient()
            let request = try await api.beginPairing(code: pairingCode.trimmingCharacters(in: .whitespacesAndNewlines),
                                                     name: deviceName)
            status = "Request sent. Keep this app open while you approve this iPhone on the desktop."
            let deadline = Date().addingTimeInterval(180)
            while Date() < deadline {
                try await Task.sleep(for: .seconds(1.5))
                let result = try await api.pairingStatus(request.request_id)
                switch result.status {
                case "pending": continue
                case "rejected": throw PairingFlowError.rejected
                case "expired": throw PairingFlowError.expired
                case "approved":
                    guard let receivedToken = result.device_token else { continue }
                    try tokenStore.save(receivedToken)
                    do {
                        try await api.acknowledgePairing(request.request_id, token: receivedToken)
                    } catch {
                        // Do not leave a credential behind when server enrollment did not finish.
                        tokenStore.delete()
                        throw error
                    }
                    token = receivedToken
                    client = api
                    isPaired = true
                    isLocked = false
                    lastActivity = Date()
                    UserDefaults.standard.set(true, forKey: "persona.paired")
                    status = "This iPhone is paired. Face ID will be required after three minutes idle."
                    await loadAssistant()
                    return
                default: throw PairingFlowError.unavailable
                }
            }
            throw PairingFlowError.expired
        } catch {
            token = nil
            isLocked = true
            status = error.localizedDescription
        }
    }

    func unlock() async {
        guard isPaired else { return }
        isWorking = true
        defer { isWorking = false }
        do {
            let context = try await tokenStore.biometricContext(reason: "Unlock Persona on this iPhone")
            let savedToken = try tokenStore.load(using: context)
            let api = try makeClient()
            try await api.health(token: savedToken)
            token = savedToken
            client = api
            isLocked = false
            lastActivity = Date()
            status = "Connected · Face ID unlocks this iPhone."
            await loadAssistant()
        } catch {
            token = nil
            isLocked = true
            status = error.localizedDescription
        }
    }

    func noteActivity() {
        guard token != nil, !isLocked else { return }
        lastActivity = Date()
    }

    func checkIdleLock() {
        guard token != nil, Date().timeIntervalSince(lastActivity) >= idleLockSeconds else { return }
        token = nil
        client = nil
        isLocked = true
        status = "Locked after three minutes idle. Unlock with Face ID to continue."
        messages = []
    }

    func lockNow() {
        guard isPaired else { return }
        token = nil
        client = nil
        isLocked = true
        messages = []
        status = "Locked. Unlock with Face ID to continue."
    }

    func sceneChanged(_ phase: ScenePhase) {
        if phase == .active { checkIdleLock() }
        if phase == .background { checkIdleLock() }
    }

    func createSession() async {
        guard let token, let client else { return }
        isWorking = true
        defer { isWorking = false }
        do {
            let created = try await client.createSession(token: token)
            selectedSessionID = created.id
            await refreshSessions()
            await openSession(created.id)
        } catch { status = error.localizedDescription }
    }

    func refreshSessions() async {
        guard let token, let client else { return }
        do {
            sessions = try await client.listSessions(token: token)
            if selectedSessionID == nil, let first = sessions.first {
                await openSession(first.id)
            }
        } catch { status = error.localizedDescription }
    }

    func openSession(_ id: String) async {
        guard let token, let client else { return }
        do {
            let session = try await client.readSession(id, token: token)
            selectedSessionID = id
            messages = session.messages
        } catch { status = error.localizedDescription }
    }

    func sendMessage() async {
        guard let token, let client else { return }
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        isWorking = true
        defer {
            isWorking = false
            allowCloud = false
            allowSensitiveCloud = false
        }
        noteActivity()
        do {
            let response = try await client.sendChat(
                ChatBody(message: text, session_id: selectedSessionID,
                         allow_cloud: allowCloud, allow_sensitive_cloud: allowSensitiveCloud),
                token: token
            )
            draft = ""
            selectedSessionID = response.session_id
            routeSummary = "\(response.provider) · \(response.model) · \(response.route_reason)"
            status = response.warning ?? "Saved to this conversation."
            await refreshSessions()
            await openSession(response.session_id)
        } catch { status = error.localizedDescription }
    }

    func forgetThisIPhone() {
        tokenStore.delete()
        UserDefaults.standard.set(false, forKey: "persona.paired")
        isPaired = false
        isLocked = true
        token = nil
        client = nil
        sessions = []
        messages = []
        selectedSessionID = nil
        status = "The local credential was removed. Also revoke this iPhone in Manage paired phones on the desktop."
    }

    private func loadAssistant() async {
        guard let token, let client else { return }
        do {
            assistantName = try await client.profile(token: token).name
            await refreshSessions()
        } catch { status = error.localizedDescription }
    }

    private func makeClient() throws -> APIClient {
        guard let url = URL(string: serverAddress.trimmingCharacters(in: .whitespacesAndNewlines)) else {
            throw PersonaAPIError.invalidServerURL
        }
        let api = try APIClient(baseURL: url)
        client = api
        return api
    }
}

private enum PairingFlowError: LocalizedError {
    case rejected, expired, unavailable
    var errorDescription: String? {
        switch self {
        case .rejected: return "This iPhone pairing request was rejected on the desktop."
        case .expired: return "The pairing request expired. Create a fresh QR code on the desktop."
        case .unavailable: return "The pairing request is no longer available. Start again from the desktop."
        }
    }
}
