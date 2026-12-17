import AVFoundation
import CoreImage
import CoreMotion
import SwiftUI
import UniformTypeIdentifiers

/// The phone as the computer's camera: live picture over a WebSocket, recordings filmed here at the real frame rate
/// and sent to the computer in one-second pieces while they are made (same protocol as the browser page /telefon).
final class CameraController: NSObject, ObservableObject {
    // ---- shown in the interface
    @Published var address = UserDefaults.standard.string(forKey: "address") ?? ""
    @Published var status = "Nincs kapcsolat"
    @Published var connected = false
    @Published var recording = false
    @Published var info = ""
    @Published var upload = ""
    @Published var quality = ""
    @Published var qualityBad = false
    @Published var locked = false
    @Published var torchOn = false
    @Published var hasTorch = false
    @Published var showGrid = true
    @Published var cable = ""  // "" until the program has been found on the Personal Hotspot network, then its address
    @Published var hotspot = false  // the phone's Personal Hotspot is on
    @Published var lens: Lens = Lens(rawValue: UserDefaults.standard.string(forKey: "lens") ?? "") ?? .wide
    @Published var lenses: [Lens] = [.wide]  // the ones this phone has
    @Published var scanning = false
    @Published var tilt = ""
    @Published var tiltOff = false
    @Published var hint = ""
    @Published var uploadState: UploadState?  // the running or last upload, for the progress card
    @Published var previewOrientation: AVCaptureVideoOrientation = .landscapeRight  // follows the phone at once
    private var captureOrientation: AVCaptureVideoOrientation = .landscapeRight  // of the pictures and videos; fixed while recording
    private var deviceOrientation: AVCaptureVideoOrientation = .landscapeRight  // the last known one of the phone
    @Published var fps = UserDefaults.standard.integer(forKey: "fps") == 0 ? 60 : UserDefaults.standard.integer(forKey: "fps") {
        didSet { UserDefaults.standard.set(fps, forKey: "fps"); sessionQueue.async { self.applyFormat() } }
    }
    @Published var audioMode = UserDefaults.standard.string(forKey: "audioMode") ?? "auto" {  // auto: on for hot plate only
        didSet { UserDefaults.standard.set(audioMode, forKey: "audioMode") }
    }

    let session = AVCaptureSession()
    private let sessionQueue = DispatchQueue(label: "camera.session")
    private let frameQueue = DispatchQueue(label: "camera.frames")
    private let writerQueue = DispatchQueue(label: "camera.writer")
    private var device: AVCaptureDevice?
    private let videoOut = AVCaptureVideoDataOutput()
    private let audioOut = AVCaptureAudioDataOutput()
    private let metaOut = AVCaptureMetadataOutput()
    private var hasAudioInput = false

    // ---- connection
    private let link = LinkDelegate()
    /// The program on the Wi-Fi lets only a paired phone in: the token from its QR code goes with every request.
    private var sessionToken = ""
    private var builtSession: URLSession?
    var urlSession: URLSession {
        let token = UserDefaults.standard.string(forKey: "pairToken") ?? ""
        if let s = builtSession, token == sessionToken { return s }
        let cfg = URLSessionConfiguration.default
        if !token.isEmpty { cfg.httpAdditionalHeaders = ["X-MK-Token": token] }
        let s = URLSession(configuration: cfg, delegate: link, delegateQueue: nil)
        builtSession = s
        sessionToken = token
        return s
    }
    private var socket: URLSessionWebSocketTask?
    private var retry = 0
    private var found: URL?  // the address that answered last (scheme and port may differ from what was typed)
    private var needsSearch = true
    private var searching = false
    private var generation = 0  // a new address makes running searches and retries void
    private var seq: UInt32 = 0
    private var inflight = 0
    private var lastSent = CACurrentMediaTime()
    // The live picture is only a view: it must never fall behind. A frame is sent only when the earlier ones have been
    // confirmed by the network, and on a slow link (VPN relay, weak Wi-Fi) the picture gets smaller and rarer by itself.
    private let previewLevels: [(width: Double, interval: Double, quality: Double)] = [
        (960, 1.0 / 20, 0.7), (640, 1.0 / 10, 0.65), (480, 1.0 / 5, 0.55), (320, 1.0 / 2, 0.5),
    ]
    private var previewLevel = 0
    private var sendsOut = 0  // frames handed to the socket and not yet confirmed
    // The socket's own confirmation only means "the system took it": a VPN relay or a slow Wi-Fi keeps hundreds of KB in the
    // system's queue, i.e. seconds of delay. The program therefore answers every picture with {"ack": n}; once it does, a picture
    // is sent only when the earlier ones have really arrived, and the round trip decides the size (an older program sends no ack).
    private var ackSeen = false
    private var unacked: [UInt32: Double] = [:]  // picture number -> when it was sent
    private var slowSends = 0
    private var fastSends = 0
    private var recordingNow = false  // while filming, the recording's upload gets the bandwidth first
    private let ci = CIContext()

    // ---- recording
    private var writer: AVAssetWriter?
    private var videoInput: AVAssetWriterInput?
    private var audioInput: AVAssetWriterInput?
    private var sessionStarted = false
    private var wantAudio = false
    private var pending: [String: String]?
    private var job: UploadJob?
    private var qCounts: [String: Int] = [:]
    private var qN = 0

    // ---- tilt reference
    private let motion = CMMotionManager()

    override init() {
        super.init()
        link.trustedHost = host(of: address)
        if UserDefaults.standard.string(forKey: "foundFor") == address { found = UserDefaults.standard.url(forKey: "found") }
    }

    // MARK: - camera

    private var started = false

    func start() {
        guard !started else { return }  // the camera tab appears again after the Journal tab
        started = true
        AVCaptureDevice.requestAccess(for: .video) { ok in
            guard ok else { DispatchQueue.main.async { self.status = "Nincs kameraengedély (Beállítások > Telefonkamera)" }; return }
            AVCaptureDevice.requestAccess(for: .audio) { _ in
                self.sessionQueue.async { self.configure() }
            }
        }
        startMotion()
        UIDevice.current.beginGeneratingDeviceOrientationNotifications()
        NotificationCenter.default.addObserver(forName: UIDevice.orientationDidChangeNotification, object: nil, queue: .main) { [weak self] _ in
            self?.orientationChanged()
        }
        orientationChanged()
        connect()
        watchCable()
    }

    /// The phone turned: the preview turns with it, the pictures and videos too (but not in the middle of a recording,
    /// which keeps the size it started with).
    private func orientationChanged() {
        let o: AVCaptureVideoOrientation
        switch UIDevice.current.orientation {  // the device's landscape-left is the camera's landscape-right
        case .portrait: o = .portrait
        case .portraitUpsideDown: o = .portraitUpsideDown
        case .landscapeLeft: o = .landscapeRight
        case .landscapeRight: o = .landscapeLeft
        default: return  // flat or unknown: keep the last one
        }
        deviceOrientation = o
        previewOrientation = o == .portraitUpsideDown ? .portrait : o  // the interface itself never turns upside down
        if !recording { applyCaptureOrientation(o) }
    }

    private func applyCaptureOrientation(_ o: AVCaptureVideoOrientation) {
        captureOrientation = o
        sessionQueue.async {
            if let c = self.videoOut.connection(with: .video), c.isVideoOrientationSupported { c.videoOrientation = o }
        }
    }

    private func configure() {
        session.beginConfiguration()
        session.sessionPreset = .inputPriority
        let have = Lens.allCases.filter { $0.device != nil }
        DispatchQueue.main.async { self.lenses = have.isEmpty ? [.wide] : have }
        guard let dev = (lens.device ?? Lens.wide.device),
              let input = try? AVCaptureDeviceInput(device: dev), session.canAddInput(input) else {
            session.commitConfiguration()
            DispatchQueue.main.async { self.status = "A kamera nem indítható" }
            return
        }
        session.addInput(input)
        device = dev
        if lens.device == nil { DispatchQueue.main.async { self.lens = .wide } }  // the saved lens is not on this phone
        if AVCaptureDevice.authorizationStatus(for: .audio) == .authorized,
           let mic = AVCaptureDevice.default(for: .audio), let micIn = try? AVCaptureDeviceInput(device: mic), session.canAddInput(micIn) {
            session.addInput(micIn)
            hasAudioInput = true
        }
        // raw sound on purpose: no echo cancelling or noise reduction, so the hot plate's steady beep survives
        session.automaticallyConfiguresApplicationAudioSession = false
        try? AVAudioSession.sharedInstance().setCategory(.playAndRecord, mode: .measurement, options: [.defaultToSpeaker])
        try? AVAudioSession.sharedInstance().setActive(true)
        videoOut.alwaysDiscardsLateVideoFrames = true
        videoOut.setSampleBufferDelegate(self, queue: frameQueue)
        if session.canAddOutput(videoOut) { session.addOutput(videoOut) }
        if hasAudioInput {
            audioOut.setSampleBufferDelegate(self, queue: frameQueue)
            if session.canAddOutput(audioOut) { session.addOutput(audioOut) }
        }
        if session.canAddOutput(metaOut) {
            session.addOutput(metaOut)
            metaOut.setMetadataObjectsDelegate(self, queue: .main)
            if metaOut.availableMetadataObjectTypes.contains(.qr) { metaOut.metadataObjectTypes = [.qr] }
        }
        if let c = videoOut.connection(with: .video), c.isVideoOrientationSupported { c.videoOrientation = captureOrientation }
        session.commitConfiguration()
        applyFormat()
        session.startRunning()
        let torch = dev.hasTorch
        DispatchQueue.main.async { self.hasTorch = torch }
    }

    /// Switches the lens (not while filming: a recording keeps one lens).
    func setLens(_ l: Lens) {
        guard l != lens || device == nil, !recording, let newDev = l.device else {
            if recording { hint = "Felvétel közben nem lehet objektívet váltani" }
            return
        }
        sessionQueue.async {
            guard let input = try? AVCaptureDeviceInput(device: newDev) else { return }
            self.session.beginConfiguration()
            if let old = self.session.inputs.compactMap({ $0 as? AVCaptureDeviceInput }).first(where: { $0.device.hasMediaType(.video) }) {
                self.session.removeInput(old)
            }
            if self.session.canAddInput(input) { self.session.addInput(input); self.device = newDev }
            if let c = self.videoOut.connection(with: .video), c.isVideoOrientationSupported { c.videoOrientation = self.captureOrientation }
            self.session.commitConfiguration()
            self.applyFormat()
            let torch = newDev.hasTorch
            DispatchQueue.main.async {
                self.lens = l
                UserDefaults.standard.set(l.rawValue, forKey: "lens")
                self.hasTorch = torch
                self.torchOn = false
                self.locked = false
                self.hint = "Objektív: \(l.label)"
            }
        }
    }

    /// One tap sets everything a kind of recording needs.
    func apply(_ p: RecordingProfile) {
        guard !recording else { hint = "Felvétel közben nem lehet sablont váltani"; return }  // nor fps or sound
        setLens(p.lens)
        fps = p.fps
        audioMode = p.audio
        showGrid = p.grid
    }

    /// 1920 x 1080 at the chosen frame rate where the phone has such a format, otherwise the nearest one.
    private func applyFormat() {
        guard let dev = device else { return }
        let want = Double(fps)
        let formats = dev.formats.filter { f in
            let d = CMVideoFormatDescriptionGetDimensions(f.formatDescription)
            return d.width == 1920 && d.height == 1080 && f.videoSupportedFrameRateRanges.contains { $0.maxFrameRate >= want }
        }
        guard let format = formats.first ?? dev.formats.filter({ f in
            f.videoSupportedFrameRateRanges.contains { $0.maxFrameRate >= want } }).max(by: {
                CMVideoFormatDescriptionGetDimensions($0.formatDescription).width < CMVideoFormatDescriptionGetDimensions($1.formatDescription).width }) else {
            DispatchQueue.main.async { self.hint = "Ennél a képsebességnél nincs formátum, marad a mostani." }
            return
        }
        do {
            try dev.lockForConfiguration()
            dev.activeFormat = format
            let d = CMTime(value: 1, timescale: CMTimeScale(fps))
            dev.activeVideoMinFrameDuration = d
            dev.activeVideoMaxFrameDuration = d
            dev.unlockForConfiguration()
        } catch { return }
        let dim = CMVideoFormatDescriptionGetDimensions(format.formatDescription)
        DispatchQueue.main.async { self.info = "\(dim.width) × \(dim.height) @ \(self.fps) fps" + (self.hasAudioInput ? " · 🎙" : "") }
    }

    // MARK: - focus, exposure, white balance, lamp

    func toggleLock() {
        guard let dev = device else { return }
        sessionQueue.async {
            do {
                try dev.lockForConfiguration()
                let lock = !self.locked
                if lock {
                    if dev.isFocusModeSupported(.locked) { dev.focusMode = .locked }
                    if dev.isExposureModeSupported(.locked) { dev.exposureMode = .locked }
                    if dev.isWhiteBalanceModeSupported(.locked) { dev.whiteBalanceMode = .locked }
                } else {
                    if dev.isFocusModeSupported(.continuousAutoFocus) { dev.focusMode = .continuousAutoFocus }
                    if dev.isExposureModeSupported(.continuousAutoExposure) { dev.exposureMode = .continuousAutoExposure }
                    if dev.isWhiteBalanceModeSupported(.continuousAutoWhiteBalance) { dev.whiteBalanceMode = .continuousAutoWhiteBalance }
                }
                dev.unlockForConfiguration()
                DispatchQueue.main.async {
                    self.locked = lock
                    self.hint = lock ? "Rögzítve: fókusz, fény, fehéregyensúly" : "Feloldva"
                }
            } catch { DispatchQueue.main.async { self.hint = "A zár nem állítható" } }
        }
    }

    func toggleTorch() {
        guard let dev = device, dev.hasTorch else { return }
        sessionQueue.async {
            do {
                try dev.lockForConfiguration()
                let on = dev.torchMode != .on
                dev.torchMode = on ? .on : .off
                dev.unlockForConfiguration()
                DispatchQueue.main.async { self.torchOn = on }
            } catch {}
        }
    }

    // MARK: - cable (Personal Hotspot over USB)

    private var cableBusy = false
    private var cableChecked = Date.distantPast

    var onCable: Bool { isHotspotAddress(host(of: address)) }

    /// Looks for the program on the Personal Hotspot network and switches to it. By hand (`auto` false) it says why it fails.
    func useCable(auto: Bool = false) {
        guard !cableBusy else { return }
        guard hotspotActive() else {
            if !auto { hint = "A Személyes hotspot nincs bekapcsolva. Kapcsold be a telefonon (Beállítások > Személyes hotspot), és dugd USB-kábellel a Machez." }
            return
        }
        cableBusy = true
        if !auto { hint = "Kábeles kapcsolat keresése…" }
        Task { @MainActor in
            defer { cableBusy = false; cableChecked = Date() }
            guard let url = await findCableComputer(session: urlSession) else {
                if !auto { hint = "A hotspot be van kapcsolva, de a gépet nem találom rajta. Csatlakozik a Mac a telefon hotspotjához (USB-kábel, a Mac Hálózat beállításában „iPhone USB”)? Fut a program a Mac-en?" }
                return
            }
            if !onCable { UserDefaults.standard.set(address, forKey: "addressBeforeCable") }
            cable = "\(url.host ?? ""):\(url.port ?? 0)"
            hint = "Kábeles kapcsolat: \(cable)"
            setAddress(cable)
        }
    }

    /// Every few seconds: with the cable plugged in the phone moves to it (not in the middle of a recording);
    /// without it the phone goes back to the address it had before.
    private func watchCable() {
        Timer.scheduledTimer(withTimeInterval: 4, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            let on = hotspotActive()
            if on != self.hotspot { self.hotspot = on }
            if self.recording { return }
            if on {
                if !self.onCable && Date().timeIntervalSince(self.cableChecked) > 10 { self.useCable(auto: true) }
            } else if self.onCable, let before = UserDefaults.standard.string(forKey: "addressBeforeCable"), !before.isEmpty {
                self.cable = ""
                self.hint = "A kábeles kapcsolat megszűnt, vissza az előző címre."
                self.setAddress(before)
            }
        }
    }

    // MARK: - connection to the computer

    private func host(of address: String) -> String {
        URL(string: address.contains("://") ? address : "https://\(address)")?.host ?? ""
    }

    /// The one address everything uses: the picture, the uploads, the Journal and the overview.
    var baseURL: URL? { found ?? addressCandidates(address).first }

    func setAddress(_ typed: String) {
        // an address copied from the QR code carries the pairing token (?pair=...): keep it apart from the address
        var text = typed.trimmingCharacters(in: .whitespaces)
        if let comps = URLComponents(string: text.contains("://") ? text : "https://\(text)"),
           let token = comps.queryItems?.first(where: { $0.name == "pair" })?.value, !token.isEmpty {
            UserDefaults.standard.set(token, forKey: "pairToken")
            builtSession = nil
            var clean = comps
            clean.queryItems = nil
            clean.path = ""
            text = (clean.host ?? text) + (clean.port.map { ":\($0)" } ?? "")
        }
        if text != address { found = nil }
        address = text
        UserDefaults.standard.set(text, forKey: "address")
        link.trustedHost = host(of: text)
        reconnect()
    }

    func reconnect() {
        socket?.cancel(with: .goingAway, reason: nil)
        socket = nil
        retry = 0
        generation += 1
        searching = false
        needsSearch = true
        connected = false
        connect()
    }

    private func remember(_ url: URL) {
        found = url
        needsSearch = false
        UserDefaults.standard.set(url, forKey: "found")
        UserDefaults.standard.set(address, forKey: "foundFor")
    }

    /// Tries every candidate and says which one works, or why each does not.
    func testConnection() {
        var candidates = addressCandidates(address)
        guard !candidates.isEmpty else { hint = "Előbb add meg a gép címét."; return }
        if let f = found { candidates = [f] + candidates.filter { $0 != f } }
        hint = "Kapcsolat tesztelése…"
        let gen = generation
        Task { @MainActor in
            let result = await findComputer(candidates, session: urlSession)
            guard gen == generation else { return }
            if let url = result.url {
                let changed = url != found
                hint = "A gép elérhető: \(addressName(url))."
                remember(url)
                if changed || !connected { reconnect() }
            } else {
                hint = "Egyik sem válaszol:\n" + result.failures.map { "\(addressName($0.0)): \(connectionProblem($0.1))" }.joined(separator: "\n")
            }
        }
    }

    /// Opens the live connection; first looks for the address that answers, if that is not known or stopped working.
    func connect() {
        let candidates = addressCandidates(address)
        guard !candidates.isEmpty else {
            DispatchQueue.main.async { self.status = "Olvasd be a QR-kódot a gép Felvétel oldaláról" }
            return
        }
        guard needsSearch else { openSocket(); return }
        guard !searching else { return }
        searching = true
        if retry == 0 { DispatchQueue.main.async { self.status = "Kapcsolódás…" } }  // a retry keeps the reason on screen
        let order = found.map { f in [f] + candidates.filter { $0 != f } } ?? candidates
        let gen = generation
        Task { @MainActor in
            let result = await findComputer(order, session: urlSession)
            guard gen == generation else { return }
            searching = false
            if let url = result.url {
                remember(url)
                openSocket()
            } else {
                connected = false
                status = "Nem érhető el: " + mainProblem(result.failures)
                retryLater(gen)
            }
        }
    }

    private func retryLater(_ gen: Int) {
        retry += 1
        DispatchQueue.main.asyncAfter(deadline: .now() + min(5.0, 0.5 + 0.5 * Double(retry))) {
            if gen == self.generation && self.socket == nil { self.connect() }
        }
    }

    private func openSocket() {
        guard let base = baseURL, var comps = URLComponents(url: base.appendingPathComponent("api/record/phone-feed"), resolvingAgainstBaseURL: false) else { return }
        comps.scheme = base.scheme == "http" ? "ws" : "wss"
        let task = urlSession.webSocketTask(with: comps.url!)
        socket = task
        frameQueue.async { self.ackSeen = false; self.unacked = [:] }  // the program at the other end may be an older one
        task.resume()
        // connected as soon as the computer answers a ping: it sends nothing of its own until pictures arrive,
        // and pictures are only sent once connected
        task.sendPing { [weak self] error in
            guard error == nil, let self = self else { return }
            DispatchQueue.main.async {
                guard self.socket === task else { return }
                self.retry = 0
                self.connected = true
                self.status = self.recording ? "Felvétel…" : "Kapcsolódva a géphez"
            }
        }
        receive(task)
    }

    private func receive(_ task: URLSessionWebSocketTask) {
        task.receive { [weak self] result in
            guard let self = self, self.socket === task else { return }
            switch result {
            case .failure(let error):
                DispatchQueue.main.async {
                    guard self.socket === task else { return }
                    self.connected = false
                    self.status = "Nem érhető el: " + connectionProblem(error)
                    self.socket = nil
                    self.needsSearch = true  // the program may have restarted on other ports
                    self.retryLater(self.generation)
                }
            case .success(let message):
                self.retry = 0
                DispatchQueue.main.async { if !self.connected { self.connected = true; self.status = self.recording ? "Felvétel…" : "Kapcsolódva a géphez" } }
                if case .string(let text) = message { self.handle(text) }
                self.receive(task)
            }
        }
    }

    private func handle(_ text: String) {
        guard let data = text.data(using: .utf8), let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
        if let n = obj["ack"] as? Int {
            gotAck(UInt32(truncatingIfNeeded: n))
        } else if let q = obj["quality"] as? [String: Any] {
            let checks = (q["checks"] as? [[String: Any]] ?? []).filter { ($0["state"] as? String) != "ok" && ($0["key"] as? String) != "fps" }
            let texts = checks.compactMap { $0["text"] as? String }
            DispatchQueue.main.async {
                self.quality = texts.isEmpty ? "Kép rendben" : texts.joined(separator: " · ")
                self.qualityBad = !texts.isEmpty
            }
            if recording {
                writerQueue.async {
                    self.qN += 1
                    for t in texts { let k = t.components(separatedBy: " (")[0]; self.qCounts[k, default: 0] += 1 }
                }
            }
        } else if let cmd = obj["cmd"] as? String {
            var meta: [String: String] = [:]
            for (k, v) in obj { if let s = v as? String { meta[k] = s } }
            if cmd == "start" { startRecording(meta) } else if cmd == "stop" { stopRecording() }
        }
    }

    func saveReference() {
        socket?.send(.string("reference")) { _ in }
        if let m = motion.deviceMotion {
            UserDefaults.standard.set([m.attitude.pitch, m.attitude.roll], forKey: "tiltRef")
            hint = "Mentve: kép és dőlésszög. Ha elmozdul, jelzi."
        } else { hint = "Mentve: kép" }
    }

    // MARK: - tilt

    private func startMotion() {
        guard motion.isDeviceMotionAvailable else { return }
        motion.deviceMotionUpdateInterval = 0.2
        motion.startDeviceMotionUpdates(to: .main) { [weak self] m, _ in
            guard let self = self, let m = m else { return }
            let pitch = m.attitude.pitch * 180 / .pi, roll = m.attitude.roll * 180 / .pi
            if let ref = UserDefaults.standard.array(forKey: "tiltRef") as? [Double], ref.count == 2 {
                let dp = pitch - ref[0] * 180 / .pi, dr = roll - ref[1] * 180 / .pi
                self.tilt = String(format: "Δ %.1f° / %.1f°", dp, dr)
                self.tiltOff = abs(dp) > 1.5 || abs(dr) > 1.5
            } else {
                self.tilt = String(format: "%.0f° / %.0f°", pitch, roll)
                self.tiltOff = false
            }
        }
    }

    // MARK: - QR code of the computer

    func beginScan() { scanning = true }
}

// MARK: - frames: live picture and recording

extension CameraController: AVCaptureVideoDataOutputSampleBufferDelegate, AVCaptureAudioDataOutputSampleBufferDelegate {
    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        if output === videoOut {
            writeVideo(sampleBuffer)
            sendPreview(sampleBuffer)
        } else {
            writeAudio(sampleBuffer)
        }
    }

    private func sendPreview(_ sb: CMSampleBuffer) {
        let now = CACurrentMediaTime()
        let level = max(previewLevel, recordingNow ? 1 : 0)
        let spec = previewLevels[level]
        unacked = unacked.filter { now - $0.value < 3 }  // a lost answer must not stop the picture for good
        let busy = ackSeen ? unacked.count >= 1 : sendsOut >= 2
        guard let socket = socket, connected, inflight < 2, !busy, now - lastSent >= spec.interval,
              let pb = CMSampleBufferGetImageBuffer(sb) else { return }
        lastSent = now
        inflight += 1
        let my = seq
        seq &+= 1
        let scale = spec.width / Double(max(CVPixelBufferGetWidth(pb), CVPixelBufferGetHeight(pb)))  // same size upright
        let image = CIImage(cvPixelBuffer: pb).transformed(by: CGAffineTransform(scaleX: scale, y: scale))
        DispatchQueue.global(qos: .userInitiated).async {
            let jpeg = self.ci.jpegRepresentation(of: image, colorSpace: CGColorSpaceCreateDeviceRGB(),
                                                  options: [kCGImageDestinationLossyCompressionQuality as CIImageRepresentationOption: spec.quality])
            self.frameQueue.async {
                self.inflight -= 1
                guard let jpeg = jpeg else { return }
                var out = Data()
                var be = my.bigEndian
                withUnsafeBytes(of: &be) { out.append(contentsOf: $0) }
                out.append(jpeg)
                self.sendsOut += 1
                let t0 = CACurrentMediaTime()
                self.unacked[my] = t0
                socket.send(.data(out)) { error in
                    self.frameQueue.async {
                        self.sendsOut = max(0, self.sendsOut - 1)
                        let took = CACurrentMediaTime() - t0
                        if self.ackSeen {
                            if error != nil { self.unacked[my] = nil }
                        } else if error != nil || took > 0.4 {
                            self.judge(slow: true)
                        } else if took < 0.1 {
                            self.judge(slow: false)
                        }
                    }
                }
            }
        }
    }

    /// Smaller and rarer pictures on a slow link, bigger again on a fast one (call on frameQueue).
    private func judge(slow: Bool) {
        if slow {
            fastSends = 0
            slowSends += 1
            if slowSends >= 2 { previewLevel = min(previewLevels.count - 1, previewLevel + 1); slowSends = 0 }
        } else {
            slowSends = 0
            fastSends += 1
            if fastSends >= 40 { previewLevel = max(0, previewLevel - 1); fastSends = 0 }
        }
    }

    private func gotAck(_ n: UInt32) {
        frameQueue.async {
            self.ackSeen = true
            guard let t0 = self.unacked.removeValue(forKey: n) else { return }
            let rtt = CACurrentMediaTime() - t0
            if rtt > 0.35 { self.judge(slow: true) } else if rtt < 0.12 { self.judge(slow: false) }
        }
    }

    // ---- recording

    private func startRecording(_ meta: [String: String]) {
        writerQueue.async {
            if self.recording { self.finishWriter() }
            self.pending = meta
            self.frameQueue.async { self.recordingNow = true }
            self.qCounts = [:]; self.qN = 0
            let test = meta["test"] ?? ""
            self.wantAudio = self.hasAudioInput && (self.audioMode == "on" || (self.audioMode == "auto" && test == "hotpad"))
            guard let base = self.baseURL else { return }
            var stem = (meta["file"] ?? "felvetel").replacingOccurrences(of: #"\.[^.]+$"#, with: "", options: .regularExpression)
            stem = stem.replacingOccurrences(of: #"[^A-Za-z0-9_.-]"#, with: "_", options: .regularExpression)
            let report: @Sendable (String, Bool) -> Void = { text, done in
                DispatchQueue.main.async {
                    self.upload = text + (done ? self.recap() : "")
                    if done && text.hasPrefix("Mentve") { self.status = "Kapcsolódva a géphez" }
                }
            }
            let progress: @Sendable (UploadState) -> Void = { st in DispatchQueue.main.async { self.uploadState = st } }
            self.job = UploadJob(base: base, session: self.urlSession, name: "\(stem).mp4", meta: meta, report: report, progress: progress)
            DispatchQueue.main.async {
                self.recording = true
                self.status = "Felvétel: \(meta["animal"] ?? "")" + (self.wantAudio ? " 🎙" : "")
                if test == "hotpad" && !self.wantAudio { self.upload = "Hang kikapcsolva: a csippanás nem mérhető" }
            }
        }
    }

    private func recap() -> String {
        guard qN > 0 else { return "" }
        let parts = qCounts.filter { Double($0.value) / Double(qN) > 0.1 }.map { "\($0.key) \(Int(100 * Double($0.value) / Double(qN)))%" }
        return parts.isEmpty ? " · Kép rendben" : " · Figyelem: " + parts.joined(separator: ", ")
    }

    private func makeWriter(firstPTS: CMTime, width: Int, height: Int) {
        let w = AVAssetWriter(contentType: UTType(AVFileType.mp4.rawValue)!)
        w.outputFileTypeProfile = .mpeg4AppleHLS  // fragmented MP4 in one-second segments: the pieces we upload
        w.preferredOutputSegmentInterval = CMTime(seconds: 1, preferredTimescale: 1)
        w.initialSegmentStartTime = firstPTS
        w.delegate = self
        let v = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: width, AVVideoHeightKey: height,
            AVVideoCompressionPropertiesKey: [AVVideoAverageBitRateKey: 12_000_000, AVVideoExpectedSourceFrameRateKey: fps,
                                              AVVideoProfileLevelKey: AVVideoProfileLevelH264HighAutoLevel],
        ])
        v.expectsMediaDataInRealTime = true
        w.add(v)
        if wantAudio {
            let a = AVAssetWriterInput(mediaType: .audio, outputSettings: [
                AVFormatIDKey: kAudioFormatMPEG4AAC, AVNumberOfChannelsKey: 1, AVSampleRateKey: 44100, AVEncoderBitRateKey: 128_000,
            ])
            a.expectsMediaDataInRealTime = true
            w.add(a)
            audioInput = a
        } else { audioInput = nil }
        guard w.startWriting() else { return }
        w.startSession(atSourceTime: firstPTS)
        writer = w
        videoInput = v
        sessionStarted = true
    }

    private func writeVideo(_ sb: CMSampleBuffer) {
        guard pending != nil || writer != nil else { return }
        writerQueue.async {
            if self.writer == nil, self.pending != nil, let pb = CMSampleBufferGetImageBuffer(sb) {
                self.makeWriter(firstPTS: CMSampleBufferGetPresentationTimeStamp(sb), width: CVPixelBufferGetWidth(pb), height: CVPixelBufferGetHeight(pb))
            }
            if let v = self.videoInput, v.isReadyForMoreMediaData, self.writer?.status == .writing { v.append(sb) }
        }
    }

    private func writeAudio(_ sb: CMSampleBuffer) {
        guard writer != nil else { return }
        writerQueue.async {
            if self.sessionStarted, let a = self.audioInput, a.isReadyForMoreMediaData, self.writer?.status == .writing { a.append(sb) }
        }
    }

    private func stopRecording() {
        writerQueue.async { self.finishWriter() }
    }

    private func finishWriter() {
        guard let w = writer else { pending = nil; frameQueue.async { self.recordingNow = false }; return }
        videoInput?.markAsFinished()
        audioInput?.markAsFinished()
        let job = self.job
        w.finishWriting {
            self.writerQueue.async {
                if let job = job { Task { await job.finish() } }
            }
        }
        writer = nil; videoInput = nil; audioInput = nil; pending = nil; sessionStarted = false
        frameQueue.async { self.recordingNow = false }
        DispatchQueue.main.async {
            self.recording = false
            self.status = "Kapcsolódva a géphez"
            self.applyCaptureOrientation(self.deviceOrientation)  // turned during the recording: take the new direction now
        }
    }
}

extension CameraController: AVAssetWriterDelegate {
    func assetWriter(_ writer: AVAssetWriter, didOutputSegmentData segmentData: Data, segmentType: AVAssetSegmentType) {
        guard let job = job else { return }
        Task { await job.add(segmentData) }  // the initial segment comes first, then one piece per second
    }
}

extension CameraController: AVCaptureMetadataOutputObjectsDelegate {
    func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput objects: [AVMetadataObject], from connection: AVCaptureConnection) {
        guard scanning, let code = objects.compactMap({ $0 as? AVMetadataMachineReadableCodeObject }).first?.stringValue,
              let url = URL(string: code), url.host != nil else { return }
        scanning = false
        setAddress(code)  // the whole link: address and pairing token
    }
}
