import SwiftUI

struct OvRecording: Decodable, Identifiable {
    let name: String
    let animal: String
    let test: String
    let session: String
    let status: String
    let size_mb: Double
    let time: String
    let problems: [String]
    let audio: Bool?
    let checked: Bool
    var id: String { name }
}

struct OvJob: Decodable, Identifiable {
    let id: Int
    let kind: String
    let state: String
    let message: String
    let videos: Int
    let elapsed_s: Int
}

struct OvEntry: Decodable, Identifiable {
    let date: String
    let animal: String
    let quantity: String
    let value: String
    let unit: String
    let by: String
    var id: String { "\(date)|\(animal)|\(quantity)|\(value)" }
}

struct OvRecorder: Decodable {
    struct Current: Decodable {
        let animal: String
        let test: String
        let session: String
        let seconds: Double
    }
    let state: String
    let message: String
    let recording: Current?
}

struct Overview: Decodable {
    struct Project: Decodable { let name: String; let code: String }
    struct Phone: Decodable { let connected: Bool; let fps: Double }
    let project: Project
    let recorder: OvRecorder
    let phone: Phone
    let recordings: [OvRecording]
    let jobs: [OvJob]
    let journal: [OvEntry]
}

/// Everything in one place: the state of the connection and the recording, the recent recordings with their check, the
/// analyses and the latest Journal entries, all read from the computer (`/api/phone/overview`).
@MainActor
final class OverviewModel: ObservableObject {
    @Published var data: Overview?
    @Published var error = ""

    func load(_ cam: CameraController) async {
        guard let base = cam.baseURL else { error = "Nincs megadva a gép címe (Kamera fül)."; return }
        var req = URLRequest(url: base.appendingPathComponent("api/phone/overview"))
        req.timeoutInterval = 8
        do {
            let (d, resp) = try await cam.urlSession.data(for: req)
            let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
            if code == 409 { data = nil; error = "A programban nincs megnyitva projekt."; return }
            if code == 404 { data = nil; error = "A számítógépen régebbi a program: frissítsd az áttekintéshez."; return }
            guard (200..<300).contains(code) else { error = "A gép hibát jelzett (HTTP \(code))"; return }
            data = try JSONDecoder().decode(Overview.self, from: d)
            error = ""
        } catch let failure { error = "Nem érhető el a gép: \(connectionProblem(failure))" }
    }
}

struct OverviewView: View {
    @EnvironmentObject var cam: CameraController
    @Environment(\.dynamicTypeSize) private var typeSize
    @StateObject private var model = OverviewModel()

    var body: some View {
        NavigationView {
            List {
                Section(header: Text("Állapot")) {
                    row("Kapcsolat", cam.connected ? "Kapcsolódva" : "Nincs kapcsolat", ok: cam.connected)
                    if cam.recording { row("Felvétel", cam.status, ok: true) }
                    if !cam.quality.isEmpty { row("Kép", cam.quality, ok: !cam.qualityBad) }
                    if let u = cam.uploadState { UploadCard(state: u).listRowBackground(Color.black) }
                    else if !cam.upload.isEmpty { row("Feltöltés", cam.upload, ok: true) }
                    if let d = model.data {
                        row("Projekt", "\(d.project.name) (\(d.project.code))", ok: true)
                        row("A gép kamerája", d.recorder.state == "off" ? "nincs bekapcsolva" : d.recorder.message, ok: d.recorder.state != "off")
                        if let r = d.recorder.recording {
                            row("A gépen fut", "\(r.animal) · \(r.test) · \(r.session) · \(Int(r.seconds)) s", ok: true)
                        }
                    }
                    if !model.error.isEmpty { Text(model.error).foregroundColor(.orange).font(.footnote) }
                }
                if let d = model.data {
                    Section(header: Text("Felvételek")) {
                        if d.recordings.isEmpty { Text("Még nincs felvétel.").foregroundColor(.secondary) }
                        ForEach(d.recordings) { r in
                            VStack(alignment: .leading, spacing: 2) {
                                HStack {
                                    Text(r.animal.isEmpty ? r.name : r.animal).font(.headline)
                                    Text("\(r.test) · \(r.session)").foregroundColor(.secondary)
                                    Spacer()
                                    Text(r.status.isEmpty ? "új" : r.status).font(.caption).padding(.horizontal, 6).padding(.vertical, 2)
                                        .background(Color.secondary.opacity(0.25)).cornerRadius(6)
                                }
                                Text("\(r.time.replacingOccurrences(of: "T", with: " ")) · \(String(format: "%.0f", r.size_mb)) MB" + (r.audio == true ? " · hanggal" : ""))
                                    .font(.caption).foregroundColor(.secondary)
                                ForEach(r.problems, id: \.self) { Text("⚠ \($0)").font(.caption).foregroundColor(.orange) }
                                if r.checked && r.problems.isEmpty { Text("✓ Ellenőrizve, rendben").font(.caption).foregroundColor(.green) }
                            }
                        }
                    }
                    if !d.jobs.isEmpty {
                        Section(header: Text("Elemzések")) {
                            ForEach(d.jobs) { j in
                                VStack(alignment: .leading, spacing: 2) {
                                    HStack { Text("#\(j.id) \(j.kind)").font(.headline); Spacer(); Text(j.state).foregroundColor(j.state == "hiba" ? .red : .secondary) }
                                    Text("\(j.videos) videó · \(j.elapsed_s) s").font(.caption).foregroundColor(.secondary)
                                    if !j.message.isEmpty { Text(j.message).font(.caption).foregroundColor(.secondary).lineLimit(2) }
                                }
                            }
                        }
                    }
                    Section(header: Text("Utolsó naplóbejegyzések")) {
                        if d.journal.isEmpty { Text("Még nincs bejegyzés.").foregroundColor(.secondary) }
                        ForEach(d.journal) { e in
                            HStack {
                                Text(e.animal).font(.headline)
                                Text("\(e.quantity): \(e.value.replacingOccurrences(of: ".", with: ","))\(e.unit.isEmpty ? "" : " " + e.unit)")
                                Spacer()
                                Text(e.date).font(.caption).foregroundColor(.secondary)
                            }
                        }
                    }
                }
            }
            .navigationTitle("Áttekintés")
            .navigationBarTitleDisplayMode(typeSize.isAccessibilitySize ? .inline : .automatic)
            .refreshable { await model.load(cam) }
        }
        .navigationViewStyle(.stack)
        .task {  // refreshed every few seconds while this tab is shown
            while !Task.isCancelled {
                await model.load(cam)
                try? await Task.sleep(nanoseconds: 4_000_000_000)
            }
        }
    }

    private func row(_ title: String, _ value: String, ok: Bool) -> some View {
        // with very large text the value goes under the name instead of squeezing it into single letters
        let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2)) : AnyLayout(HStackLayout())
        return layout {
            HStack {
                Circle().fill(ok ? Color.green : Color.orange).frame(width: 10, height: 10)
                Text(title)
                if !typeSize.isAccessibilitySize { Spacer() }
            }
            Text(value).foregroundColor(.secondary).multilineTextAlignment(typeSize.isAccessibilitySize ? .leading : .trailing)
                .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
        }
    }
}
