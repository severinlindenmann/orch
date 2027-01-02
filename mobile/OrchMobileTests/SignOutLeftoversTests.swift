import XCTest
@testable import OrchMobile

/// What a phone keeps after a sign-out or after the relay removed it, and what may reach a backup (ORCH-5174).
@MainActor
final class SignOutLeftoversTests: XCTestCase {
    private let fm = FileManager.default
    private var dir: URL!
    private var savedClear: (() -> Void)!
    private var cleared = 0

    override func setUp() async throws {
        Keychain.delete()
        dir = fm.temporaryDirectory.appendingPathComponent("leftovers-" + UUID().uuidString)
        savedClear = AppModel.clearBrowser
        AppModel.clearBrowser = { [unowned self] in cleared += 1 }
        UserDefaults.standard.removeObject(forKey: KeptCommands.oldDefaultsKey)
    }
    override func tearDown() async throws {
        AppModel.clearBrowser = savedClear
        UserDefaults.standard.removeObject(forKey: KeptCommands.oldDefaultsKey)
        Keychain.delete(); try? fm.removeItem(at: dir)
    }

    private var outbox: URL { dir.appendingPathComponent("outbox") }
    private func paired() async -> AppModel {
        let m = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: outbox, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        await m.signIn(address: AppModel.demoAddress, phoneName: "T"); await m.finishSetup(allowNotifications: false)
        return m
    }
    private func excluded(_ url: URL) throws -> Bool? {
        var u = url; u.removeAllCachedResourceValues()
        return try u.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup
    }

    func testSignOutForgetsTheBrowserThePreviewsAndTheOpenedFiles() async throws {
        let m = await paired()
        let thumb = AppModel.inboxThumbURL(batch: "b1", name: "IMG_0001.HEIC")
        try fm.createDirectory(at: thumb.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data("jpg".utf8).write(to: thumb)
        WorkspaceAlias.set("My own name", for: "ws_a")
        let opened = try OpenedFiles.write(Data("pdf".utf8), name: "Offer.pdf")
        let video = try OpenedFiles.write(Data("mp4".utf8), name: "a.mp4", prefix: OpenedFiles.videoPrefix)
        KeptCommands.save([.object(["id": .string("m_1")])], to: KeptCommands.url(besideOutbox: outbox))
        cleared = 0

        await m.signOut()

        XCTAssertEqual(cleared, 1, "the in-app browser forgets its logins")
        XCTAssertNil(UserDefaults.standard.dictionary(forKey: "workspaceAlias"), "the person's own workspace names (ORCH-5267)")
        for left in [thumb, opened, video, KeptCommands.url(besideOutbox: outbox)] {
            XCTAssertFalse(fm.fileExists(atPath: left.path), left.lastPathComponent)
        }
    }

    /// The keychain lost the pairing, without a sign-out: a start command waiting from it never goes out under the next one.
    func testAStartWithoutAPairingDropsTheWaitingCommands() throws {
        let url = KeptCommands.url(besideOutbox: outbox), command = JSONValue.object(["id": .string("m_1")])
        KeptCommands.save([command], to: url)
        UserDefaults.standard.set(try JSONEncoder().encode([command]), forKey: KeptCommands.oldDefaultsKey)
        _ = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: outbox, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false,
                     credentialStore: FakeCredentialStore())
        XCTAssertFalse(fm.fileExists(atPath: url.path))
        XCTAssertNil(UserDefaults.standard.data(forKey: KeptCommands.oldDefaultsKey))
    }

    func testOnlyOpenedFilesAreRemovedFromTheTemporaryFolder() throws {
        try fm.createDirectory(at: dir, withIntermediateDirectories: true)
        let opened = try OpenedFiles.write(Data("x".utf8), name: "a.txt", in: dir)
        let draft = dir.appendingPathComponent("my-draft.jpg")
        try Data("y".utf8).write(to: draft)
        OpenedFiles.removeAll(in: dir)
        XCTAssertFalse(fm.fileExists(atPath: opened.deletingLastPathComponent().path))
        XCTAssertTrue(fm.fileExists(atPath: draft.path))
    }

    func testWaitingCommandsMoveOutOfTheDefaultsIntoAFileKeptOutOfBackups() throws {
        let command = JSONValue.object(["id": .string("m_1"), "text": .string("please send the Q3 numbers")])
        UserDefaults.standard.set(try JSONEncoder().encode([command]), forKey: KeptCommands.oldDefaultsKey)
        let url = KeptCommands.url(besideOutbox: outbox)
        XCTAssertEqual(KeptCommands.load(url), [command], "a command waiting from the version before is not lost")
        XCTAssertNil(UserDefaults.standard.data(forKey: KeptCommands.oldDefaultsKey))
        XCTAssertEqual(KeptCommands.load(url), [command])
        XCTAssertEqual(try excluded(url), true)
        KeptCommands.save([], to: url)
        XCTAssertFalse(fm.fileExists(atPath: url.path))
    }

    func testSharedDropsAreKeptOutOfBackupsAlsoInAFolderFromBefore() throws {
        let drops = dir.appendingPathComponent("drops")
        try fm.createDirectory(at: drops, withIntermediateDirectories: true)
        try Data("ph_1".utf8).write(to: drops.appendingPathComponent(".phone"))   // made by an older version, not marked
        SharedDropStore(root: drops).setPairedPhone("ph_1")
        XCTAssertEqual(try excluded(drops), true)
        try fm.removeItem(at: drops)
        let store = SharedDropStore(root: drops)
        store.setPairedPhone("ph_2")
        _ = try store.write(files: [], text: "a note")
        XCTAssertEqual(try excluded(drops), true)
    }
}
