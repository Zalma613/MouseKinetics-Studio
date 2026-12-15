import AVFoundation
import SwiftUI

struct PreviewView: UIViewRepresentable {
    let session: AVCaptureSession
    let orientation: AVCaptureVideoOrientation

    func makeUIView(context: Context) -> PreviewLayerView {
        let v = PreviewLayerView()
        v.previewLayer.session = session
        v.previewLayer.videoGravity = .resizeAspect
        return v
    }

    func updateUIView(_ uiView: PreviewLayerView, context: Context) {
        if let c = uiView.previewLayer.connection, c.isVideoOrientationSupported { c.videoOrientation = orientation }
    }
}

final class PreviewLayerView: UIView {
    override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
    var previewLayer: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }
}

struct GridLines: Shape {
    func path(in rect: CGRect) -> Path {
        var p = Path()
        for i in 1..<3 {
            let x = rect.width * CGFloat(i) / 3, y = rect.height * CGFloat(i) / 3
            p.move(to: CGPoint(x: x, y: 0)); p.addLine(to: CGPoint(x: x, y: rect.height))
            p.move(to: CGPoint(x: 0, y: y)); p.addLine(to: CGPoint(x: rect.width, y: y))
        }
        let c = CGPoint(x: rect.midX, y: rect.midY), r = rect.width / 28
        p.move(to: CGPoint(x: c.x - r, y: c.y)); p.addLine(to: CGPoint(x: c.x + r, y: c.y))
        p.move(to: CGPoint(x: c.x, y: c.y - r)); p.addLine(to: CGPoint(x: c.x, y: c.y + r))
        return p
    }
}

/// "When is it uploaded?": the recording is sent in one-second pieces while it is filmed, and what is left after the
/// stop goes at once. The card shows how much has arrived on the computer and how much still waits on the phone.
struct UploadCard: View {
    let state: UploadState

    private func mb(_ b: Int64) -> String { String(format: "%.1f MB", Double(b) / 1_048_576).replacingOccurrences(of: ".", with: ",") }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Image(systemName: state.done ? "checkmark.circle.fill" : "icloud.and.arrow.up")
                    .foregroundColor(state.done ? .green : .white)
                Text(state.done ? "Mentve a gépen" : (state.recordingOpen ? "Feltöltés felvétel közben" : "Feltöltés a gépre")).font(.subheadline).bold()
                Spacer()
                if !state.done && !state.recordingOpen { Text("\(Int(state.fraction * 100))%").monospacedDigit() }
            }
            if !state.done {
                if !state.recordingOpen { ProgressView(value: state.fraction).animation(.linear(duration: 0.3), value: state.fraction) }  // while filming the end is not known: no bar
                Text("Elküldve: \(mb(state.sentBytes)) · vár a telefonon: \(mb(state.queuedBytes))").font(.caption)
            }
            Text(state.name).font(.caption2).opacity(0.7).lineLimit(1)
            if !state.problem.isEmpty { Text(state.problem).font(.caption).foregroundColor(.orange) }
        }
        .padding(10).foregroundColor(.white).background(Color.black.opacity(0.65)).cornerRadius(10)
    }
}

/// Pressed buttons shrink a little and give a light tap, so the phone answers every touch.
struct PressStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? 0.92 : 1)
            .opacity(configuration.isPressed ? 0.85 : 1)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
    }
}

func tapFeedback() { UIImpactFeedbackGenerator(style: .light).impactOccurred() }

struct RoundButton: View {
    let icon: String
    let label: String
    var active = false
    var size: CGFloat = 56
    let action: () -> Void

    var body: some View {
        Button { tapFeedback(); action() } label: {
            VStack(spacing: 3) {
                Image(systemName: icon).font(size < 50 ? .title3 : .title2).frame(width: size, height: size)
                    .background(active ? Color.accentColor : Color.white.opacity(0.18)).clipShape(Circle())
                    .animation(.easeInOut(duration: 0.2), value: active)
                Text(label).font(.caption2).lineLimit(1).minimumScaleFactor(0.7)
            }
            .frame(minWidth: size + 8)
        }
        .buttonStyle(PressStyle())
    }
}

/// The red dot pulses while filming.
struct StatusDot: View {
    let recording: Bool
    let connected: Bool
    @State private var pulse = false

    var body: some View {
        Circle().fill(recording ? Color.red : (connected ? Color.green : Color.gray)).frame(width: 12, height: 12)
            .scaleEffect(pulse ? 1.35 : 1)
            .onChange(of: recording) { on in
                if on { withAnimation(.easeInOut(duration: 0.7).repeatForever(autoreverses: true)) { pulse = true } }
                else { withAnimation(.easeOut(duration: 0.2)) { pulse = false } }  // replaces the endless animation
            }
    }
}

/// The camera screen. Upright, the information sits in bands above and below the picture; lying down the phone is
/// only about 390 points high, so the controls move to a column at the right and nothing is stacked on top of each other.
struct CameraView: View {
    @EnvironmentObject var cam: CameraController
    @State private var showSettings = false

    var body: some View {
        GeometryReader { geo in
            let wide = geo.size.width > geo.size.height
            ZStack {
                Color.black.ignoresSafeArea()
                PreviewView(session: cam.session, orientation: cam.previewOrientation).ignoresSafeArea()
                if cam.showGrid { GridLines().stroke(Color.white.opacity(0.55), lineWidth: 1).ignoresSafeArea().allowsHitTesting(false) }
                if wide { landscape } else { portrait }
                if cam.scanning {
                    VStack {
                        Spacer()
                        Text("Olvasd be a QR-kódot a gép Felvétel oldaláról").multilineTextAlignment(.center).padding().background(Color.black.opacity(0.7)).cornerRadius(10)
                        Button("Mégse") { cam.scanning = false }.buttonStyle(.borderedProminent).padding(.bottom, wide ? 20 : 120)
                    }
                    .transition(.opacity)
                }
            }
            .animation(.easeInOut(duration: 0.25), value: cam.scanning)
        }
        .foregroundColor(.white)
        .dynamicTypeSize(...DynamicTypeSize.xxxLarge)  // an overlay on a picture cannot grow without covering it
        .onAppear { cam.start() }
        .sheet(isPresented: $showSettings) { SettingsView() }
    }

    // ---- pieces

    private var statusBar: some View {
        HStack(spacing: 10) {
            StatusDot(recording: cam.recording, connected: cam.connected)
            Text(cam.connected || cam.recording ? cam.status : "Nincs kapcsolat").font(.callout).lineLimit(2).minimumScaleFactor(0.8).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            Text(cam.tilt).monospacedDigit().lineLimit(1).foregroundColor(cam.tiltOff ? Color(red: 1, green: 0.7, blue: 0.7) : .white)
        }
        .padding(10).background(Color.black.opacity(0.55))
    }

    @ViewBuilder private var qualityBar: some View {
        if cam.connected && !cam.quality.isEmpty && (cam.qualityBad || cam.recording) {  // a disconnected phone has no checks to show
            Text(cam.quality).font(.callout).lineLimit(2).minimumScaleFactor(0.8).multilineTextAlignment(.center)
                .frame(maxWidth: .infinity).padding(6)
                .background(cam.qualityBad ? Color.orange.opacity(0.8) : Color.black.opacity(0.4))
                .transition(.opacity.combined(with: .move(edge: .top)))
        }
    }

    @ViewBuilder private func connectionCard(compact: Bool) -> some View {
        if !cam.connected && !cam.recording {
            VStack(spacing: compact ? 6 : 10) {
                Text("Nincs kapcsolat a géppel").font(.headline)
                if !cam.status.isEmpty { Text(cam.status).font(.footnote).multilineTextAlignment(.center).lineLimit(compact ? 3 : 5).fixedSize(horizontal: false, vertical: true).opacity(0.85) }
                if !compact {
                    Text("Olvasd be a gép Felvétel oldalán a Telefonkamera QR-kódját.").font(.callout).multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
                }
                HStack(spacing: 10) {
                    Button { cam.beginScan() } label: { Label("QR-kód", systemImage: "qrcode.viewfinder") }.buttonStyle(.borderedProminent)
                    Button("Beállítások") { showSettings = true }.buttonStyle(.bordered)
                }
            }
            .padding(compact ? 10 : 16).background(Color.black.opacity(0.7)).cornerRadius(14).padding(.top, compact ? 4 : 20)
            .transition(.scale(scale: 0.95).combined(with: .opacity))
        }
    }

    private var infoRow: some View {
        HStack(alignment: .top) {
            Text(cam.info).lineLimit(2)
            Spacer(minLength: 8)
            if cam.uploadState == nil { Text(cam.upload).lineLimit(2).multilineTextAlignment(.trailing) }
        }
        .font(.footnote).padding(10).background(Color.black.opacity(0.55))
    }

    @ViewBuilder private func lensChips(vertical: Bool) -> some View {
        if cam.lenses.count > 1 && !cam.recording {
            let chips = ForEach(cam.lenses) { l in
                Button { tapFeedback(); cam.setLens(l) } label: {
                    Text(l.label).font(.callout).bold().lineLimit(1).minimumScaleFactor(0.7)
                        .padding(.horizontal, 12).padding(.vertical, 7).frame(minWidth: vertical ? 64 : 0)
                        .background(cam.lens == l ? Color.accentColor : Color.white.opacity(0.18)).clipShape(Capsule())
                        .animation(.easeInOut(duration: 0.2), value: cam.lens)
                }.buttonStyle(PressStyle())
            }
            if vertical { VStack(spacing: 6) { chips } } else { HStack(spacing: 8) { chips }.padding(.vertical, 4) }
        }
    }

    @ViewBuilder private func controls(size: CGFloat) -> some View {
        RoundButton(icon: cam.locked ? "lock.fill" : "lock.open", label: cam.locked ? "Zárolva" : "Fókusz, fény", active: cam.locked, size: size) { cam.toggleLock() }
        if cam.hasTorch { RoundButton(icon: cam.torchOn ? "flashlight.on.fill" : "flashlight.off.fill", label: "Lámpa", active: cam.torchOn, size: size) { cam.toggleTorch() } }
        RoundButton(icon: "grid", label: "Rács", active: cam.showGrid, size: size) { cam.showGrid.toggle() }
        RoundButton(icon: "scope", label: "Mentés", size: size) { cam.saveReference() }
        RoundButton(icon: "gearshape.fill", label: "Beállítások", size: size) { showSettings = true }
    }

    // ---- upright

    private var portrait: some View {
        VStack(spacing: 6) {
            statusBar
            qualityBar
            connectionCard(compact: false)
            Spacer()
            if let u = cam.uploadState { UploadCard(state: u).padding(.horizontal, 10).transition(.move(edge: .bottom).combined(with: .opacity)) }
            infoRow
            lensChips(vertical: false)
            HStack(spacing: 14) { controls(size: 52) }
                .padding(.vertical, 8).frame(maxWidth: .infinity).background(Color.black.opacity(0.55))
        }
        .animation(.easeInOut(duration: 0.25), value: cam.connected)
        .animation(.easeInOut(duration: 0.25), value: cam.qualityBad)
        .animation(.easeInOut(duration: 0.25), value: cam.recording)
    }

    // ---- lying down: information on the left, controls in a column on the right

    private var landscape: some View {
        HStack(spacing: 0) {
            VStack(spacing: 6) {
                statusBar
                qualityBar
                connectionCard(compact: true)
                Spacer(minLength: 0)
                if let u = cam.uploadState { UploadCard(state: u).padding(.horizontal, 10).transition(.move(edge: .bottom).combined(with: .opacity)) }
                infoRow
            }
            ScrollView(.vertical, showsIndicators: false) {
                VStack(spacing: 8) {
                    lensChips(vertical: true)
                    controls(size: 44)
                }.padding(.vertical, 8).padding(.horizontal, 6)
            }
            .frame(width: 96).background(Color.black.opacity(0.55))
        }
        .animation(.easeInOut(duration: 0.25), value: cam.connected)
        .animation(.easeInOut(duration: 0.25), value: cam.qualityBad)
        .animation(.easeInOut(duration: 0.25), value: cam.recording)
    }
}

struct SettingsView: View {
    @EnvironmentObject var cam: CameraController
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.dismiss) private var dismiss
    @State private var typed = ""

    var body: some View {
        NavigationView {
            Form {
                Section(header: Text("Kapcsolat a géppel"), footer: Text("A gép címe a Felvétel oldalon van, a Telefonkamera QR-kódja alatt. A telefon legyen ugyanazon a Wi-Fi-n vagy VPN-en.")) {
                    TextField("a gép címe (IP:port)", text: $typed).textInputAutocapitalization(.never)
                        .autocorrectionDisabled().keyboardType(.URL).onSubmit { cam.setAddress(typed) }
                    Button { dismiss(); cam.beginScan() } label: { Label("QR-kód beolvasása", systemImage: "qrcode.viewfinder") }
                    Button("Kapcsolódás") { cam.setAddress(typed) }
                    Button("Kapcsolat tesztelése") { cam.setAddress(typed); cam.testConnection() }
                    if !cam.hint.isEmpty { Text(cam.hint).font(.footnote) }
                    Text(cam.status).font(.footnote).foregroundColor(cam.connected ? .green : .orange)
                }
                Section(header: Text("Kábeles kapcsolat (gyors)"), footer: Text("Így a kép közvetlenül, teljes képsebességgel megy, a telefon közben tölt, és nem számít a Wi-Fi vagy az egyetemi hálózat. 1. Telefon: Beállítások > Személyes hotspot be. 2. USB-kábel a Machez. 3. A Mac Hálózat beállításában az „iPhone USB" legyen csatlakozva. Az app magától átáll a kábelre, és kihúzáskor visszaáll.")) {
                    Button { cam.useCable() } label: { Label("Kábeles kapcsolat keresése", systemImage: "cable.connector") }
                    Text(cam.onCable ? "Most kábelen: \(cam.address)" : (cam.hotspot ? "A hotspot be van kapcsolva." : "A hotspot nincs bekapcsolva.")).font(.footnote).foregroundColor(.secondary)
                }
                Section(header: Text("Videó")) {
                    Picker("Képsebesség", selection: $cam.fps) {
                        Text("30 fps").tag(30); Text("60 fps").tag(60); Text("120 fps").tag(120)
                    }.pickerStyle(.segmented)
                    Picker("Hang a videóban", selection: $cam.audioMode) {
                        Text("Csak hotpad").tag("auto"); Text("Mindig").tag("on"); Text("Soha").tag("off")
                    }.pickerStyle(.segmented)
                    Text("Hotpadnál hang kell: a késleltetést a csippanásból méri a program.").font(.footnote).foregroundColor(.secondary)
                }
                Section(header: Text("Beállítás")) {
                    Text("Gombok: Fókusz, Fény (zár), Lámpa, Rács. A Mentés elmenti a mostani képet és dőlésszöget, utána jelzi az elmozdulást.").font(.footnote).foregroundColor(.secondary)
                }
            }
            .navigationTitle("Beállítások")
            .navigationBarTitleDisplayMode(typeSize.isAccessibilitySize ? .inline : .automatic)
            .toolbar { Button("Kész") { dismiss() } }
        }
        .onAppear { typed = cam.address }
    }
}

struct ContentView: View {
    @StateObject private var nav = Navigation()
    @StateObject private var profiles = ProfileStore()

    var body: some View {
        TabView(selection: $nav.tab) {
            HomeView().tabItem { Label("Kezdőlap", systemImage: "house.fill") }.tag(Navigation.Tab.home)
            OverviewView().tabItem { Label("Áttekintés", systemImage: "list.bullet.rectangle") }.tag(Navigation.Tab.overview)
            CameraView().tabItem { Label("Kamera", systemImage: "camera.fill") }.tag(Navigation.Tab.camera)
            JournalView().tabItem { Label("Napló", systemImage: "square.and.pencil") }.tag(Navigation.Tab.journal)
        }
        .environmentObject(nav)
        .environmentObject(profiles)
    }
}
