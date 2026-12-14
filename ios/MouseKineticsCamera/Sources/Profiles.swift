import AVFoundation
import SwiftUI

/// Which lens films. The names are what a person calls them: 0.5x is the ultra wide one.
enum Lens: String, Codable, CaseIterable, Identifiable {
    case ultra, wide, tele, front
    var id: String { rawValue }
    var label: String {
        switch self {
        case .ultra: return "0,5×"
        case .wide: return "1×"
        case .tele: return "Tele"
        case .front: return "Előlapi"
        }
    }
    var deviceType: AVCaptureDevice.DeviceType {
        switch self {
        case .ultra: return .builtInUltraWideCamera
        case .tele: return .builtInTelephotoCamera
        default: return .builtInWideAngleCamera
        }
    }
    var position: AVCaptureDevice.Position { self == .front ? .front : .back }
    var device: AVCaptureDevice? { AVCaptureDevice.default(deviceType, for: .video, position: position) }
}

/// A recording profile: what a kind of recording needs, chosen once and applied with one tap.
/// It holds nothing about people or animals, only camera settings.
struct RecordingProfile: Codable, Identifiable, Equatable {
    var id = UUID()
    var name: String
    var test: String  // "hotpad", "letra" or "" (any)
    var lens: Lens
    var fps: Int
    var audio: String  // "auto", "on", "off"
    var grid: Bool
    var symbol: String

    static let standard: [RecordingProfile] = [
        RecordingProfile(name: "Hotpad", test: "hotpad", lens: .ultra, fps: 60, audio: "on", grid: true, symbol: "flame"),
        RecordingProfile(name: "Létra", test: "letra", lens: .wide, fps: 60, audio: "off", grid: true, symbol: "figure.climbing"),
    ]
}

/// The profiles are kept on the phone only.
final class ProfileStore: ObservableObject {
    @Published var profiles: [RecordingProfile] { didSet { save() } }
    @Published var activeID: UUID? { didSet { UserDefaults.standard.set(activeID?.uuidString, forKey: "activeProfile") } }

    init() {
        if let data = UserDefaults.standard.data(forKey: "profiles"), let p = try? JSONDecoder().decode([RecordingProfile].self, from: data), !p.isEmpty {
            profiles = p
        } else {
            profiles = RecordingProfile.standard
        }
        activeID = UserDefaults.standard.string(forKey: "activeProfile").flatMap { UUID(uuidString: $0) }
    }

    var active: RecordingProfile? { profiles.first { $0.id == activeID } }

    private func save() {
        if let data = try? JSONEncoder().encode(profiles) { UserDefaults.standard.set(data, forKey: "profiles") }
    }

    func resetToStandard() { profiles = RecordingProfile.standard; activeID = nil }
}
