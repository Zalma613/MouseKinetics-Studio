import Foundation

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
