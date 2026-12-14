import Foundation

/// Trusts the computer's self-signed certificate, but only for the address the user typed or scanned.
final class LinkDelegate: NSObject, URLSessionDelegate, URLSessionTaskDelegate {
    var trustedHost = ""

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let space = challenge.protectionSpace
        if space.authenticationMethod == NSURLAuthenticationMethodServerTrust, let trust = space.serverTrust,
           !trustedHost.isEmpty, space.host == trustedHost {
            completionHandler(.useCredential, URLCredential(trust: trust))
        } else {
            completionHandler(.performDefaultHandling, nil)
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        urlSession(session, didReceive: challenge, completionHandler: completionHandler)
    }
}

/// One recording on its way to the computer: pieces are numbered and sent in order, a lost one is repeated.
actor UploadJob {
    private let base: URL
    private let session: URLSession
    private let id: String
    private let name: String
    private let meta: [String: String]
    private var queue: [Data] = []
    private var n = 0
    private var finished = false
    private var running = false
    private var sentBytes: Int64 = 0
    private let report: @Sendable (String, Bool) -> Void

    init(base: URL, session: URLSession, name: String, meta: [String: String], report: @escaping @Sendable (String, Bool) -> Void) {
        self.base = base
        self.session = session
        self.name = name
        self.meta = meta
        self.report = report
        let chars = Array("abcdefghijklmnopqrstuvwxyz0123456789")
        self.id = String((0..<18).map { _ in chars.randomElement()! })
    }

    func add(_ data: Data) {
        queue.append(data)
        kick()
    }

    func finish() {
        finished = true
        kick()
    }

    private func kick() {
        guard !running else { return }
        running = true
        Task { await loop() }
    }

    private func loop() async {
        defer { running = false }
        while !queue.isEmpty || finished {
            let last = finished && queue.count <= 1
            let body = queue.first ?? Data()
            var comps = URLComponents(url: base.appendingPathComponent("api/record/phone-chunk"), resolvingAgainstBaseURL: false)!
            comps.queryItems = [
                URLQueryItem(name: "id", value: id), URLQueryItem(name: "n", value: String(n)),
                URLQueryItem(name: "filename", value: name), URLQueryItem(name: "last", value: last ? "1" : "0"),
                URLQueryItem(name: "test", value: meta["test"] ?? ""), URLQueryItem(name: "session", value: meta["session"] ?? ""),
                URLQueryItem(name: "animal", value: meta["animal"] ?? ""),
            ]
            var req = URLRequest(url: comps.url!)
            req.httpMethod = "POST"
            req.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
            req.timeoutInterval = 30
            do {
                let (_, resp) = try await session.upload(for: req, from: body)
                let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
                if code == 409 {
                    let exp = Int((resp as? HTTPURLResponse)?.value(forHTTPHeaderField: "X-Expected") ?? "") ?? n
                    if exp < n { report("A gép újraindult, a felvétel nem menthető.", true); return }
                    try? await Task.sleep(nanoseconds: 500_000_000)
                    continue
                }
                guard (200..<300).contains(code) else {
                    report("Feltöltési hiba (HTTP \(code))", false)
                    try? await Task.sleep(nanoseconds: 2_000_000_000)
                    continue
                }
                if !queue.isEmpty { queue.removeFirst() }
                n += 1
                sentBytes += Int64(body.count)
                if last { report("Mentve a gépen: \(name)", true); return }
                let waiting = queue.count > 3 ? " · vár: \(queue.count) s" : ""
                report(String(format: "Elküldve: %.1f MB", Double(sentBytes) / 1_048_576) + waiting, false)
            } catch {
                report("A gép nem érhető el, újrapróbálom: " + connectionProblem(error), false)
                try? await Task.sleep(nanoseconds: 1_000_000_000)  // Wi-Fi gap: keep the pieces and try again
            }
        }
    }
}
