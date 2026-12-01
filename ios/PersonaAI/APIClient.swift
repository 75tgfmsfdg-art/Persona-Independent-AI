import Foundation

struct PairRequestResponse: Decodable {
    let request_id: String
    let status: String
}

struct PairStatusResponse: Decodable {
    let status: String
    let device_token: String?
}

struct SessionSummary: Decodable, Identifiable, Hashable {
    let id: String
    let title: String
}

struct SessionMessage: Decodable, Identifiable {
    let id: Int?
    let role: String
    let content: String
    let provider: String?
    let model: String?
    var identity: String { "\(id ?? -1)-\(role)-\(content.hashValue)" }
}

struct ChatSession: Decodable {
    let id: String
    let title: String
    let messages: [SessionMessage]
}

struct ChatResponse: Decodable {
    let session_id: String
    let answer: String
    let provider: String
    let model: String
    let route_reason: String
    let warning: String?
}

struct ProfileResponse: Decodable {
    let name: String
}

enum PersonaAPIError: LocalizedError {
    case invalidServerURL
    case invalidResponse
    case http(Int, String)

    var errorDescription: String? {
        switch self {
        case .invalidServerURL: return "Enter a valid HTTPS address for Independent AI."
        case .invalidResponse: return "The Independent AI server returned an unexpected response."
        case let .http(code, detail): return "Server error (\(code)): \(detail)"
        }
    }
}

final class APIClient {
    let baseURL: URL
    private let session: URLSession
    private let json = JSONDecoder()

    init(baseURL: URL) throws {
        guard baseURL.scheme?.lowercased() == "https",
              baseURL.host != nil,
              baseURL.user == nil,
              baseURL.password == nil,
              baseURL.query == nil,
              baseURL.fragment == nil else {
            throw PersonaAPIError.invalidServerURL
        }
        self.baseURL = baseURL
        self.session = URLSession(configuration: .ephemeral)
    }

    private func request<T: Decodable>(
        _ path: String,
        method: String = "GET",
        token: String? = nil,
        body: Encodable? = nil
    ) async throws -> T {
        guard let url = URL(string: path, relativeTo: baseURL)?.absoluteURL else {
            throw PersonaAPIError.invalidServerURL
        }
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONEncoder().encode(AnyEncodable(body))
        }
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw PersonaAPIError.invalidResponse }
        guard (200..<300).contains(http.statusCode) else {
            let detail = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["detail"] as? String
                ?? HTTPURLResponse.localizedString(forStatusCode: http.statusCode)
            throw PersonaAPIError.http(http.statusCode, detail)
        }
        return try json.decode(T.self, from: data)
    }

    func beginPairing(code: String, name: String) async throws -> PairRequestResponse {
        try await request("/api/devices/pair", method: "POST", body: PairBody(code: code, device_name: name))
    }

    func pairingStatus(_ id: String) async throws -> PairStatusResponse {
        try await request("/api/devices/pair-status/\(id)")
    }

    func acknowledgePairing(_ id: String, token: String) async throws {
        let _: ReceivedResponse = try await request(
            "/api/devices/pair-status/\(id)/received", method: "POST", token: token, body: EmptyBody()
        )
    }

    func health(token: String) async throws {
        let _: HealthResponse = try await request("/api/health", token: token)
    }

    func profile(token: String) async throws -> ProfileResponse {
        try await request("/api/profile", token: token)
    }

    func listSessions(token: String) async throws -> [SessionSummary] {
        try await request("/api/sessions", token: token)
    }

    func readSession(_ id: String, token: String) async throws -> ChatSession {
        try await request("/api/sessions/\(id)", token: token)
    }

    func createSession(token: String) async throws -> SessionSummary {
        try await request("/api/sessions", method: "POST", token: token,
                          body: NewSessionBody(title: "New conversation"))
    }

    func sendChat(_ body: ChatBody, token: String) async throws -> ChatResponse {
        try await request("/api/chat", method: "POST", token: token, body: body)
    }
}

private struct PairBody: Encodable { let code: String; let device_name: String }
private struct ReceivedResponse: Decodable { let received: Bool }
private struct HealthResponse: Decodable { let status: String; let name: String; let version: String; let mode: String }
private struct EmptyBody: Encodable {}
private struct NewSessionBody: Encodable { let title: String }

struct ChatBody: Encodable {
    let message: String
    let session_id: String?
    let allow_cloud: Bool
    let allow_sensitive_cloud: Bool
}

private struct AnyEncodable: Encodable {
    private let wrapped: any Encodable
    init(_ wrapped: any Encodable) { self.wrapped = wrapped }
    func encode(to encoder: Encoder) throws { try wrapped.encode(to: encoder) }
}
