import SwiftUI
import XCTest
@testable import OrchMobile

/// ORCH-6552: faults found on the phone in the full test of December 2026, one test each.
@MainActor final class FullTestPhoneTests: XCTestCase {
    private func height(_ view: some View, width: CGFloat = 358, _ size: DynamicTypeSize) -> CGFloat {
        UIHostingController(rootView: view.environment(\.dynamicTypeSize, size)).sizeThatFits(in: CGSize(width: width, height: .greatestFiniteMagnitude)).height
    }
    private func picture(_ view: some View, _ size: DynamicTypeSize) throws -> Data {
        let renderer = ImageRenderer(content: view.environment(\.dynamicTypeSize, size)); renderer.scale = 2
        return try XCTUnwrap(renderer.uiImage?.pngData())
    }
    private func ready() async -> AppModel {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("full-test-\(UUID().uuidString)")
        addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
        let model = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir)
        model.openSampleInvite(); await model.connect(phoneName: "Test phone"); await model.finishSetup(allowNotifications: false)
        await model.refresh()
        return model
    }

    /// A helper writes "1. … / a line about it / 2. …": the phone showed "1." twice.
    func testANumberedListGoesOnAfterALineInBetween() {
        let blocks = MarkdownBlocks.parse("1. Export the list\n\nThis takes a minute.\n\n2. Send it")
        XCTAssertEqual(blocks.count, 3)
        XCTAssertNotEqual(blocks.last, MarkdownBlocks.parse("1. Send it").last, "the second step keeps its 2")
        XCTAssertEqual(MarkdownBlocks.parse("1. a\n2. b").count, 1)
    }

    /// The badge has one size at every text size, so its letter has too: it stood over the edge at the largest one.
    func testTheLetterStaysInsideItsBadge() throws {
        for size in [22.0, 40, 52] {
            let badge = WorkspaceBadge(name: "Management", size: size).padding(40)
            XCTAssertEqual(try picture(badge, .large), try picture(badge, .accessibility5), "badge \(size)")
        }
    }

    /// A round button has one size at every text size: its arrow stood over the edge at the largest one.
    func testTheArrowStaysInsideItsButton() throws {
        let button = JumpToLatestButton(count: 0).padding(20)
        XCTAssertEqual(try picture(button, .xxxLarge), try picture(button, .accessibility5))
        XCTAssertNotEqual(try picture(button, .large), try picture(button, .xxxLarge), "it still grows with the letters")
    }

    /// From six workspaces on a row has one line. At the largest letters "Needs your OK" was cut in the middle.
    func testASlimWorkspaceRowSaysAllOfItAtTheLargestLetters() async throws {
        let model = await ready()
        let summary = try XCTUnwrap(model.workspaceSummaries.first)
        func row(_ text: String) -> some View {
            WorkspaceListRow(summary: summary, slim: true, name: "Pilatus", time: "09:41", unreachable: false, away: false, muted: false, menuMuted: false,
                             asking: 1, canRead: true, waiting: .init(title: "Offer", text: text, working: false), readAll: {}, hide: {}).environment(model)
        }
        let long = "Which of the two dates do you want on the files of the archive?"
        XCTAssertGreaterThan(height(row(long), .accessibility5), height(row("Ok?"), .accessibility5) + 20, "the whole line is there")
        XCTAssertEqual(height(row(long), .large), height(row("Ok?"), .large), accuracy: 1, "one line at the usual size, as before")
    }

    /// A tile of the Inbox is a third of the screen: a caption larger than this broke inside a word ("Cupboar-d").
    func testTheCaptionOfAnInboxTileStopsGrowing() throws {
        let item = InboxSnapshot.Item(id: "i1", kind: "file", name: "Cupboard doors.pdf", where: "waiting")
        let group = InboxSnapshot.Group(batch: "b1", cameAt: "2026-12-28T08:00:00Z", source: "phone", items: [item])
        let tile = InboxPicture(item: item, group: group).frame(width: 114, height: 114)
        XCTAssertEqual(try picture(tile, .accessibility1), try picture(tile, .accessibility5))
        XCTAssertNotEqual(try picture(tile, .large), try picture(tile, .accessibility1), "it still grows with the letters")
    }

    /// "Muted until tomorrow 8:00" was made small and then cut at the largest letters.
    func testTheMutedLineIsThereInFullAtTheLargestLetters() async {
        let model = await ready()
        await model.muteAll(.until(Date().addingTimeInterval(4 * 86_400)))
        let one = height(Text("Muted").themeFont(13), .accessibility5)
        XCTAssertGreaterThan(height(MuteAllBanner().environment(model), .accessibility5), one * 1.8)
        XCTAssertLessThan(height(MuteAllBanner().environment(model), .large), 60, "one line at the usual size, as before")
    }

    /// The relay refuses an answer given in a group: the card said nothing, its buttons just came back.
    func testARefusedAnswerInAGroupSaysNotSent() async throws {
        UserDefaults.standard.set(true, forKey: "mockGroups")
        addTeardownBlock { UserDefaults.standard.removeObject(forKey: "mockGroups") }
        let model = await ready()
        let mock = try XCTUnwrap(model.mock)
        let question = try XCTUnwrap(model.questions.first { $0.id == "m_groupallow00001" })
        let group = try XCTUnwrap(model.groups.groups.first { $0.key.id == "grp_" + GroupMock.ticket })
        let event = try XCTUnwrap(group.messages.compactMap(\.event).first { $0.delegate != nil && $0.questionMessage == question.id })
        func card() -> CGFloat { height(GroupApprovalView(event: event, group: group).environment(model), .large) }
        let before = card()
        await mock.queueAnswerFailures([422])
        await model.answer(question, with: "once")
        guard case .failed? = model.answerStatus(question) else { return XCTFail("the relay refused it") }
        XCTAssertGreaterThan(card(), before + 20, "Not sent and Try again stand on the card")
    }
}
