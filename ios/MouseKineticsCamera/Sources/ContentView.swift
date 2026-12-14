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

struct RoundButton: View {
    let icon: String
    let label: String
    var active = false
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            VStack(spacing: 4) {
                Image(systemName: icon).font(.title2).frame(width: 56, height: 56)
                    .background(active ? Color.accentColor : Color.white.opacity(0.18)).clipShape(Circle())
                Text(label).font(.caption2)
            }
        }
        .buttonStyle(.plain)
    }
}

struct CameraView: View {
    @EnvironmentObject var cam: CameraController
    @State private var showSettings = false

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()
            PreviewView(session: cam.session, orientation: cam.previewOrientation).ignoresSafeArea()
            if cam.showGrid { GridLines().stroke(Color.white.opacity(0.55), lineWidth: 1).ignoresSafeArea().allowsHitTesting(false) }
            VStack(spacing: 6) {
                HStack(spacing: 10) {
                    Circle().fill(cam.recording ? Color.red : (cam.connected ? Color.green : Color.gray)).frame(width: 12, height: 12)
                    Text(cam.status).font(.callout).lineLimit(3)
                    Spacer()
                    Text(cam.tilt).monospacedDigit().foregroundColor(cam.tiltOff ? Color(red: 1, green: 0.7, blue: 0.7) : .white)
                }
                .padding(10).background(Color.black.opacity(0.55))
                if !cam.quality.isEmpty && (cam.qualityBad || cam.recording) {
                    Text(cam.quality).font(.callout).frame(maxWidth: .infinity).padding(6)
                        .background(cam.qualityBad ? Color.orange.opacity(0.8) : Color.black.opacity(0.4))
                }
                if !cam.connected && !cam.recording {
                    VStack(spacing: 10) {
                        Text("Nincs kapcsolat a géppel").font(.headline)
                        Text("Olvasd be a gép Felvétel oldalán a Telefonkamera QR-kódját.").font(.callout).multilineTextAlignment(.center)
                        Button { cam.beginScan() } label: { Label("QR-kód beolvasása", systemImage: "qrcode.viewfinder") }.buttonStyle(.borderedProminent)
                        Button("Beállítások") { showSettings = true }.buttonStyle(.bordered)
                    }
                    .padding(16).background(Color.black.opacity(0.7)).cornerRadius(14).padding(.top, 20)
                }
                Spacer()
                HStack {
                    Text(cam.info)
                    Spacer()
                    Text(cam.upload).lineLimit(2).multilineTextAlignment(.trailing)
                }
                .font(.footnote).padding(10).background(Color.black.opacity(0.55))
                HStack(spacing: 18) {
                    RoundButton(icon: cam.locked ? "lock.fill" : "lock.open", label: cam.locked ? "Zárolva" : "Fókusz, fény", active: cam.locked) { cam.toggleLock() }
                    if cam.hasTorch { RoundButton(icon: cam.torchOn ? "flashlight.on.fill" : "flashlight.off.fill", label: "Lámpa", active: cam.torchOn) { cam.toggleTorch() } }
                    RoundButton(icon: "grid", label: "Rács", active: cam.showGrid) { cam.showGrid.toggle() }
                    RoundButton(icon: "scope", label: "Mentés") { cam.saveReference() }
                    RoundButton(icon: "gearshape.fill", label: "Beállítások") { showSettings = true }
                }
                .padding(.vertical, 8).frame(maxWidth: .infinity).background(Color.black.opacity(0.55))
            }
            if cam.scanning {
                VStack {
                    Spacer()
                    Text("Olvasd be a QR-kódot a gép Felvétel oldaláról").padding().background(Color.black.opacity(0.7)).cornerRadius(10)
                    Button("Mégse") { cam.scanning = false }.buttonStyle(.borderedProminent).padding(.bottom, 120)
                }
            }
        }
        .foregroundColor(.white)
        .onAppear { cam.start() }
        .sheet(isPresented: $showSettings) { SettingsView() }
    }
}

struct SettingsView: View {
    @EnvironmentObject var cam: CameraController
    @Environment(\.dismiss) private var dismiss
    @State private var typed = ""

    var body: some View {
        NavigationView {
            Form {
                Section(header: Text("Kapcsolat a géppel"), footer: Text("A gép címe a program Felvétel oldalán, a Telefonkamera QR-kódja alatt látszik. Ugyanazon a Wi-Fi-n vagy VPN-en kell lennie a telefonnak.")) {
                    TextField("a gép címe (IP:port)", text: $typed).textInputAutocapitalization(.never)
                        .autocorrectionDisabled().keyboardType(.URL).onSubmit { cam.setAddress(typed) }
                    Button { dismiss(); cam.beginScan() } label: { Label("QR-kód beolvasása", systemImage: "qrcode.viewfinder") }
                    Button("Kapcsolódás") { cam.setAddress(typed) }
                    Button("Kapcsolat tesztelése") { cam.setAddress(typed); cam.testConnection() }
                    Text(cam.status).font(.footnote).foregroundColor(cam.connected ? .green : .orange)
                }
                Section(header: Text("Videó")) {
                    Picker("Képsebesség", selection: $cam.fps) {
                        Text("30 fps").tag(30); Text("60 fps").tag(60); Text("120 fps").tag(120)
                    }.pickerStyle(.segmented)
                    Picker("Hang a videóban", selection: $cam.audioMode) {
                        Text("Csak hotpad").tag("auto"); Text("Mindig").tag("on"); Text("Soha").tag("off")
                    }.pickerStyle(.segmented)
                    Text("A hotpad-késleltetést a készülék csippanásából méri a program, ezért hotpadnál kell hang. A létránál nem kell.").font(.footnote).foregroundColor(.secondary)
                }
                Section(header: Text("Beállítás")) {
                    Text("A kamera gombjai: Fókusz, fény (zár), Lámpa, Rács, Mentés (a mostani kép és dőlésszög mentése, utána jelzi az elmozdulást).").font(.footnote).foregroundColor(.secondary)
                    if !cam.hint.isEmpty { Text(cam.hint).font(.footnote) }
                }
            }
            .navigationTitle("Beállítások")
            .toolbar { Button("Kész") { dismiss() } }
        }
        .onAppear { typed = cam.address }
    }
}

struct ContentView: View {
    var body: some View {
        TabView {
            OverviewView().tabItem { Label("Áttekintés", systemImage: "list.bullet.rectangle") }
            CameraView().tabItem { Label("Kamera", systemImage: "camera.fill") }
            JournalView().tabItem { Label("Napló", systemImage: "square.and.pencil") }
        }
    }
}
