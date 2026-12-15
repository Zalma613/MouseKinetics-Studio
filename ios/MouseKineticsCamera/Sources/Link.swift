import Foundation

/// Trusts the computer's self-signed certificate, but only for the address the user typed or scanned, and for the
/// private network of the phone's own Personal Hotspot (the cable connection).
final class LinkDelegate: NSObject, URLSessionDelegate, URLSessionTaskDelegate {
    var trustedHost = ""

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let space = challenge.protectionSpace
        if space.authenticationMethod == NSURLAuthenticationMethodServerTrust, let trust = space.serverTrust,
           (space.host == trustedHost && !trustedHost.isEmpty || isHotspotAddress(space.host)) {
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

/// Where a recording's upload stands, for the progress card.
struct UploadState: Equatable {
    var name: String
    var sentBytes: Int64 = 0
    var queuedBytes: Int64 = 0  // pieces made but not yet confirmed by the computer
    var recordingOpen = true  // the recording is still being filmed, so more pieces will come
    var done = false
    var problem = ""

    /// 0...1 once the recording has stopped; while it is filmed the end is not known yet.
    var fraction: Double {
        let total = sentBytes + queuedBytes
        return total > 0 ? Double(sentBytes) / Double(total) : 0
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
    private let progress: @Sendable (UploadState) -> Void
    private var state: UploadState

    init(base: URL, session: URLSession, name: String, meta: [String: String], report: @escaping @Sendable (String, Bool) -> Void,
         progress: @escaping @Sendable (UploadState) -> Void = { _ in }) {
        self.base = base
        self.session = session
        self.name = name
        self.meta = meta
        self.report = report
        self.progress = progress
        self.state = UploadState(name: name)
        let chars = Array("abcdefghijklmnopqrstuvwxyz0123456789")
        self.id = String((0..<18).map { _ in chars.randomElement()! })
    }

    private func publish(problem: String = "", done: Bool = false) {
        state.sentBytes = sentBytes
        state.queuedBytes = queue.reduce(0) { $0 + Int64($1.count) }
        state.recordingOpen = !finished
        state.problem = problem
        state.done = done
        progress(state)
    }

    func add(_ data: Data) {
        queue.append(data)
        publish()
        kick()
    }

    func finish() {
        finished = true
        publish()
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
                URLQueryItem(name: "pending", value: String(state.queuedBytes)),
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
                    if exp < n { report("A gép újraindult, a felvétel nem menthető.", true); publish(problem: "A gép újraindult, a felvétel nem menthető."); return }
                    try? await Task.sleep(nanoseconds: 500_000_000)
                    continue
                }
                guard (200..<300).contains(code) else {
                    report("Feltöltési hiba (HTTP \(code))", false)
                    publish(problem: "Feltöltési hiba (HTTP \(code))")
                    try? await Task.sleep(nanoseconds: 2_000_000_000)
                    continue
                }
                if !queue.isEmpty { queue.removeFirst() }
                n += 1
                sentBytes += Int64(body.count)
                if last { report("Mentve a gépen: \(name)", true); publish(done: true); return }
                let waiting = queue.count > 3 ? " · vár: \(queue.count) s" : ""
                report(String(format: "Elküldve: %.1f MB", Double(sentBytes) / 1_048_576) + waiting, false)
                publish()
            } catch {
                report("A gép nem érhető el, újrapróbálom: " + connectionProblem(error), false)
                publish(problem: "A gép nem érhető el, újrapróbálom: " + connectionProblem(error))
                try? await Task.sleep(nanoseconds: 1_000_000_000)  // Wi-Fi gap: keep the pieces and try again
            }
        }
    }
}
