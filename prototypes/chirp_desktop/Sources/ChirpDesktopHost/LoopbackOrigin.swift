import Foundation

struct LoopbackOrigin: Equatable {
    let scheme: String
    let host: String
    let port: Int

    init?(_ url: URL) {
        guard
            let components = URLComponents(url: url, resolvingAgainstBaseURL: true),
            let scheme = components.scheme?.lowercased(),
            scheme == "http" || scheme == "https",
            let host = components.percentEncodedHost,
            host == "127.0.0.1" || host == "[::1]",
            components.user == nil,
            components.password == nil
        else {
            return nil
        }

        if components.rangeOfPort != nil && components.port == nil {
            return nil
        }
        let port = components.port ?? (scheme == "https" ? 443 : 80)
        guard (1...65_535).contains(port) else {
            return nil
        }

        self.scheme = scheme
        self.host = host
        self.port = port
    }

    func contains(_ url: URL?) -> Bool {
        guard let url else { return false }
        return Self(url) == self
    }
}
