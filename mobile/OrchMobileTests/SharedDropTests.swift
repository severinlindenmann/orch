import CryptoKit
import XCTest
@testable import OrchMobile

/// Share spike (ORCH-4003): the share extension's copy into the app group and the app's upload of it.
final class SharedDropTests: XCTestCase {
    private var dir: URL!

    override func setUpWithError() throws {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("drops-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    }
    override func tearDownWithError() throws { try? FileManager.default.removeItem(at: dir) }

    private func paired(_ phone: String = "ph_1") -> SharedDropStore {
        let store = SharedDropStore(root: dir.appendingPathComponent("drops"))
        store.setPairedPhone(phone)
        return store
    }

    /// A JPEG-like file with an Exif block that holds a GPS position: the copy must keep every byte.
    private func photo(_ name: String = "IMG_0001.HEIC", size: Int = 4096) throws -> URL {
        var bytes = Data([0xFF, 0xD8, 0xFF, 0xE1]) + Data("Exif\0\0GPS 47.3769N 8.5417E 2026:12:09 14:02".utf8)
        bytes += Data((0..<size).map { UInt8($0 % 251) })
        let url = dir.appendingPathComponent("src-" + name)
        try bytes.write(to: url)
        return url
    }

    func testTheExtensionsCopyKeepsEveryByteAndShowsOnlyWhenComplete() throws {
        let store = paired()
        let src = try photo()
        let drop = try store.write(files: [(src, "IMG_0001.HEIC", "public.heic")], text: "  for the kitchen ticket ")
        XCTAssertEqual(drop.text, "for the kitchen ticket")
        XCTAssertEqual(store.pending(), [drop])
        let copy = store.folder(drop.id).appendingPathComponent(drop.files[0].file)
        XCTAssertEqual(try Data(contentsOf: copy), try Data(contentsOf: src), "metadata (Exif, place) kept byte for byte")
        XCTAssertEqual(drop.files[0].sha256, SHA256.hash(data: try Data(contentsOf: src)).map { String(format: "%02x", $0) }.joined())
        XCTAssertEqual(drop.files[0].type, "public.heic")
    }

    func testHalfWrittenDropsAreNotSeenAndOldOnesAreCleared() throws {
        let store = paired()
        let half = store.root.appendingPathComponent(".tmp-abc", isDirectory: true)
        try FileManager.default.createDirectory(at: half, withIntermediateDirectories: true)
        try Data("{}".utf8).write(to: half.appendingPathComponent("drop.json"))
        XCTAssertEqual(store.pending(), [])
        store.clearUnfinished(olderThan: 3600, now: Date().addingTimeInterval(7200))
        XCTAssertFalse(FileManager.default.fileExists(atPath: half.path))
    }

    func testLimitsLeaveNothingBehind() throws {
        var store = paired()
        store.maxFileBytes = 1000
        XCTAssertThrowsError(try store.write(files: [(try photo(size: 2000), "big.heic", "public.heic")], text: nil)) {
            XCTAssertEqual($0 as? SharedDropStore.Problem, .tooBig("big.heic"))
        }
        XCTAssertThrowsError(try store.write(files: [], text: "   ")) { XCTAssertEqual($0 as? SharedDropStore.Problem, .empty) }
        store.maxFiles = 1
        let two = [(try photo("a.heic", size: 10), "a.heic", "public.heic"), (try photo("b.heic", size: 10), "b.heic", "public.heic")]
        XCTAssertThrowsError(try store.write(files: two, text: nil)) { XCTAssertEqual($0 as? SharedDropStore.Problem, .tooMany) }
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: store.root.path), [".phone"])
    }

    func testTheAppUploadsASharedDropOnceAndKeepsItsCopy() async throws {
        let store = paired()
        let src = try photo()
        let drop = try store.write(files: [(src, "IMG_0001.HEIC", "public.heic"), (try photo("memo.m4a", size: 99), "memo.m4a", "com.apple.m4a-audio")],
                                   text: nil)
        let relay = MockRelay(latency: .zero)
        let first = await SharedDropSender.send(store, as: "ph_1", using: relay)
        XCTAssertEqual(first, .init(sent: [drop.id]))
        let state = store.state(drop.id)
        XCTAssertEqual(state.blobIds.count, 2)
        XCTAssertNotNil(state.sentAt)
        let calls = await relay.uploadCalls
        XCTAssertEqual(calls, 2)
        XCTAssertEqual(store.pending().map(\.id), [drop.id], "the phone keeps its copy until the workspace confirms")
        let again = await SharedDropSender.send(store, as: "ph_1", using: relay)
        XCTAssertEqual(again, .init())
        let after = await relay.uploadCalls
        XCTAssertEqual(after, 2, "a sent drop is never uploaded twice")
    }

    func testAFailedUploadWaitsForTheNextStart() async throws {
        let store = paired()
        let drop = try store.write(files: [(try photo("a.heic"), "a.heic", "public.heic"), (try photo("b.heic"), "b.heic", "public.heic")], text: nil)
        let relay = MockRelay(latency: .zero)
        await relay.queueUploadFailures([503])   // the relay is busy once
        let first = await SharedDropSender.send(store, as: "ph_1", using: relay)
        XCTAssertEqual(first, .init(waiting: [drop.id]))
        XCTAssertEqual(store.state(drop.id), SharedDropState(), "nothing marked sent")
        let second = await SharedDropSender.send(store, as: "ph_1", using: relay)
        XCTAssertEqual(second, .init(sent: [drop.id]))
        XCTAssertEqual(store.state(drop.id).blobIds.count, 2)
    }

    func testNothingIsSavedWhileSignedOutAndNothingGoesUpUnderAnotherPairing() async throws {
        let store = paired()
        let mine = try store.write(files: [], text: "a note")
        store.setPairedPhone(nil)
        XCTAssertThrowsError(try store.write(files: [], text: "x")) { XCTAssertEqual($0 as? SharedDropStore.Problem, .notPaired) }
        store.setPairedPhone("ph_2")
        let relay = MockRelay(latency: .zero)
        let r = await SharedDropSender.send(store, as: "ph_2", using: relay)
        XCTAssertEqual(r, .init())
        XCTAssertFalse(store.pending().contains(mine), "a drop of the old pairing is deleted, never sent")
        let moved = try photo("m.heic")
        _ = try store.write(files: [(moved, "m.heic", "public.heic")], text: nil, moving: true)
        XCTAssertFalse(FileManager.default.fileExists(atPath: moved.path), "the extension's own temporary copy is moved")
        store.removeAll()
        XCTAssertEqual(store.pending(), [])
        XCTAssertNil(store.pairedPhone())
    }

    func testMimeTypes() {
        XCTAssertEqual(SharedDropSender.mime("public.jpeg"), "image/jpeg")
        XCTAssertEqual(SharedDropSender.mime("com.adobe.pdf"), "application/pdf")
        XCTAssertEqual(SharedDropSender.mime("not.a.type"), "application/octet-stream")
    }

    // MARK: The built app (CI): the extension is inside it, and the app group folder exists with ad hoc signing.

    func testTheAppCarriesTheShareExtension() throws {
        let appex = try XCTUnwrap(Bundle.main.builtInPlugInsURL).appendingPathComponent("OrchShare.appex")
        let info = try XCTUnwrap(Bundle(url: appex)?.infoDictionary, "OrchShare.appex is embedded in the app")
        let ext = try XCTUnwrap(info["NSExtension"] as? [String: Any])
        XCTAssertEqual(ext["NSExtensionPointIdentifier"] as? String, "com.apple.share-services")
        XCTAssertEqual(info["CFBundleShortVersionString"] as? String, Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String)
    }

    func testTheAppGroupFolderIsThereAndSharedWithTheExtension() throws {
        let store = try XCTUnwrap(SharedDropStore.shared(), "the app group entitlement reached the built app")
        let before = store.pairedPhone()
        store.setPairedPhone(before ?? "ph_test")
        defer { store.setPairedPhone(before) }
        // What the extension writes there, the app reads: same folder, same code (SharedDrops.swift is in both).
        let drop = try store.write(files: [(try photo(), "IMG_0001.HEIC", "public.heic")], text: nil)
        defer { store.remove(drop.id) }
        XCTAssertTrue(store.pending().contains(drop))
    }
}
