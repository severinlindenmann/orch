import SwiftUI
import AVFoundation

/// First screen: scan the setup code the blog shows (server address and
/// phone key). Pasting the code's text works too, for the Simulator or a
/// phone without a working camera.
struct SetupView: View {
    @EnvironmentObject private var tracker: Tracker
    @State private var pasted = ""
    @State private var problem: String?
    @State private var cameraAllowed = AVCaptureDevice.authorizationStatus(for: .video) != .denied

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                Text("Scan the setup code from your travel blog. The phone then sends where you are a few times a day.")
                    .foregroundStyle(.secondary)

                Group {
                    if QRScanner.available && cameraAllowed {
                        QRScanner { text in use(text) }
                    } else {
                        VStack(spacing: 8) {
                            Image(systemName: "qrcode.viewfinder").font(.system(size: 44, weight: .light))
                            Text(QRScanner.available ? "Camera access is off. Turn it on in Settings, or paste the code below." : "No camera here. Paste the code below.")
                                .font(.footnote).multilineTextAlignment(.center)
                        }
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(Color(.secondarySystemBackground))
                    }
                }
                .frame(height: 280)
                .clipShape(RoundedRectangle(cornerRadius: 12))
                .accessibilityLabel("Setup code scanner")

                VStack(alignment: .leading, spacing: 8) {
                    Text("Or paste the code").font(.subheadline.weight(.semibold))
                    TextField("minigps://setup?server=…", text: $pasted, axis: .vertical)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .font(.system(.footnote, design: .monospaced))
                        .padding(10)
                        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 8))
                    Button("Use this code") { use(pasted) }
                        .buttonStyle(.borderedProminent)
                        .disabled(pasted.trimmingCharacters(in: .whitespaces).isEmpty)
                }

                if let problem {
                    Label(problem, systemImage: "exclamationmark.triangle")
                        .font(.footnote).foregroundStyle(Color("Brick"))
                }
            }
            .padding()
        }
        .navigationTitle("Set up")
    }

    private func use(_ text: String) {
        if let s = Setup.parse(text) {
            problem = nil
            tracker.apply(s)
        } else {
            problem = "This is not a setup code for Mini GPS."
        }
    }
}

/// A camera preview that reports the first QR code it reads.
struct QRScanner: UIViewRepresentable {
    static var available: Bool { AVCaptureDevice.default(for: .video) != nil }
    let found: (String) -> Void

    func makeUIView(context: Context) -> PreviewView {
        let v = PreviewView()
        v.coordinator = context.coordinator
        context.coordinator.configure(v)
        return v
    }

    func updateUIView(_ uiView: PreviewView, context: Context) {}

    static func dismantleUIView(_ uiView: PreviewView, coordinator: Coordinator) {
        coordinator.session.stopRunning()
    }

    func makeCoordinator() -> Coordinator { Coordinator(found: found) }

    final class PreviewView: UIView {
        override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
        var preview: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }
        var coordinator: Coordinator?
    }

    final class Coordinator: NSObject, AVCaptureMetadataOutputObjectsDelegate {
        let session = AVCaptureSession()
        let found: (String) -> Void
        private var done = false

        init(found: @escaping (String) -> Void) { self.found = found }

        func configure(_ v: PreviewView) {
            guard let device = AVCaptureDevice.default(for: .video),
                  let input = try? AVCaptureDeviceInput(device: device),
                  session.canAddInput(input) else { return }
            session.addInput(input)
            let output = AVCaptureMetadataOutput()
            guard session.canAddOutput(output) else { return }
            session.addOutput(output)
            output.setMetadataObjectsDelegate(self, queue: .main)
            output.metadataObjectTypes = [.qr]
            v.preview.session = session
            v.preview.videoGravity = .resizeAspectFill
            let s = session
            DispatchQueue.global(qos: .userInitiated).async { s.startRunning() }
        }

        func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput objects: [AVMetadataObject], from connection: AVCaptureConnection) {
            guard !done, let code = objects.compactMap({ $0 as? AVMetadataMachineReadableCodeObject }).first?.stringValue,
                  Setup.parse(code) != nil else { return }
            done = true
            UINotificationFeedbackGenerator().notificationOccurred(.success)
            let s = session
            DispatchQueue.global().async { s.stopRunning() }
            found(code)
        }
    }
}
