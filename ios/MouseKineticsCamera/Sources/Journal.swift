import SwiftUI

struct JQuantity: Decodable, Identifiable {
    let key: String
    let name: String
    let unit: String
    let min: Double?
    let max: Double?
    let change_pct: Double?
    var id: String { key }
}

struct JAnimal: Decodable, Identifiable {
    let id: String
    let group: String
}

struct JState: Decodable {
    let quantities: [JQuantity]
    let animals: [JAnimal]
}

struct JPrev: Decodable {
    let date: String
    let value: Double
}

struct JDay: Decodable {
    let date: String
    let previous: [String: [String: JPrev]]
    let inactive: [String: String]
}

struct JParse: Decodable {
    let animal: String?
    let values: [String: Double]
    let problems: [String]
}

/// The program's Journal (body weight and other measures) entered from the phone: the same endpoints as the Journal page.
@MainActor
final class JournalModel: ObservableObject {
    @Published var quantities: [JQuantity] = []
    @Published var animals: [JAnimal] = []
    @Published var day: JDay?
    @Published var animal = ""
    @Published var fields: [String: String] = [:]
    @Published var say = ""
    @Published var recorder = UserDefaults.standard.string(forKey: "recorder") ?? ""
    @Published var status = ""
    @Published var statusBad = false
    @Published var recent: [String] = []
    @Published var date = JournalModel.today()

    static func today() -> String {
        let f = DateFormatter()
        f.calendar = Calendar(identifier: .gregorian)
        f.dateFormat = "yyyy-MM-dd"
        return f.string(from: Date())
    }

    private func request(_ cam: CameraController, _ path: String, method: String = "GET", body: [String: Any]? = nil, query: [URLQueryItem] = []) async throws -> Data {
        guard let base = cam.baseURL, var comps = URLComponents(url: base.appendingPathComponent(path), resolvingAgainstBaseURL: false) else {
            throw NSError(domain: "j", code: 0, userInfo: [NSLocalizedDescriptionKey: "Nincs kapcsolat a géppel"])
        }
        if !query.isEmpty { comps.queryItems = query }
        var req = URLRequest(url: comps.url!)
        req.httpMethod = method
        req.timeoutInterval = 15
        if let body = body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let (data, resp) = try await cam.urlSession.data(for: req)
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(code) else {
            let detail = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["detail"] as? String
            throw NSError(domain: "j", code: code, userInfo: [NSLocalizedDescriptionKey: detail ?? "Hiba (HTTP \(code))"])
        }
        return data
    }

    func load(_ cam: CameraController) async {
        do {
            let s = try JSONDecoder().decode(JState.self, from: try await request(cam, "api/journal"))
            quantities = s.quantities
            animals = s.animals
            date = JournalModel.today()
            day = try JSONDecoder().decode(JDay.self, from: try await request(cam, "api/journal/day", query: [URLQueryItem(name: "date", value: date)]))
            setStatus(quantities.isEmpty ? "A Naplóban még nincs mennyiség (a programban add meg)." : "", bad: quantities.isEmpty)
        } catch { setStatus(error.localizedDescription, bad: true) }
    }

    func parse(_ cam: CameraController) async {
        let text = say.trimmingCharacters(in: .whitespaces)
        guard !text.isEmpty else { return }
        do {
            let r = try JSONDecoder().decode(JParse.self, from: try await request(cam, "api/journal/parse", method: "POST", body: ["text": text]))
            if let a = r.animal { animal = a }
            for (k, v) in r.values { fields[k] = format(v) }
            let known = !animal.isEmpty
            let problems = r.problems.filter { !(known && r.animal == nil && $0.hasPrefix("Melyik állat")) }
            setStatus(problems.isEmpty ? "Értettem, ellenőrizd az űrlapot." : problems.joined(separator: " · "), bad: !problems.isEmpty)
        } catch { setStatus(error.localizedDescription, bad: true) }
    }

    func save(_ cam: CameraController) async {
        guard !animal.isEmpty else { setStatus("Válaszd ki az állatot.", bad: true); return }
        var cells: [String: String] = [:]
        for q in quantities {
            let t = (fields[q.key] ?? "").trimmingCharacters(in: .whitespaces)
            if t.isEmpty { continue }
            if number(t) == nil { setStatus("Nem szám: \(t)", bad: true); return }
            cells[q.key] = t
        }
        guard !cells.isEmpty else { setStatus("Még nincs mért érték.", bad: true); return }
        UserDefaults.standard.set(recorder, forKey: "recorder")
        do {
            _ = try await request(cam, "api/journal/day", method: "PUT", body: ["date": date, "values": [animal: cells], "recorder": recorder])
            let said = quantities.filter { cells[$0.key] != nil }.map { "\($0.name) \(cells[$0.key]!)\($0.unit.isEmpty ? "" : " " + $0.unit)" }.joined(separator: ", ")
            recent.insert("\(animal): \(said)", at: 0)
            recent = Array(recent.prefix(5))
            setStatus("Mentve: \(animal)", bad: false)
            animal = ""; fields = [:]; say = ""
            day = try? JSONDecoder().decode(JDay.self, from: try await request(cam, "api/journal/day", query: [URLQueryItem(name: "date", value: date)]))
        } catch { setStatus(error.localizedDescription, bad: true) }
    }

    private func setStatus(_ text: String, bad: Bool) { status = text; statusBad = bad }

    func number(_ s: String) -> Double? { Double(s.replacingOccurrences(of: ",", with: ".").replacingOccurrences(of: " ", with: "")) }

    /// Decimal comma, without the ".0" of whole numbers (only at the end: 10.05 must stay 10,05).
    func format(_ v: Double) -> String {
        let s = String(v)
        return (s.hasSuffix(".0") ? String(s.dropLast(2)) : s).replacingOccurrences(of: ".", with: ",")
    }

    /// Previous value and warnings, like the Journal page.
    func note(_ q: JQuantity) -> String {
        var parts: [String] = []
        let prev = day?.previous[animal]?[q.key]
        if let p = prev { parts.append("előző: \(format(p.value)) (\(p.date))") }
        if let v = number(fields[q.key] ?? "") {
            if let lo = q.min, v < lo { parts.append("a normál tartomány alatt") }
            if let hi = q.max, v > hi { parts.append("a normál tartomány fölött") }
            if let p = prev, let pct = q.change_pct, p.value != 0, abs(v - p.value) / abs(p.value) * 100 > pct {
                parts.append(String(format: "%+.0f%% az előzőhöz képest", (v - p.value) / abs(p.value) * 100))
            }
        }
        return parts.joined(separator: " · ")
    }
}

func hideKeyboard() {
    UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
}

struct JournalView: View {
    @EnvironmentObject var cam: CameraController
    @Environment(\.dynamicTypeSize) private var typeSize
    @StateObject private var model = JournalModel()
    @State private var keyboardUp = false

    var body: some View {
        NavigationView {
            Form {
                Section(header: Text("Mérési nap: \(model.date)")) {
                    TextField("Diktálás: „13-as állat, 14,34 érték, 20 tömeg”", text: $model.say)
                        .submitLabel(.done)
                        .onSubmit { hideKeyboard(); Task { await model.parse(cam) } }
                    Button("Értelmezés") { hideKeyboard(); Task { await model.parse(cam) } }
                    if !model.status.isEmpty {
                        Text(model.status).foregroundColor(model.statusBad ? .orange : .green).font(.footnote)
                    }
                }
                Section(header: Text("Állat")) {
                    Picker("Állat", selection: $model.animal) {
                        Text("Válassz…").tag("")
                        ForEach(model.animals) { a in Text(a.group.isEmpty ? a.id : "\(a.id) · \(a.group)").tag(a.id) }
                    }
                    if let gone = model.day?.inactive[model.animal] { Text(gone).font(.footnote).foregroundColor(.orange) }
                }
                Section(header: Text("Értékek")) {
                    ForEach(model.quantities) { q in
                        VStack(alignment: .leading, spacing: 2) {
                            let big = typeSize.isAccessibilitySize  // the name above the field, the field as wide as the row
                            (big ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4)) : AnyLayout(HStackLayout())) {
                                Text(q.unit.isEmpty ? q.name : "\(q.name) (\(q.unit))")
                                if !big { Spacer() }
                                TextField("", text: Binding(get: { model.fields[q.key] ?? "" }, set: { model.fields[q.key] = $0 }))
                                    .keyboardType(.decimalPad).multilineTextAlignment(big ? .leading : .trailing).frame(width: big ? nil : 120)
                            }
                            let n = model.note(q)
                            if !n.isEmpty { Text(n).font(.caption).foregroundColor(.secondary) }
                        }
                    }
                }
                Section(header: Text("Rögzítő")) {
                    TextField("név vagy monogram", text: $model.recorder)
                }
                Section {
                    Button("Mérés mentése") { hideKeyboard(); Task { await model.save(cam) } }.font(.headline)
                }
                if !model.recent.isEmpty {
                    Section(header: Text("Most mentve")) { ForEach(model.recent, id: \.self) { Text($0) } }
                }
            }
            .navigationTitle("Napló")
            .scrollDismissesKeyboard(.interactively)  // dragging the list down also closes the keyboard
            .toolbar { Button { Task { await model.load(cam) } } label: { Image(systemName: "arrow.clockwise") } }
            // a "Kész" button above the keyboard (the decimal pad has no return key); drawn by the app itself,
            // because SwiftUI's keyboard toolbar does not show up inside the tabs
            .safeAreaInset(edge: .bottom) {
                if keyboardUp {
                    HStack {
                        Spacer()
                        Button("Kész") { hideKeyboard() }.buttonStyle(.borderedProminent)
                    }
                    .padding(.horizontal).padding(.vertical, 6)
                }
            }
        }
        .navigationViewStyle(.stack)
        .task { await model.load(cam) }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillShowNotification)) { _ in keyboardUp = true }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillHideNotification)) { _ in keyboardUp = false }
        .onChange(of: model.status) { _ in
            if !model.statusBad && !model.status.isEmpty { hideKeyboard() }  // saved or understood: the form is checked, not typed
        }
    }
}
