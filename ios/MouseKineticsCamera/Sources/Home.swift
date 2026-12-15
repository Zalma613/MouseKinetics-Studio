import SwiftUI

/// Selected tab, so the home screen can open the camera with a profile.
final class Navigation: ObservableObject {
    enum Tab: Hashable { case home, overview, camera, journal }
    @Published var tab: Tab = .home
}

/// The first screen: how the connection is, what to record, what happened lately. The camera opens only on request.
struct HomeView: View {
    @EnvironmentObject var cam: CameraController
    @EnvironmentObject var profiles: ProfileStore
    @EnvironmentObject var nav: Navigation
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var showProfiles = false

    var body: some View {
        NavigationView {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    connectionCard
                    Text("Felvétel indítása sablonnal").font(.headline)
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: typeSize.isAccessibilitySize ? 280 : 150), spacing: 12)], spacing: 12) {
                        ForEach(profiles.profiles) { p in
                            Button { tapFeedback(); start(p) } label: { profileCard(p) }.buttonStyle(PressStyle())
                        }
                    }
                    Button { nav.tab = .camera } label: { Label("Csak a kamera, sablon nélkül", systemImage: "camera") }
                        .buttonStyle(.bordered)
                    if let u = cam.uploadState { UploadCard(state: u) }
                    Text("Tovább").font(.headline).padding(.top, 4)
                    VStack(spacing: 8) {
                        linkRow("Áttekintés: felvételek, elemzések", "list.bullet.rectangle", .overview)
                        linkRow("Napló: mért értékek felírása", "square.and.pencil", .journal)
                    }
                }
                .padding(16)
            }
            .navigationTitle("MouseKinetics Studio")
            .navigationBarTitleDisplayMode(typeSize.isAccessibilitySize ? .inline : .automatic)
            .toolbar { Button { showProfiles = true } label: { Label("Felvételi sablonok", systemImage: "slider.horizontal.3") } }
            .sheet(isPresented: $showProfiles) { ProfilesView() }
        }
        .navigationViewStyle(.stack)
    }

    private func start(_ p: RecordingProfile) {
        profiles.activeID = p.id
        cam.apply(p)
        nav.tab = .camera
    }

    private var connectionCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 10) {
                Circle().fill(cam.connected ? Color.green : Color.orange).frame(width: 12, height: 12)
                Text(cam.connected ? "Kapcsolódva a géphez" : "Nincs kapcsolat a géppel").font(.headline)
            }
            if cam.connected && cam.onCable {
                Label("Kábeles kapcsolat: gyors, közvetlen", systemImage: "cable.connector").font(.footnote).foregroundColor(.green)
            } else if cam.hotspot {
                Button { cam.useCable() } label: { Label("Kábeles kapcsolat keresése", systemImage: "cable.connector") }.buttonStyle(.bordered)
            }
            if !cam.connected {
                Text(cam.status).font(.footnote).foregroundColor(.secondary)
                (typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading)) : AnyLayout(HStackLayout())) {  // very large text: one under the other
                    Button { nav.tab = .camera; cam.beginScan() } label: { Label("QR-kód beolvasása", systemImage: "qrcode.viewfinder") }
                        .buttonStyle(.borderedProminent)
                    Button("Újra") { cam.reconnect() }.buttonStyle(.bordered)
                }
            }
        }
        .padding(14).frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.white.opacity(0.08)).cornerRadius(14)
    }

    private func profileCard(_ p: RecordingProfile) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Image(systemName: p.symbol).font(.title).frame(height: 34)  // the symbols differ in height, the cards should not
            Text(p.name).font(.headline)
            Text("\(p.lens.label) · \(p.fps) fps\(p.audio == "off" ? "" : " · hang")").font(.caption).opacity(0.8)
        }
        .frame(maxWidth: .infinity, alignment: .leading).padding(14)
        .background(profiles.activeID == p.id ? Color.accentColor.opacity(0.35) : Color.white.opacity(0.08)).cornerRadius(14)
        .animation(.easeInOut(duration: 0.2), value: profiles.activeID)
    }

    private func linkRow(_ text: String, _ icon: String, _ tab: Navigation.Tab) -> some View {
        Button { tapFeedback(); nav.tab = tab } label: {
            HStack { Image(systemName: icon).frame(width: 28); Text(text); Spacer(); Image(systemName: "chevron.right").opacity(0.5) }
                .padding(14).background(Color.white.opacity(0.08)).cornerRadius(12)
        }.buttonStyle(PressStyle())
    }
}

/// Profiles: rename, change, delete, new from the camera's current settings.
struct ProfilesView: View {
    @EnvironmentObject var cam: CameraController
    @Environment(\.dynamicTypeSize) private var typeSize
    @EnvironmentObject var profiles: ProfileStore
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationView {
            Form {
                Section(footer: Text("A sablon csak kamerabeállítást tárol (objektív, képsebesség, hang, rács). Állat- vagy kísérletadat nincs benne.")) {
                    ForEach($profiles.profiles) { $p in
                        VStack(alignment: .leading, spacing: 8) {
                            TextField("Név", text: $p.name).font(.headline)
                            Picker("Objektív", selection: $p.lens) {
                                ForEach(cam.lenses) { Text($0.label).tag($0) }
                            }.pickerStyle(.segmented)
                            Picker("Képsebesség", selection: $p.fps) {
                                Text("30").tag(30); Text("60").tag(60); Text("120").tag(120)
                            }.pickerStyle(.segmented)
                            Picker("Hang", selection: $p.audio) {
                                Text("Csak hotpad").tag("auto"); Text("Mindig").tag("on"); Text("Soha").tag("off")
                            }.pickerStyle(.segmented)
                            Toggle("Rács", isOn: $p.grid)
                        }.padding(.vertical, 4)
                    }
                    .onDelete { profiles.profiles.remove(atOffsets: $0) }
                }
                Section {
                    Button {
                        profiles.profiles.append(RecordingProfile(name: "Új sablon", test: "", lens: cam.lens, fps: cam.fps, audio: cam.audioMode, grid: cam.showGrid, symbol: "video"))
                    } label: { Label("Új sablon a kamera mostani beállításából", systemImage: "plus") }
                    Button("Alap sablonok visszaállítása", role: .destructive) { profiles.resetToStandard() }
                }
            }
            .navigationTitle("Felvételi sablonok")
            .navigationBarTitleDisplayMode(typeSize.isAccessibilitySize ? .inline : .automatic)
            .toolbar { Button("Kész") { dismiss() } }
        }
    }
}
