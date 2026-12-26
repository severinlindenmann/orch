import CryptoKit
import XCTest

/// ORCH-5809: what the notification says, per kind, when the message holds more than its summary: the payload carries
/// the workspace's signed copy of the words (`orch.push/1`). One picture per kind, kept in the result bundle. The
/// words are decided by the extension's own check (PushCheck); the last picture is the same push without the copy.
final class PushWordsUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    private let key = try! Curve25519.Signing.PrivateKey(rawRepresentation: Data(repeating: 7, count: 32))

    private func b64(_ d: Data) -> String {
        d.base64EncodedString().replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    private func payload(_ kind: String, _ summary: String, title: String? = nil, signed: Bool) throws -> String {
        let id = "m_aaaaaaaaaaaaaaaa"
        var info: [String: Any] = ["aps": ["alert": ["title": "Pilatus Workspace", "body": summary]],
                                   "workspace": "ws_pilatus001", "key": "DM1-12"]
        if kind == "request" { info["message_id"] = id } else { info["text_id"] = id; info["msg_type"] = "text" }
        if signed {
            var copy: [String: Any] = ["schema": "orch.push/1", "id": id, "from": "ws_pilatus001", "kind": kind,
                                       "summary": summary, "created_at": ISO8601DateFormatter().string(from: Date())]
            if let title { copy["update_title"] = title }
            let bytes = try JSONSerialization.data(withJSONObject: copy)
            let input = Data("orch-sig-v1".utf8) + [0] + Data("push".utf8) + [0] + bytes
            let keyId = SHA256.hash(data: Data("ed25519".utf8) + key.publicKey.rawRepresentation).prefix(8).map { String(format: "%02x", $0) }.joined()
            info["envelope"] = ["sig_v": 1, "key_id": keyId, "signed": b64(bytes), "sig": b64(try key.signature(for: input))]
        }
        return String(decoding: try JSONSerialization.data(withJSONObject: info), as: UTF8.self)
    }

    func testEveryKindShowsItsWords() throws {
        let generic = "New message from Pilatus Workspace"
        let cases: [(name: String, kind: String, summary: String, title: String?, signed: Bool, expected: String)] = [
            ("1-question", "request", "Deploy the new version to staging?", nil, true, "DM1-12 · Deploy the new version to staging?"),
            ("2-card", "request", "Which of the two layouts for the Home page?", nil, true, "DM1-12 · Which of the two layouts"),
            ("3-review-question", "request", "Is this done? Faster export", nil, true, "DM1-12 · Is this done? Faster export"),
            ("4-done-text", "message", "Faster export", "Done", true, "DM1-12 · Done: Faster export"),
            ("5-without-signed-words", "message", "Faster export", "Done", false, generic),
        ]
        let springboard = XCUIApplication(bundleIdentifier: "com.apple.springboard")
        for c in cases {
            let app = XCUIApplication()
            app.launchArguments = ["-resetState", "YES", "-relayMode", "mock", "-seedNotify", "YES",
                                   "-seedPushTrust", "ws_pilatus001:\(b64(key.publicKey.rawRepresentation))",
                                   "-seedPushPhone", "ph_mock000000"]
            app.launchEnvironment["ORCH_SHOW_PUSH"] = try payload(c.kind, c.summary, title: c.title, signed: c.signed)
            app.launch()
            let allow = app.buttons["Allow notifications"]
            if allow.waitForExistence(timeout: 15) { allow.tap() }
            if springboard.buttons["Allow"].waitForExistence(timeout: 3) { springboard.buttons["Allow"].tap() }
            XCUIDevice.shared.press(.home)
            let banner = springboard.descendants(matching: .any)
                .matching(NSPredicate(format: "label CONTAINS %@", c.expected)).firstMatch
            XCTAssertTrue(banner.waitForExistence(timeout: 30), "\(c.name): no banner with \(c.expected)")
            sleep(1)   // it is found while it still slides in: the picture shows it in place
            XCTAssertTrue(banner.exists && banner.frame.minY > 0, "\(c.name): the banner is not on the screen")
            let attachment = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
            attachment.name = c.name
            attachment.lifetime = .keepAlways
            add(attachment)
            banner.swipeUp()
            app.terminate()
        }
    }
}
