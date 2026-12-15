import Foundation
import Darwin

/// The addresses worth trying for what was typed or scanned. The program listens twice, HTTPS one port above plain HTTP,
/// and both move up when a port is taken, so the typed port alone is often the wrong one. A phone app can use either.
func addressCandidates(_ address: String) -> [URL] {
    let text = address.trimmingCharacters(in: .whitespaces)
    guard !text.isEmpty, let typed = URLComponents(string: text.contains("://") ? text : "https://\(text)"),
          let host = typed.host, !host.isEmpty else { return [] }
    let port = typed.port ?? 8010  // the program's first port
    return [("https", port), ("https", port + 1), ("https", port - 1), ("http", port)].compactMap { scheme, p in
        var c = URLComponents()
        c.scheme = scheme
        c.host = host
        c.port = p
        c.path = "/"
        return c.url
    }
}

/// Asks the candidates one after the other; the first that answers as the program wins.
/// Without a winner, `failures` says for each what went wrong.
func findComputer(_ candidates: [URL], session: URLSession) async -> (url: URL?, failures: [(URL, Error)]) {
    var failures: [(URL, Error)] = []
    for base in candidates {
        var req = URLRequest(url: base.appendingPathComponent("api/record/phone-status"))
        req.timeoutInterval = 4
        do {
            let (_, resp) = try await session.data(for: req)
            if (resp as? HTTPURLResponse)?.statusCode == 200 { return (base, []) }
            failures.append((base, URLError(.badServerResponse)))
        } catch {
            failures.append((base, error))
        }
    }
    return (nil, failures)
}

func addressName(_ url: URL) -> String { "\(url.scheme ?? "") \(url.port ?? 0)" }

/// One reason for the status line: a certificate error only means "wrong port" when another candidate says more.
func mainProblem(_ failures: [(URL, Error)]) -> String {
    let tls = [NSURLErrorSecureConnectionFailed, NSURLErrorNetworkConnectionLost, NSURLErrorBadServerResponse]
    let pick = failures.first { !tls.contains(($0.1 as NSError).code) } ?? failures.first
    return pick.map { connectionProblem($0.1) } ?? "ismeretlen hiba"
}

// MARK: - cable (Personal Hotspot over USB)

/// The Personal Hotspot is a private network of its own: the phone is 172.20.10.1 and a computer plugged in by cable
/// (or joined by Wi-Fi) gets 172.20.10.2 and up. Nothing leaves the phone, so the picture arrives straight and fast.
func isHotspotAddress(_ host: String) -> Bool { host.hasPrefix("172.20.10.") }

/// True while the phone's Personal Hotspot is on (its own interface carries 172.20.10.1).
func hotspotActive() -> Bool {
    var list: UnsafeMutablePointer<ifaddrs>?
    guard getifaddrs(&list) == 0, let first = list else { return false }
    defer { freeifaddrs(list) }
    var p: UnsafeMutablePointer<ifaddrs>? = first
    while let cur = p {
        if let sa = cur.pointee.ifa_addr, sa.pointee.sa_family == UInt8(AF_INET) {
            var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
            if getnameinfo(sa, socklen_t(sa.pointee.sa_len), &host, socklen_t(host.count), nil, 0, NI_NUMERICHOST) == 0,
               String(cString: host) == "172.20.10.1" { return true }
        }
        p = cur.pointee.ifa_next
    }
    return false
}

/// Looks for the program on the hotspot network: every address a computer can get there, on the ports the program uses.
/// All at once, with a short wait, so the search takes about a second.
func findCableComputer(session: URLSession) async -> URL? {
    var probes: [URL] = []
    for n in 2...14 {
        for (scheme, port) in [("https", 8011), ("http", 8010), ("https", 8013), ("http", 8012)] {
            var c = URLComponents()
            c.scheme = scheme; c.host = "172.20.10.\(n)"; c.port = port; c.path = "/"
            if let u = c.url { probes.append(u) }
        }
    }
    return await withTaskGroup(of: URL?.self) { group in
        for base in probes {
            group.addTask {
                var req = URLRequest(url: base.appendingPathComponent("api/record/phone-status"))
                req.timeoutInterval = 1.5
                guard let (_, resp) = try? await session.data(for: req), (resp as? HTTPURLResponse)?.statusCode == 200 else { return nil }
                return base
            }
        }
        for await found in group {
            if let url = found { group.cancelAll(); return url }
        }
        return nil
    }
}
