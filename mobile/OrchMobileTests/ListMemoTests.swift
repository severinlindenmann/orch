import XCTest
@testable import OrchMobile

/// ORCH-3460: the memos behind the phone list keep storage, so an unchanged input is a pointer check.
final class ListMemoTests: XCTestCase {
    func testSplitMemoKeepsSlicesOfAnUnchangedWorkspace() {
        var memo = SplitMemo<[String], [String]>()
        let split: ([String]) -> [String: [String]] = { Dictionary(grouping: $0) { String($0.prefix(1)) } }
        let first = memo.slices(of: ["a1", "a2", "b1"], split: split)
        XCTAssertEqual(first["a"], ["a1", "a2"])
        let second = memo.slices(of: ["a1", "a2", "b1", "b2"], split: split)
        XCTAssertEqual(second["b"], ["b1", "b2"])
        XCTAssertEqual(second["a"], ["a1", "a2"])
        // the unchanged slice is the old storage
        first["a"]!.withUnsafeBufferPointer { old in
            second["a"]!.withUnsafeBufferPointer { new in XCTAssertEqual(old.baseAddress, new.baseAddress) }
        }
        let gone = memo.slices(of: ["b1"], split: split)
        XCTAssertNil(gone["a"], "a workspace with nothing left has no slice")
    }

    func testInputMemoBuildsOnlyOnChange() {
        var builds = 0
        var memo = InputMemo<[Int], Int> { builds += 1; return $0.reduce(0, +) }
        XCTAssertEqual(memo.value([1, 2]), 3)
        XCTAssertEqual(memo.value([1, 2]), 3)
        XCTAssertEqual(builds, 1)
        XCTAssertEqual(memo.value([1, 2, 3]), 6)
        XCTAssertEqual(builds, 2)
        memo.drop()
        _ = memo.value([1, 2, 3])
        XCTAssertEqual(builds, 3)
    }

    func testUnchangedDecodeReturnsTheSameValueOnlyForTheSameBytesAndKey() {
        let c = UnchangedDecode<[Int]>()
        let data = Data("[1]".utf8)
        XCTAssertNil(c.hit("r|p", data))
        c.store("r|p", data, [1])
        XCTAssertEqual(c.hit("r|p", Data("[1]".utf8)), [1])
        XCTAssertNil(c.hit("r|p", Data("[2]".utf8)), "other bytes: decode again")
        XCTAssertNil(c.hit("r|other", data), "another phone or relay never reuses it")
    }
}
