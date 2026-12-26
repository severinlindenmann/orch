import SwiftUI
import XCTest
@testable import OrchMobile

/// ORCH-6289: where the time goes when a long chat opens, and when a workspace's name stands on its page. Prints
/// "WALK ..." lines like `WalkTimesTests`; times are reported, never asserted.
@MainActor
final class OpeningProfileTests: XCTestCase {
    private var window: UIWindow?
    private var dirs: [URL] = []

    override func setUp() async throws {
        UserDefaults.standard.set(true, forKey: "mockBig"); UserDefaults.standard.set(1, forKey: "mockLatencyMs")
        UserDefaults.standard.set(false, forKey: AppModel.signedOnlyKey)
    }
    override func tearDown() async throws {
        window?.isHidden = true; window = nil
        for k in ["mockBig", "mockBigLong", "mockLatencyMs", AppModel.signedOnlyKey] { UserDefaults.standard.removeObject(forKey: k) }
        Keychain.delete()
        for d in dirs { try? FileManager.default.removeItem(at: d) }
        dirs = []
    }

    private func loaded(long: Int = 400) async throws -> AppModel {
        UserDefaults.standard.set(long, forKey: "mockBigLong")
        Keychain.save(Credentials(relay: URL(string: "https://relay.test")!, phoneId: "ph_iphone0001", token: "orn_walk", phoneName: "Test"))
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("open-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true); dirs.append(dir)
        let m = AppModel(useMock: true, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        await m.refresh()
        for _ in 0..<5 where m.hasOlderMessages { await m.loadOlderMessages() }
        return m
    }
    private func now() -> Double { ProcessInfo.processInfo.systemUptime * 1000 }
    private func middle(_ v: [Double]) -> Double { v.sorted()[v.count / 2] }
    private func newWindow() throws -> UIWindow {
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let w = UIWindow(windowScene: scene); w.frame = CGRect(x: 0, y: 0, width: 390, height: 844); window = w
        return w
    }
    /// One opening: up to the first picture, and what the screen still works on in the half second after it.
    private func open(_ view: AnyView) throws -> (first: Double, after: Double) {
        let w = try newWindow(), start = now()
        w.rootViewController = UIHostingController(rootView: view)
        w.makeKeyAndVisible(); w.layoutIfNeeded(); CATransaction.flush()
        let first = now() - start
        var busy = 0.0
        let observer = CFRunLoopObserverCreateWithHandler(nil, CFRunLoopActivity.allActivities.rawValue, true, 0) { [box = Awake()] _, activity in
            if activity == .beforeWaiting { if let s = box.since { box.total += ProcessInfo.processInfo.systemUptime * 1000 - s }; box.since = nil; Awake.last = box.total }
            if activity == .afterWaiting || activity == .entry { if box.since == nil { box.since = ProcessInfo.processInfo.systemUptime * 1000 } }
        }
        Awake.last = 0
        CFRunLoopAddObserver(CFRunLoopGetMain(), observer, .commonModes)
        RunLoop.main.run(until: Date().addingTimeInterval(0.5))
        CFRunLoopRemoveObserver(CFRunLoopGetMain(), observer, .commonModes)
        busy = Awake.last
        w.isHidden = true; w.rootViewController = nil
        return (first, busy)
    }
    private func chat(_ m: AppModel) -> AnyView {
        AnyView(NavigationStack { ConversationView(id: .topic(workspace: MockRelay.pilatus, ticket: MockBig.longChat)) }.environment(m).environment(HiddenQuestions()))
    }

    /// The same chat with more and more messages: does the time grow with the rows, or jump where the list turns lazy (150)?
    func testLongChatByNumberOfRows() async throws {
        for long in [20, 100, 125, 160, 250, 400] {
            let m = try await loaded(long: long), id = ConversationID.topic(workspace: MockRelay.pilatus, ticket: MockBig.longChat)
            let rows = m.conversationItems(id).count
            var cold: [Double] = [], tickets: [Double] = [], first: [Double] = [], after: [Double] = []
            for _ in 0..<5 {
                m.invalidateDerivedForTests()
                var t = now(); _ = m.conversationItems(id); cold.append(now() - t)
                t = now(); _ = m.tickets; tickets.append(now() - t)
            }
            _ = try open(chat(m))   // the first one also loads fonts and symbols
            PerfCount.reset()
            for _ in 0..<5 { let o = try open(chat(m)); first.append(o.first); after.append(o.after) }
            let c = PerfCount.snapshot()
            print(String(format: "WALK rows_%d first %.0f after %.0f items_cold %.1f tickets_cold %.1f bodies %d rows_made %d bubbles %d markdown %d derived %d",
                         rows, middle(first), middle(after), middle(cold), middle(tickets), (c["chat_bodies"] ?? 0) / 5, (c["chat_rows"] ?? 0) / 5,
                         (c["bubble_bodies"] ?? 0) / 5, (c["markdown_parses"] ?? 0) / 5, (c["derived_builds"] ?? 0) / 5))
        }
    }

    /// What the main thread does while the chat opens: a short one beside the long one.
    func testWhatTheMainThreadDoes() async throws {
        #if arch(arm64)
        for long in [20, 400] {
            let m = try await loaded(long: long)
            _ = try open(chat(m))
            let sampler = MainSampler()
            sampler.start()
            for _ in 0..<12 {
                let w = try newWindow()
                sampler.on = true
                w.rootViewController = UIHostingController(rootView: chat(m))
                w.makeKeyAndVisible(); w.layoutIfNeeded(); CATransaction.flush()
                sampler.on = false
                w.isHidden = true; w.rootViewController = nil
            }
            sampler.stop()
            sampler.report("long_\(long)", openings: 12)
        }
        #endif
    }

    /// The list alone, with plain rows, so only the list's own ways differ.
    func testTheListAlone() throws {
        for count in [40, 400] {
            for probe in ListProbe.Kind.allCases {
                var first: [Double] = []; ListProbe.made = 0; ListProbe.drawn = 0
                for _ in 0..<5 { first.append(try open(AnyView(ListProbe(kind: probe, count: count))).first) }
                print(String(format: "WALK list_%@_%d first %.0f rows_made %d rows_drawn %d", probe.rawValue, count, middle(first), ListProbe.made / 5, ListProbe.drawn / 5))
            }
        }
    }

    /// From the tap to the name in the bar, frame by frame; the same with plain pages, so the app's part and the system's part are apart.
    func testWhenTheNameOfAWorkspaceIsThere() async throws {
        let m = try await loaded()
        try nameTimes("app") { AnyView(ChatsListView().environment(m).environment(HiddenQuestions())) } push: { m.path = [.workspace(MockRelay.pilatus)] } back: { m.path = [] }
        for (name, bar, large) in [("plain_bar_hidden_large", false, true), ("plain_bar_shown_large", true, true), ("plain_bar_hidden_small", false, false)] {
            let path = ProbePath()
            try nameTimes(name) { AnyView(TitleProbe(path: path, bar: bar, large: large)) } push: { path.pages = [1] } back: { path.pages = [] }
        }
    }
    private func nameTimes(_ name: String, _ view: () -> AnyView, push: () -> Void, back: () -> Void) throws {
        let w = try newWindow()
        w.rootViewController = UIHostingController(rootView: view()); w.makeKeyAndVisible()
        RunLoop.main.run(until: Date().addingTimeInterval(1))
        for round in 0..<3 {
            let start = now()
            push()
            var known: Double?, seen: Double?, full: Double?, rest: Double?, title = "", pictures = [100.0, 250, 400, 700]
            while now() - start < 1500 {
                RunLoop.main.run(until: Date().addingTimeInterval(0.004))
                let t = now() - start
                if let nav = Self.navigation(w.rootViewController), nav.viewControllers.count > 1 {
                    if known == nil, let s = nav.topViewController?.navigationItem.title, !s.isEmpty { known = t; title = s }
                    let shown = Self.labels(nav.navigationBar).filter { $0.text == "Pilatus Workspace" }.map { Self.opacity($0) }.max() ?? 0
                    if seen == nil, shown > 0.05 { seen = t }
                    if full == nil, shown > 0.95 { full = t }
                    if rest == nil, nav.transitionCoordinator == nil { rest = t }
                }
                if round == 2, let p = pictures.first, t >= p {
                    pictures.removeFirst()
                    let image = UIGraphicsImageRenderer(bounds: w.bounds).image { _ in w.drawHierarchy(in: w.bounds, afterScreenUpdates: false) }
                    let a = XCTAttachment(image: image); a.name = "name-\(name)-\(Int(p))ms"; a.lifetime = .keepAlways; add(a)
                }
            }
            let f = { (v: Double?) in v.map { String(Int($0)) } ?? "never" }
            print("WALK name_\(name) round \(round) known \(f(known)) first_seen \(f(seen)) full \(f(full)) page_at_rest \(f(rest)) title \(title)")
            back(); RunLoop.main.run(until: Date().addingTimeInterval(1))
        }
        w.isHidden = true; w.rootViewController = nil
    }
    private static func navigation(_ c: UIViewController?) -> UINavigationController? {
        guard let c else { return nil }
        if let n = c as? UINavigationController { return n }
        for child in c.children { if let n = navigation(child) { return n } }
        return nil
    }
    private static func labels(_ v: UIView) -> [UILabel] { (v as? UILabel).map { [$0] } ?? v.subviews.flatMap(labels) }
    /// As it is on the glass right now, in the middle of an animation too.
    private static func opacity(_ v: UIView) -> Double {
        var o = 1.0, at: UIView? = v
        while let x = at { if x.isHidden { return 0 }; o *= Double((x.layer.presentation() ?? x.layer).opacity); at = x.superview }
        return v.window == nil ? 0 : o
    }
}

private final class Awake { var since: Double?; var total = 0.0; nonisolated(unsafe) static var last = 0.0 }

@MainActor @Observable private final class ProbePath { var pages: [Int] = [] }
private struct TitleProbe: View {
    @Bindable var path: ProbePath
    let bar: Bool, large: Bool
    var body: some View {
        NavigationStack(path: $path.pages) {
            Text("First page").toolbar(bar ? .visible : .hidden, for: .navigationBar)
                .navigationDestination(for: Int.self) { _ in
                    List { Text("Row") }.navigationTitle("Pilatus Workspace").navigationBarTitleDisplayMode(large ? .large : .inline)
                        .toolbar(.visible, for: .navigationBar)
                }
        }
    }
}

private struct ListProbe: View {
    enum Kind: String, CaseIterable { case whole, lazy, lazyFromTop, lazyNoIds, lazyNoReader }
    @MainActor static var made = 0
    @MainActor static var drawn = 0
    let kind: Kind, count: Int
    private struct Row: View {
        let n: Int
        var body: some View {
            let _ = { ListProbe.drawn += 1 }()
            Text(MockBig.text(n)).frame(maxWidth: .infinity, alignment: .leading).padding(12)
        }
    }
    @ViewBuilder private var rows: some View {
        ForEach(0..<count, id: \.self) { n in
            let _ = { ListProbe.made += 1 }()
            if kind == .lazyNoIds { VStack { Row(n: n) } } else { VStack { Row(n: n) }.id("row-\(n)") }
        }
    }
    @ViewBuilder private var list: some View {
        let scroll = ScrollView { if kind == .whole { VStack(spacing: 8) { rows } } else { LazyVStack(spacing: 8) { rows } } }
        if kind == .lazyFromTop { scroll } else { scroll.defaultScrollAnchor(.bottom) }
    }
    var body: some View { if kind == .lazyNoReader { list } else { ScrollViewReader { _ in list } } }
}

#if arch(arm64)
@_silgen_name("swift_demangle")
private func demangle(_ name: UnsafePointer<CChar>?, _ length: UInt, _ out: UnsafeMutablePointer<CChar>?, _ size: UnsafeMutablePointer<UInt>?, _ flags: UInt32) -> UnsafeMutablePointer<CChar>?

/// A small profiler: stops the main thread every millisecond and notes where it is. While the main thread stands still
/// nothing here may take memory or a lock (the main thread could hold it), so all room is made before.
private final class MainSampler: @unchecked Sendable {
    private static let depth = 400, most = 12_000
    private let frames = UnsafeMutablePointer<UInt>.allocate(capacity: depth * most), lengths = UnsafeMutablePointer<Int>.allocate(capacity: most)
    private let flags = UnsafeMutablePointer<Bool>.allocate(capacity: 2)   // on, stopped
    private let main = mach_thread_self()   // made on the main thread
    private let top = UInt(bitPattern: pthread_get_stackaddr_np(pthread_self())), size = UInt(pthread_get_stacksize_np(pthread_self()))
    private var count = 0
    private let ended = DispatchSemaphore(value: 0)
    var on: Bool { get { flags[0] } set { flags[0] = newValue } }
    init() { flags[0] = false; flags[1] = false; frames.initialize(repeating: 0, count: Self.depth * Self.most); lengths.initialize(repeating: 0, count: Self.most) }
    deinit { frames.deallocate(); lengths.deallocate(); flags.deallocate() }

    func start() { let t = Thread { [self] in loop() }; t.qualityOfService = .userInteractive; t.start() }
    func stop() { flags[1] = true; ended.wait() }
    private func loop() {
        while !flags[1] {
            if flags[0], count < Self.most { sample() }
            usleep(1000)
        }
        ended.signal()
    }
    private func sample() {
        var state = arm_thread_state64_t()
        var words = mach_msg_type_number_t(MemoryLayout<arm_thread_state64_t>.size / MemoryLayout<natural_t>.size)
        let into = frames + count * Self.depth, mask: UInt = 0x0000_7fff_ffff_ffff
        var n = 0
        guard thread_suspend(main) == KERN_SUCCESS else { return }
        let ok = withUnsafeMutablePointer(to: &state) { p in
            p.withMemoryRebound(to: natural_t.self, capacity: Int(words)) { thread_get_state(main, thread_state_flavor_t(ARM_THREAD_STATE64), $0, &words) }
        }
        if ok == KERN_SUCCESS {
            into[0] = UInt(state.__pc) & mask; n = 1
            var fp = UInt(state.__fp) & mask
            while n < Self.depth, fp & 7 == 0, fp >= top - size, fp + 16 <= top {
                let p = UnsafePointer<UInt>(bitPattern: fp)!
                let up = p[0] & mask, back = p[1] & mask
                if back == 0 { break }
                into[n] = back - 4; n += 1
                if up <= fp { break }
                fp = up
            }
        }
        thread_resume(main)
        lengths[count] = n; count += 1
    }

    /// Per function: in how many samples it is somewhere on the stack (as ms per opening), and how often it is the one running.
    func report(_ name: String, openings: Int) {
        var symbols: [UInt: (image: String, name: String)] = [:]
        func symbol(_ a: UInt) -> (image: String, name: String) {
            if let s = symbols[a] { return s }
            var info = Dl_info(), s = (image: "?", name: "?")
            if dladdr(UnsafeRawPointer(bitPattern: a), &info) != 0 {
                s.image = info.dli_fname.map { (String(cString: $0) as NSString).lastPathComponent } ?? "?"
                if let raw = info.dli_sname {
                    if let d = demangle(raw, UInt(strlen(raw)), nil, nil, 0) { s.name = String(cString: d); free(d) } else { s.name = String(cString: raw) }
                }
            }
            symbols[a] = s; return s
        }
        var ours: [String: Int] = [:], system: [String: Int] = [:], running: [String: Int] = [:]
        for i in 0..<count {
            var seen = Set<String>()
            for j in 0..<lengths[i] {
                let s = symbol(frames[i * Self.depth + j]), key = s.image + " " + String(s.name.prefix(220))
                if j == 0 { running[key, default: 0] += 1 }
                guard seen.insert(key).inserted else { continue }
                if s.image.hasPrefix("OrchMobile") { ours[key, default: 0] += 1 } else { system[key, default: 0] += 1 }
            }
        }
        print("WALKSTACK \(name) samples \(count) openings \(openings)")
        for (kind, table, most) in [("ours", ours, 70), ("system", system, 90), ("running", running, 40)] {
            for (k, v) in table.sorted(by: { $0.value > $1.value }).prefix(most) {
                print(String(format: "WALKSTACK %@ %@ %.1f%% ", name, kind, Double(v) * 100 / Double(max(1, count))) + k)
            }
        }
    }
}
#endif
