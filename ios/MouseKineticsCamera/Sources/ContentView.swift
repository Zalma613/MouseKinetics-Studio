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

struct CameraView: View {
    @EnvironmentObject var cam: CameraController
    @State private var showSettings = false
    @State private var typed = ""

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()
            PreviewView(session: cam.session, orientation: cam.previewOrientation).ignoresSafeArea()
            if cam.showGrid { GridLines().stroke(Color.white.opacity(0.55), lineWidth: 1).ignoresSafeArea().allowsHitTesting(false) }
            VStack(spacing: 6) {
                HStack(spacing: 10) {
                    Circle().fill(cam.recording ? Color.red : (cam.connected ? Color.green : Color.gray)).frame(width: 12, height: 12)
                    Text(cam.status).font(.callout).lineLimit(4)
                    Spacer()
                    Text(cam.tilt).monospacedDigit().foregroundColor(cam.tiltOff ? Color(red: 1, green: 0.7, blue: 0.7) : .white)
                    Button { showSettings.toggle() } label: { Image(systemName: "gearshape.fill") }.buttonStyle(.bordered)
                }
                .padding(10).background(Color.black.opacity(0.55))
                if !cam.quality.isEmpty && (cam.qualityBad || cam.recording) {
                    Text(cam.quality).font(.callout).frame(maxWidth: .infinity).padding(6)
                        .background(cam.qualityBad ? Color.orange.opacity(0.8) : Color.black.opacity(0.4))
                }
                if showSettings { settings }
                Spacer()
                HStack {
                    Text(cam.info)
                    Spacer()
                    Text(cam.upload).lineLimit(2).multilineTextAlignment(.trailing)
                }
                .font(.footnote).padding(10).background(Color.black.opacity(0.55))
            }
            if cam.scanning {
                VStack {
                    Spacer()
                    Text("Olvasd be a QR-kódot a gép Felvétel oldaláról").padding().background(Color.black.opacity(0.7)).cornerRadius(10)
                    Button("Mégse") { cam.scanning = false }.buttonStyle(.borderedProminent).padding(.bottom, 40)
                }
            }
        }
        .foregroundColor(.white)
        .onAppear { cam.start(); typed = cam.address }
    }

    private var settings: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                TextField("a gép címe (IP:port)", text: $typed).textFieldStyle(.roundedBorder).textInputAutocapitalization(.never)
                    .autocorrectionDisabled().keyboardType(.URL).onSubmit { cam.setAddress(typed) }
                Button("Kapcsolódás") { cam.setAddress(typed) }.buttonStyle(.bordered)
                Button { cam.beginScan() } label: { Image(systemName: "qrcode.viewfinder") }.buttonStyle(.bordered)
            }
            Button("Kapcsolat tesztelése") { cam.setAddress(typed); cam.testConnection() }.buttonStyle(.bordered)
            HStack {
                Picker("Képsebesség", selection: $cam.fps) {
                    Text("30 fps").tag(30); Text("60 fps").tag(60); Text("120 fps").tag(120)
                }.pickerStyle(.segmented)
                Picker("Hang a videóban", selection: $cam.audioMode) {
                    Text("Csak hotpad").tag("auto"); Text("Mindig").tag("on"); Text("Soha").tag("off")
                }.pickerStyle(.segmented)
            }
            HStack {
                Button(cam.locked ? "Zár feloldása" : "Fókusz, fény rögzítése") { cam.toggleLock() }.buttonStyle(.bordered)
                if cam.hasTorch { Button(cam.torchOn ? "Lámpa ki" : "Lámpa") { cam.toggleTorch() }.buttonStyle(.bordered) }
                Button("Beállítás mentése") { cam.saveReference() }.buttonStyle(.bordered)
                Toggle("Rács", isOn: $cam.showGrid).labelsHidden()
                Text("Rács")
            }
            Text("Hang a videóban: a hotpad-késleltetést a készülék csippanásából méri a program, ezért hotpadnál kell hang. A létránál nem kell.").font(.caption2).opacity(0.7)
            if !cam.hint.isEmpty { Text(cam.hint).font(.footnote).opacity(0.85) }
        }
        .padding(10).background(Color.black.opacity(0.6))
    }
}

struct ContentView: View {
    var body: some View {
        TabView {
            CameraView().tabItem { Label("Kamera", systemImage: "camera.fill") }
            JournalView().tabItem { Label("Napló", systemImage: "square.and.pencil") }
        }
    }
}
