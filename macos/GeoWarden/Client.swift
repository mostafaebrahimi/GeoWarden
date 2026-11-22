import Foundation

/// Line-delimited JSON over the service's Unix socket (same protocol as the Linux build).
enum ClientError: Error, LocalizedError {
    case unavailable(String)
    case failed(code: String, message: String)

    var errorDescription: String? {
        switch self {
        case .unavailable(let why): return why
        case .failed(_, let message): return message
        }
    }
}

enum Client {
    static var socketPath: String {
        ProcessInfo.processInfo.environment["GEOWARDEN_SOCKET"] ?? "/var/run/geowarden/geowarden.sock"
    }

    /// Sends one command and returns the raw JSON of `result`.
    static func call(_ command: String, params: [String: Any] = [:], timeout: Int = 5) throws -> Data {
        let fd = socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { throw ClientError.unavailable("socket() failed") }
        defer { close(fd) }

        var tv = timeval(tv_sec: timeout, tv_usec: 0)
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))

        var addr = sockaddr_un()
        addr.sun_family = sa_family_t(AF_UNIX)
        let pathBytes = Array(socketPath.utf8)
        let capacity = MemoryLayout.size(ofValue: addr.sun_path)
        guard pathBytes.count < capacity else { throw ClientError.unavailable("socket path too long") }
        withUnsafeMutableBytes(of: &addr.sun_path) { raw in
            for (i, b) in pathBytes.enumerated() { raw[i] = b }
            raw[pathBytes.count] = 0
        }
        addr.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
        let connected = withUnsafePointer(to: &addr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                connect(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size))
            }
        }
        guard connected == 0 else { throw ClientError.unavailable(String(cString: strerror(errno))) }

        let request: [String: Any] = ["command": command, "params": params]
        var payload = try JSONSerialization.data(withJSONObject: request)
        payload.append(0x0A)
        let sent = payload.withUnsafeBytes { buf in write(fd, buf.baseAddress, buf.count) }
        guard sent == payload.count else { throw ClientError.unavailable("write failed") }

        var reply = Data()
        var chunk = [UInt8](repeating: 0, count: 65536)
        while reply.last != 0x0A {
            let n = read(fd, &chunk, chunk.count)
            if n <= 0 { break }
            reply.append(contentsOf: chunk[0..<n])
        }
        guard let object = try? JSONSerialization.jsonObject(with: reply) as? [String: Any] else {
            throw ClientError.unavailable("malformed reply")
        }
        if (object["ok"] as? Bool) != true {
            throw ClientError.failed(code: object["code"] as? String ?? "error",
                                     message: object["error"] as? String ?? "unknown error")
        }
        return try JSONSerialization.data(withJSONObject: object["result"] ?? [String: Any](),
                                          options: [.fragmentsAllowed])
    }

    static func status() throws -> Snapshot {
        try JSONDecoder().decode(Snapshot.self, from: call("status", timeout: 3))
    }
}
