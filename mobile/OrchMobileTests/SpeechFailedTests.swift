import SwiftUI
import XCTest
@testable import OrchMobile

/// ORCH-6572
@MainActor final class SpeechFailedTests: XCTestCase {
    private func until(_ cond: () -> Bool) async { for _ in 0..<200 where !cond() { try? await Task.sleep(for: .milliseconds(10)) } }

    func testAudioThatCannotBeHadIsSaidOnItsMessage() async {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("speech-fail-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let player = SpeechPlayer(fetch: { _, _ in throw RelayError.api(status: 404, code: "not_found", message: "x") },
                                  cacheDirectory: dir, systemControls: false)
        let id = "m_aaaaaaaaaaaaaaaa"
        player.play(SpeechClip(messageId: id, text: "Hello", summary: nil, lang: "en", title: "P"))
        await until { player.failedId == id }
        XCTAssertEqual(player.failedId, id)
        XCTAssertEqual(player.state, .idle)
    }
}
