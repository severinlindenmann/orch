import SwiftUI
import CoreLocation

/// What the phone did lately: last point, last upload, what waits to be
/// sent, and the pause switch.
struct StatusView: View {
    @EnvironmentObject private var tracker: Tracker

    var body: some View {
        List {
            if let warning = permissionWarning {
                Section {
                    VStack(alignment: .leading, spacing: 8) {
                        Label(warning, systemImage: "location.slash")
                        Button(tracker.needsPermission ? "Allow location" : "Open Settings") {
                            tracker.needsPermission ? tracker.requestPermission() : tracker.openSettings()
                        }
                        .buttonStyle(.bordered)
                    }
                    .padding(.vertical, 4)
                }
            }

            Section {
                HStack(spacing: 12) {
                    Circle()
                        .fill(stateColor)
                        .frame(width: 10, height: 10)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(stateTitle).font(.headline)
                        Text(stateDetail).font(.footnote).foregroundStyle(.secondary)
                    }
                }
                .padding(.vertical, 4)
                .accessibilityElement(children: .combine)
                Toggle("Pause recording", isOn: $tracker.paused)
            }

            Section("Last point") {
                if let p = tracker.lastPoint {
                    row("Time", Self.relative(Date(timeIntervalSince1970: TimeInterval(p.t))))
                    row("Position", String(format: "%.4f, %.4f", p.lat, p.lon))
                    row("Accuracy", "\(Int(p.acc.rounded())) m")
                    row("Mode", Self.modeName(p.mode))
                } else {
                    Text("No point yet").foregroundStyle(.secondary)
                }
            }

            Section("Upload") {
                row("Waiting to send", "\(tracker.queued)")
                row("Last upload", tracker.lastUpload.map { Self.relative($0) + " · \(tracker.lastUploadCount) " + (tracker.lastUploadCount == 1 ? "point" : "points") } ?? "Never")
                if let e = tracker.lastError {
                    Label(e, systemImage: "exclamationmark.triangle")
                        .font(.footnote).foregroundStyle(Color("Brick"))
                }
                Button {
                    tracker.maybeUpload(force: true)
                } label: {
                    HStack {
                        Text("Send now")
                        if tracker.uploading { Spacer(); ProgressView() }
                    }
                }
                .disabled(tracker.uploading || tracker.queued == 0)
            }
        }
        .navigationTitle("Mini GPS")
    }

    private func row(_ k: String, _ v: String) -> some View {
        LabeledContent(k) { Text(v).monospacedDigit() }
    }

    private var permissionWarning: String? {
        switch tracker.authorization {
        case .notDetermined: return "Location is not allowed yet."
        case .denied, .restricted: return "Location is off for Mini GPS."
        case .authorizedWhenInUse: return "Only while the app is open. Choose Always in Settings so it records in the background."
        default: return nil
        }
    }

    private var stateTitle: String {
        if tracker.paused { return "Paused" }
        if permissionWarning != nil && tracker.authorization != .authorizedWhenInUse { return "Not recording" }
        return tracker.moving ? "Recording, on the move" : "Recording, resting"
    }

    private var stateDetail: String {
        if tracker.paused { return "Nothing is recorded until you turn this off." }
        return tracker.setup?.server.host ?? ""
    }

    private var stateColor: Color {
        if tracker.paused || stateTitle == "Not recording" { return .secondary }
        return Color("Brick")
    }

    static func relative(_ d: Date) -> String {
        let f = RelativeDateTimeFormatter()
        f.unitsStyle = .full
        return Date().timeIntervalSince(d) < 60 ? "just now" : f.localizedString(for: d, relativeTo: Date())
    }

    static func modeName(_ m: String?) -> String {
        switch m {
        case "on_foot": return "On foot"
        case "bike": return "Bike"
        case "car": return "Car"
        case "unknown": return "Other"
        default: return "Not known"
        }
    }
}
