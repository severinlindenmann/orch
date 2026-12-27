// orch Companion: the wave 1 actions of "Companion uses my Mac" (ORCH-4452; design note ORCH-4449 §3.2,
// mac.md §2.3).
//
// What a helper in one of the person's workspaces may ask this Mac, AFTER the request was opened, its signature
// checked and the person's rule said yes (Off / Ask me each time / Allowed, the ask card, grants: ORCH-4451):
//
//   mac.status       at_mac / away / locked                  mac.files_list   a picked folder's items (no folder: the picked folders)
//   mac.screenshot   front window, an app's window, a display mac.files_find   file names with the words
//   mac.whats_open   apps, window titles, the front tab       mac.files_read   text, PDF text or a picture
//   mac.open_url     https only, default browser              mac.files_get    one file, up to 25 MB
//   mac.open_file    a file put earlier (plain documents      mac.files_put    into Downloads/From orch, quarantined
//                    only), an app from the list, or reveal   mac.clipboard_*  set / get text, up to 64 KB
//   mac.tell         a message with 2-4 answers (the card is ORCH-4451's; without it: failed "no_card")
//
// Folders: only ones the person picked (`f_…` ids, macfolders.json), never a typed path. The home folder and / cannot
// be picked. Inside: no hidden file or folder, no Library, no password-manager files, no orch folders (compared
// case-folded and in NFC, so ".SSH" or another Unicode spelling does not slip through), no Finder aliases, no link
// out: the real path must lie under the folder's real path, checked again on the open file (F_GETPATH).
// Pure parts are checked by `--selftest` (macActionsSelftest); nothing here runs without a request.
//
// Plugged in by MacLinkActions (macconnect.swift, ORCH-4901): the picked folders live in Companion's Mac settings
// (MacLink's `settings.folders`, `macFolderRefusal` decides what can be picked); `mac.status` is answered by MacLink
// itself. Not there yet, so refused with a reason: the card for mac.tell ("no_card"), the person's list of apps
// ("app_not_in_list") and the front tab (`readsFrontTab`).

import AppKit
import CoreGraphics
import Foundation
import PDFKit
import ScreenCaptureKit

let macTextMax = 64 * 1024
let macFileMax = 25 * 1024 * 1024
let macListMax = 500
let macFindMax = 100
let macFindVisitMax = 20_000
let macPutKeep: TimeInterval = 86_400

/// What one action gives back: the status of mac.md §2.5, the result JSON and file (sealed later).
struct MacResult {
    var status: String  // done | refused | failed
    var json: [String: Any] = [:]
    var file = Data()
    var reason: String?

    static func done(_ j: [String: Any], _ f: Data = Data()) -> MacResult { MacResult(status: "done", json: j, file: f) }
    static func failed(_ why: String) -> MacResult { MacResult(status: "failed", reason: why) }
    static func refused(_ why: String) -> MacResult { MacResult(status: "refused", reason: why) }
}

// MARK: - names, the block list, folders (pure)

/// NFC and case-folded, the form every name is compared in.
func macFold(_ s: String) -> String {
    s.precomposedStringWithCanonicalMapping.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil)
        .precomposedStringWithCanonicalMapping
}

let macBlockedNames: Set<String> = ["library", "keychains", "1password", "bitwarden", "lastpass", "dashlane",
                                    "keepassxc", "enpass", "orch-tool", "applications",
                                    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"]
let macBlockedExtensions: Set<String> = ["kdbx", "kdb", "1pux", "1pif", "opvault", "agilekeychain", "keychain",
                                         "keychain-db", "psafe3", "pem", "key", "p12", "pfx", "ovpn", "mobileconfig",
                                         "p8", "ppk", "jks", "keystore", "gpg", "asc"]

/// True when one path component may never be touched: hidden (also .ssh, .aws, .env, .orch), a blocked folder
/// name or a password-manager or key file.
func macBlocked(_ component: String) -> Bool {
    let f = macFold(component)
    if f.isEmpty || f.hasPrefix(".") || f == "~" { return true }
    if macBlockedNames.contains(f) { return true }
    if let dot = f.lastIndex(of: "."), macBlockedExtensions.contains(String(f[f.index(after: dot)...])) { return true }
    return false
}

/// The parts of a relative path a helper gave, or nil when it is not a plain relative path.
func macRelParts(_ rel: String) -> [String]? {
    if rel.isEmpty { return [] }
    if rel.hasPrefix("/") || rel.hasPrefix("~") || rel.contains("\0") || rel.count > 1024 { return nil }
    let parts = rel.split(separator: "/", omittingEmptySubsequences: true).map(String.init)
    if parts.isEmpty || parts.contains(where: { $0 == "." || $0 == ".." || macBlocked($0) }) { return nil }
    return parts
}

func macRealPath(_ path: String) -> String? {
    guard let r = realpath(path, nil) else { return nil }
    defer { free(r) }
    return String(cString: r)
}

func macUnder(_ real: String, _ base: String) -> Bool { real == base || real.hasPrefix(base.hasSuffix("/") ? base : base + "/") }

/// A folder the person picked (Companion's MacFolder of ORCH-4451, by its id).
struct MacPickedFolder: Equatable {
    var id: String  // f_…
    var name: String
    var path: String
}

/// The real path of a picked folder, checked again at every action: a folder later swapped for a link to the
/// home folder, / or a folder holding home, or one now under a blocked name, is refused (review of ORCH-4452).
func macBaseOk(_ path: String, home: String = NSHomeDirectory()) -> String? {
    guard let real = macRealPath(path), let h = macRealPath(home) else { return nil }
    var dir: ObjCBool = false
    guard FileManager.default.fileExists(atPath: real, isDirectory: &dir), dir.boolValue else { return nil }
    if real == "/" || macUnder(h, real) { return nil }
    if real.split(separator: "/").map(String.init).contains(where: macBlocked) { return nil }
    return real
}

enum MacPathError: Error, Equatable { case bad, blocked, outside, alias, missing }

/// The real file a request names inside a picked folder: no aliases, no link out, nothing blocked on the way.
func macResolve(_ folder: MacPickedFolder, _ rel: String) -> Result<URL, MacPathError> {
    guard let parts = macRelParts(rel) else { return .failure(.blocked) }
    guard macRealPath(folder.path) != nil else { return .failure(.missing) }
    guard let base = macBaseOk(folder.path) else { return .failure(.blocked) }
    let full = parts.reduce(URL(fileURLWithPath: base, isDirectory: true)) { $0.appendingPathComponent($1) }
    guard let real = macRealPath(full.path) else { return .failure(.missing) }
    guard macUnder(real, base) else { return .failure(.outside) }
    let inside = real == base ? [] : real.dropFirst(base.count).split(separator: "/").map(String.init)
    if inside.contains(where: macBlocked) { return .failure(.blocked) }
    let u = URL(fileURLWithPath: real)
    if (try? u.resourceValues(forKeys: [.isAliasFileKey]).isAliasFile) == true { return .failure(.alias) }
    return .success(u)
}

/// Read a file through its open handle: the handle's own path (F_GETPATH) must still lie under the folder with
/// nothing blocked on the way (a folder swapped for a link between the check and the open lands nowhere else).
/// O_NONBLOCK: a pipe never hangs the action; at most `max` bytes are read even if the file grows.
func macReadChecked(_ url: URL, base: String, max: Int) -> Data? {
    let fd = open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
    guard fd >= 0 else { return nil }
    defer { close(fd) }
    var buf = [CChar](repeating: 0, count: Int(MAXPATHLEN))
    guard fcntl(fd, F_GETPATH, &buf) == 0 else { return nil }
    let at = String(cString: buf)
    guard let realBase = macBaseOk(base), macUnder(at, realBase), at != realBase else { return nil }
    if at.dropFirst(realBase.count).split(separator: "/").map(String.init).contains(where: macBlocked) { return nil }
    var st = stat()
    guard fstat(fd, &st) == 0, (st.st_mode & S_IFMT) == S_IFREG, Int(st.st_size) <= max else { return nil }
    let h = FileHandle(fileDescriptor: fd, closeOnDealloc: false)
    guard let got = try? h.read(upToCount: max + 1) else { return nil }
    let d = got
    return d.count <= max ? d : nil
}

func macNewId(_ prefix: String) -> String {
    let a = Array("0123456789abcdefghjkmnpqrstvwxyz")
    return prefix + String((0..<12).map { _ in a[Int.random(in: 0..<a.count)] })
}

// MARK: - what may open, what a put file is called, which links open (pure)

let macDocKinds: [String: String] = ["pdf": "pdf", "png": "picture", "jpg": "picture", "jpeg": "picture",
                                     "heic": "picture", "txt": "text", "md": "text", "csv": "text",
                                     "docx": "office", "xlsx": "office", "pptx": "office"]

/// The kind of a plain document that may be opened from orch, by its name AND its first bytes; nil for anything
/// else (programs, bundles, archives, installers, disk images, scripts, macro documents, shortcut files).
func macDocumentKind(name: String, head: Data) -> String? {
    let ext = (name as NSString).pathExtension.lowercased()
    guard let kind = macDocKinds[ext] else { return nil }
    let b = [UInt8](head.prefix(16))
    func starts(_ m: [UInt8]) -> Bool { b.count >= m.count && Array(b.prefix(m.count)) == m }
    switch ext {
    case "pdf": return starts([0x25, 0x50, 0x44, 0x46, 0x2D]) ? kind : nil
    case "png": return starts([0x89, 0x50, 0x4E, 0x47]) ? kind : nil
    case "jpg", "jpeg": return starts([0xFF, 0xD8, 0xFF]) ? kind : nil
    case "heic": return b.count >= 12 && Array(b[4..<8]) == Array("ftyp".utf8) ? kind : nil
    case "docx", "xlsx", "pptx": return starts([0x50, 0x4B, 0x03, 0x04]) ? kind : nil
    default:  // text: no NUL and valid UTF-8 at the start
        let probe = head.prefix(4096)
        if probe.contains(0) { return nil }
        return String(data: probe, encoding: .utf8) != nil || probe.count == 4096 ? kind : nil
    }
}

/// An Office file that can run or fetch something is refused even when its name says docx: macros
/// (vbaProject.bin), a template or data source from elsewhere (Word's settings.xml.rels holds attachedTemplate),
/// links to other workbooks (externalLink), Excel data connections and queries, embedded objects (oleObject,
/// embeddings/) and ActiveX. The zip keeps
/// its entry names uncompressed, so the names are found in the raw bytes (security review ORCH-4659 L5).
let macOfficeRisky = ["vbaProject.bin", "settings.xml.rels", "externalLink", "oleObject", "embeddings/", "activeX",
                      "connections.xml", "queryTable"]
func macHasMacros(_ data: Data) -> Bool {
    macOfficeRisky.contains { data.range(of: Data($0.utf8)) != nil }
}

/// The name a put file gets: no "/", ":", control or direction-changing characters, no leading dots, at most 120.
func macCleanPutName(_ name: String) -> String? {
    let bad = CharacterSet(charactersIn: "/:\\").union(.controlCharacters)
        .union(CharacterSet(charactersIn: "\u{200E}\u{200F}\u{202A}\u{202B}\u{202C}\u{202D}\u{202E}\u{2066}\u{2067}\u{2068}\u{2069}\u{200B}\u{FEFF}"))
    var s = String(String.UnicodeScalarView(name.precomposedStringWithCanonicalMapping.unicodeScalars.filter { !bad.contains($0) }))
    while s.hasPrefix(".") || s.hasPrefix(" ") { s.removeFirst() }
    s = s.trimmingCharacters(in: .whitespaces)
    if s.isEmpty || macBlocked(s) { return nil }
    return String(s.prefix(120))
}

/// A link that may open: https, a host, at most 2048, no spaces or control characters, no user part.
func macOpenableURL(_ s: String) -> URL? {
    guard s.count <= 2048, !s.unicodeScalars.contains(where: { $0.value < 33 || $0.value == 127 }),
          let c = URLComponents(string: s), c.scheme?.lowercased() == "https", let h = c.host, !h.isEmpty,
          c.user == nil, c.password == nil, let u = c.url else { return nil }
    return u
}

/// The whole link as it is opened, for the card: what stands behind the host can carry a file's words out. Letters
/// that look like others or are not seen come percent-encoded. "" when it may not open (it is refused then).
func macLinkWhole(_ s: String) -> String { macOpenableURL(s)?.absoluteString ?? "" }

/// The same link for one line of Activity: whole up to 200 characters, else its start and how long it was.
func macLinkLine(_ s: String) -> String {
    let u = macLinkWhole(s)
    return u.count <= 200 ? u : "\(u.prefix(200))… (\(u.count) characters)"
}

/// What the clipboard card shows of a text: lines, characters, and how many control characters (§3.2 cards).
func macClipboardSummary(_ text: String) -> (lines: Int, chars: Int, controls: Int) {
    let controls = text.unicodeScalars.filter { CharacterSet.controlCharacters.contains($0) && $0 != "\n" && $0 != "\t" }.count
    return (text.split(separator: "\n", omittingEmptySubsequences: false).count, text.count, controls)
}

/// Cut text to `max` UTF-8 bytes on a character boundary.
func macCut(_ s: String, _ max: Int) -> (String, Bool) {
    if s.utf8.count <= max { return (s, false) }
    var out = ""
    var n = 0
    for ch in s {
        let w = String(ch).utf8.count
        if n + w > max { break }
        out.append(ch)
        n += w
    }
    return (out, true)
}

func macISO(_ d: Date?) -> String {
    guard let d else { return "" }
    let f = ISO8601DateFormatter()
    f.formatOptions = [.withInternetDateTime]
    return f.string(from: d)
}

/// Apps whose windows never go into a picture or the list of what is open (password managers, Companion itself).
let macHiddenApps: Set<String> = ["com.1password.1password", "com.agilebits.onepassword7", "com.bitwarden.desktop",
                                  "com.apple.keychainaccess", "com.apple.Passwords", "com.lastpass.LastPass",
                                  "in.sinew.Enpass-Desktop", "org.keepassxc.keepassxc", "com.dashlane.Dashlane",
                                  "com.lastpass.lastpassmacdesktop", "com.dashlane.dashlanephonefinal", "me.proton.pass.electron",
                                  "me.proton.pass.catalyst", "com.markmcguill.strongbox", "com.markmcguill.strongbox.pro"]

/// Bundle ids are the same in any case.
func macHides(_ apps: Set<String>) -> (String?) -> Bool {
    let low = Set(apps.map { $0.lowercased() })
    return { low.contains(($0 ?? "").lowercased()) }
}

/// The marks password managers put on a copied password (nspasteboard.org): such a clipboard is never read.
let macConcealedTypes: Set<String> = ["org.nspasteboard.ConcealedType", "org.nspasteboard.TransientType"]
func macClipboardConcealed(_ types: [NSPasteboard.PasteboardType]) -> Bool {
    types.contains { macConcealedTypes.contains($0.rawValue) }
}

// MARK: - the files put on this Mac

/// macputs.json {"v":1,"puts":{put_id:{path,at}}}, 0600 in Companion's own folder: which file a later open_file
/// with `put_id` may open (a day long).
final class MacPuts {
    let home: URL
    init(home: URL) { self.home = home }

    func note(_ id: String, path: String, now: Date = Date()) {
        var puts = (readObject(home.appendingPathComponent("macputs.json"))?["puts"] as? [String: [String: Any]]) ?? [:]
        puts = puts.filter { now.timeIntervalSince1970 - (($0.value["at"] as? Double) ?? 0) < macPutKeep }
        puts[id] = ["path": path, "at": now.timeIntervalSince1970]
        if let d = try? JSONSerialization.data(withJSONObject: ["v": 1, "puts": puts], options: [.sortedKeys]) {
            try? FileManager.default.createDirectory(at: home, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            _ = writePrivate(home, "macputs.json", d)
        }
    }

    func path(_ id: String, now: Date = Date()) -> String? {
        guard let p = (readObject(home.appendingPathComponent("macputs.json"))?["puts"] as? [String: [String: Any]])?[id],
              now.timeIntervalSince1970 - ((p["at"] as? Double) ?? 0) < macPutKeep else { return nil }
        return p["path"] as? String
    }
}

// MARK: - the actions

/// One run of an allowed request. `tell` is the card of ORCH-4451 (text, answers, workspace name -> answer).
final class MacActions {
    let puts: MacPuts
    /// The folders the person picked and the apps that may be opened (Companion's Mac settings, ORCH-4451).
    var folders: () -> [MacPickedFolder]
    var apps: () -> [String]
    var hiddenApps: () -> Set<String> = { macHiddenApps }
    var tell: ((String, [String], String, @escaping (String?) -> Void) -> Void)?
    /// The front tab in mac.whats_open. Off: the text macOS shows for the Automation permission says Companion never
    /// reads the address of a page, and this would send it to the workspace.
    var readsFrontTab = false
    // What touches the screen, the clipboard and other apps; the self-test puts its own in.
    var openLink: (URL) -> Bool = macOpenInBrowser
    /// Open a document in the app with this bundle id (nil: the Mac's own choice).
    var openDocument: (URL, String?) -> Bool = macOpenDocument
    var reveal: (URL) -> Void = { NSWorkspace.shared.activateFileViewerSelecting([$0]) }
    var pasteboard: () -> NSPasteboard = { .general }
    var mayTakePicture: () -> Bool = { CGPreflightScreenCaptureAccess() }  // looks only, never asks
    var takePicture: (([String: Any], @escaping (MacResult) -> Void) -> Void)?
    var lookAtOpen: (() -> MacResult)?
    var downloads = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Downloads")

    init(puts: MacPuts, folders: @escaping () -> [MacPickedFolder], apps: @escaping () -> [String] = { [] }) {
        self.puts = puts
        self.folders = folders
        self.apps = apps
    }

    func run(_ action: String, _ args: [String: Any], workspaceName: String, done: @escaping (MacResult) -> Void) {
        switch action {
        case "mac.screenshot":
            guard mayTakePicture() else { return done(.failed("no_screen_permission")) }
            if let takePicture { takePicture(args, done) } else { screenshot(args, done) }
        case "mac.whats_open": done(lookAtOpen?() ?? whatsOpen())
        case "mac.open_url": done(openURL(args))
        case "mac.open_file": done(openFile(args))
        case "mac.files_list": done(filesList(args))
        case "mac.files_find": done(filesFind(args))
        case "mac.files_read": done(filesRead(args))
        case "mac.files_get": done(filesGet(args))
        case "mac.files_put": done(.failed("no_file"))  // needs the file: runPut
        case "mac.clipboard_set": done(clipboardSet(args))
        case "mac.clipboard_get": done(clipboardGet())
        case "mac.tell": tellMe(args, workspaceName, done)
        default: done(.failed("unknown_action"))
        }
    }

    // ---- files
    private func folder(_ args: [String: Any]) -> MacPickedFolder? {
        guard let id = args["folder"] as? String else { return nil }
        return folders().first { $0.id == id }
    }

    private func refusedPath(_ e: MacPathError) -> MacResult {
        switch e {
        case .missing: return .failed("not_found")
        case .alias: return .refused("alias")
        default: return .refused("blocked_path")
        }
    }

    func filesList(_ args: [String: Any]) -> MacResult {
        if args["folder"] == nil {  // which folders the person picked
            return .done(["items": folders().map { ["folder": $0.id, "name": $0.name] }])
        }
        guard let f = folder(args) else { return .refused("unknown_folder") }
        switch macResolve(f, args["path"] as? String ?? "") {
        case .failure(let e): return refusedPath(e)
        case .success(let dir):
            let keys: [URLResourceKey] = [.isDirectoryKey, .fileSizeKey, .contentModificationDateKey, .isSymbolicLinkKey, .isAliasFileKey]
            guard let items = try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: keys, options: []) else {
                return .failed("not_a_folder")
            }
            var out: [[String: Any]] = []
            for u in items.sorted(by: { $0.lastPathComponent < $1.lastPathComponent }) where !macBlocked(u.lastPathComponent) {
                let v = try? u.resourceValues(forKeys: Set(keys))
                if v?.isSymbolicLink == true || v?.isAliasFile == true { continue }
                out.append(["name": u.lastPathComponent, "kind": v?.isDirectory == true ? "folder" : "file",
                            "size": v?.fileSize ?? 0, "modified": macISO(v?.contentModificationDate)])
                if out.count >= macListMax { break }
            }
            return .done(["items": out])
        }
    }

    func filesFind(_ args: [String: Any]) -> MacResult {
        guard let f = folder(args) else { return .refused("unknown_folder") }
        guard let base = macBaseOk(f.path) else { return .refused("blocked_path") }
        let words = macFold(args["words"] as? String ?? "").split(separator: " ").map(String.init).filter { !$0.isEmpty }
        if words.isEmpty { return .failed("no_words") }
        let keys: [URLResourceKey] = [.isDirectoryKey, .fileSizeKey, .isSymbolicLinkKey, .isAliasFileKey]
        guard let en = FileManager.default.enumerator(at: URL(fileURLWithPath: base), includingPropertiesForKeys: keys,
                                                      options: [.skipsHiddenFiles, .skipsPackageDescendants]) else {
            return .failed("not_a_folder")
        }
        var out: [[String: Any]] = []
        var seen = 0
        while let u = en.nextObject() as? URL, seen < macFindVisitMax, out.count < macFindMax {
            seen += 1
            let v = try? u.resourceValues(forKeys: Set(keys))
            if macBlocked(u.lastPathComponent) || v?.isSymbolicLink == true || v?.isAliasFile == true {
                if v?.isDirectory == true { en.skipDescendants() }
                continue
            }
            if v?.isDirectory == true { continue }
            let n = macFold(u.lastPathComponent)
            if words.allSatisfy({ n.contains($0) }) {
                out.append(["path": String(u.path.dropFirst(base.count + 1)), "size": v?.fileSize ?? 0])
            }
        }
        return .done(["items": out])
    }

    func filesRead(_ args: [String: Any]) -> MacResult {
        guard let f = folder(args) else { return .refused("unknown_folder") }
        switch macResolve(f, args["path"] as? String ?? "") {
        case .failure(let e): return refusedPath(e)
        case .success(let u):
            guard let data = macReadChecked(u, base: f.path, max: macFileMax) else { return .failed("not_readable") }
            let name = u.lastPathComponent
            switch macDocumentKind(name: name, head: data.prefix(4096)) {
            case "text":
                let (t, cut) = macCut(String(decoding: data, as: UTF8.self), macTextMax)
                return .done(["name": name, "text": t, "cut": cut])
            case "pdf":
                let (t, cut) = macCut(PDFDocument(data: data)?.string ?? "", macTextMax)
                return .done(["name": name, "text": t, "cut": cut])
            case "picture": return .done(["name": name], data)
            default: return .refused("not_readable_kind")
            }
        }
    }

    func filesGet(_ args: [String: Any]) -> MacResult {
        guard let f = folder(args) else { return .refused("unknown_folder") }
        switch macResolve(f, args["path"] as? String ?? "") {
        case .failure(let e): return refusedPath(e)
        case .success(let u):
            guard let data = macReadChecked(u, base: f.path, max: macFileMax) else { return .failed("too_big_or_not_a_file") }
            return .done(["name": u.lastPathComponent, "size": data.count], data)
        }
    }

    /// files_put: the file goes into Downloads/From orch under a cleaned, unused name, with the quarantine mark.
    func runPut(_ args: [String: Any], file: Data) -> MacResult {
        guard file.count <= macFileMax else { return .refused("too_big") }
        guard let name = macCleanPutName(args["name"] as? String ?? "") else { return .refused("bad_name") }
        let dir = downloads.appendingPathComponent("From orch", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let stem = (name as NSString).deletingPathExtension, ext = (name as NSString).pathExtension
        var target = dir.appendingPathComponent(name)
        var i = 2
        while FileManager.default.fileExists(atPath: target.path), i < 100 {
            target = dir.appendingPathComponent(ext.isEmpty ? "\(stem) (\(i))" : "\(stem) (\(i)).\(ext)")
            i += 1
        }
        let fd = open(target.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { return .failed("cannot_write") }
        let h = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        // the mark first, on the open file: never a file from orch without it
        let q = String(format: "0081;%08x;orch Companion;", Int(Date().timeIntervalSince1970))
        guard q.withCString({ fsetxattr(fd, "com.apple.quarantine", $0, strlen($0), 0, 0) }) == 0 else {
            try? FileManager.default.removeItem(at: target)
            return .failed("cannot_write")
        }
        do { try h.write(contentsOf: file); try h.close() } catch {
            try? FileManager.default.removeItem(at: target)  // no half file (a full disk)
            return .failed("cannot_write")
        }
        let id = macNewId("p_")
        puts.note(id, path: target.path)
        return .done(["put_id": id, "path": "Downloads/From orch/" + target.lastPathComponent])
    }

    // ---- opening
    func openURL(_ args: [String: Any]) -> MacResult {
        guard let u = macOpenableURL(args["url"] as? String ?? "") else { return .refused("not_https") }
        return openLink(u) ? .done(["opened": true]) : .failed("not_opened")
    }

    func openFile(_ args: [String: Any]) -> MacResult {
        if let id = args["put_id"] as? String {
            guard let p = puts.path(id), let real = macRealPath(p),
                  macUnder(real, downloads.appendingPathComponent("From orch").path) || macUnder(real, macRealPath(downloads.appendingPathComponent("From orch").path) ?? "/nonexistent"),
                  let data = FileManager.default.contents(atPath: real) else { return .refused("unknown_put") }
            // no Office files: what they fetch from elsewhere is named in compressed parts `macHasMacros` cannot see
            guard let kind = macDocumentKind(name: real, head: data.prefix(4096)), kind != "office" else {
                return .refused("not_a_plain_document")
            }
            let app: String? = kind == "pdf" || kind == "picture" ? "com.apple.Preview" : kind == "text" ? "com.apple.TextEdit" : nil
            return openDocument(URL(fileURLWithPath: real), app) ? .done(["opened": true]) : .failed("not_opened")
        }
        if let app = args["app"] as? String {
            guard apps().contains(app), let appURL = NSWorkspace.shared.urlForApplication(withBundleIdentifier: app) else {
                return .refused("app_not_in_list")
            }
            NSWorkspace.shared.openApplication(at: appURL, configuration: NSWorkspace.OpenConfiguration())
            return .done(["opened": true])
        }
        if let r = args["reveal"] as? [String: Any], let f = folder(r) {
            switch macResolve(f, r["path"] as? String ?? "") {
            case .failure(let e): return refusedPath(e)
            case .success(let u):
                reveal(u)
                return .done(["opened": true])
            }
        }
        return .failed("bad_args")
    }

    // ---- clipboard
    func clipboardSet(_ args: [String: Any]) -> MacResult {
        guard let t = args["text"] as? String, !t.isEmpty, t.utf8.count <= macTextMax else { return .refused("bad_text") }
        let pb = pasteboard()
        pb.clearContents()
        return pb.setString(t, forType: .string) ? .done(["done": true]) : .failed("not_set")
    }

    func clipboardGet() -> MacResult { Self.readClipboard(pasteboard()) }

    static func readClipboard(_ pb: NSPasteboard) -> MacResult {
        let change = pb.changeCount
        if macClipboardConcealed((pb.types ?? []) + (pb.pasteboardItems ?? []).flatMap(\.types)) { return .refused("concealed") }
        let t = pb.string(forType: .string) ?? ""
        guard pb.changeCount == change else { return .failed("changed") }  // copied just now: its marks were not looked at
        let (s, cut) = macCut(t, macTextMax)
        return .done(["text": s, "cut": cut])
    }

    // ---- tell me
    func tellMe(_ args: [String: Any], _ ws: String, _ done: @escaping (MacResult) -> Void) {
        guard let text = args["text"] as? String, (1...500).contains(text.count) else { return done(.refused("bad_text")) }
        let options = (args["options"] as? [String]) ?? []
        if !options.isEmpty && !(2...4).contains(options.count) { return done(.refused("bad_options")) }
        guard let tell else { return done(.failed("no_card")) }
        tell(text, options, ws) { answer in done(.done(answer.map { ["answer": $0] } ?? [:])) }
    }

    // ---- what is open
    func whatsOpen() -> MacResult {
        let hidden = macHides(hiddenApps())
        let front = NSWorkspace.shared.frontmostApplication
        var titles: [String: [String]] = [:]
        let info = (CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]) ?? []
        for w in info where (w[kCGWindowLayer as String] as? Int) == 0 {
            guard let pid = w[kCGWindowOwnerPID as String] as? pid_t,
                  let app = NSRunningApplication(processIdentifier: pid), !hidden(app.bundleIdentifier),
                  app.bundleIdentifier != Bundle.main.bundleIdentifier else { continue }
            let t = (w[kCGWindowName as String] as? String) ?? ""
            if !t.isEmpty { titles[app.localizedName ?? "", default: []].append(String(t.prefix(200))) }
        }
        let apps = NSWorkspace.shared.runningApplications
            .filter { $0.activationPolicy == .regular && !hidden($0.bundleIdentifier) && $0.bundleIdentifier != Bundle.main.bundleIdentifier }
            .prefix(60)
            .map { a -> [String: Any] in ["name": a.localizedName ?? "", "windows": Array((titles[a.localizedName ?? ""] ?? []).prefix(20))] }
        var out: [String: Any] = ["front_app": hidden(front?.bundleIdentifier) ? "" : (front?.localizedName ?? ""), "apps": apps]
        if readsFrontTab, let b = front?.bundleIdentifier, let tab = macFrontTab(b) { out["front_tab"] = tab }
        return .done(out)
    }

    // ---- screenshot
    func screenshot(_ args: [String: Any], _ done: @escaping (MacResult) -> Void) {
        let target = args["target"] as? String ?? "window"
        let hidden = macHides(hiddenApps().union([Bundle.main.bundleIdentifier ?? "io.severin.orch.companion"]))
        let frontBundle = NSWorkspace.shared.frontmostApplication?.bundleIdentifier
        Task {
            do {
                let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
                let filter: SCContentFilter
                var size = CGSize.zero
                switch target {
                case "display":
                    let n = (args["display"] as? Int) ?? 1
                    guard n >= 1, n <= content.displays.count else { return done(.failed("no_such_display")) }
                    let d = content.displays[n - 1]
                    let skip = content.applications.filter { hidden($0.bundleIdentifier) }
                    filter = SCContentFilter(display: d, excludingApplications: skip, exceptingWindows: [])
                    size = CGSize(width: d.width, height: d.height)
                default:
                    let want: String?
                    if target == "app" {
                        let name = macFold(args["app"] as? String ?? "")
                        want = content.applications.first { macFold($0.applicationName) == name }?.bundleIdentifier
                    } else {
                        want = frontBundle
                    }
                    guard let b = want, !hidden(b),
                          let w = content.windows.first(where: { $0.owningApplication?.bundleIdentifier == b && $0.windowLayer == 0 && $0.isOnScreen })
                    else { return done(.failed("no_window")) }
                    filter = SCContentFilter(desktopIndependentWindow: w)
                    size = w.frame.size
                }
                let cfg = SCStreamConfiguration()
                let scale = NSScreen.main?.backingScaleFactor ?? 2
                cfg.width = Int(size.width * scale)
                cfg.height = Int(size.height * scale)
                cfg.showsCursor = false
                let img = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: cfg)
                guard let png = NSBitmapImageRep(cgImage: img).representation(using: .png, properties: [:]) else {
                    return done(.failed("no_picture"))
                }
                if png.count > macFileMax { return done(.failed("too_big")) }
                done(.done(["name": "screenshot.png", "width": img.width, "height": img.height], png))
            } catch {
                done(.failed("capture_failed"))
            }
        }
    }
}

/// Open a link in the default browser itself: opened without naming it, macOS may hand the link to another app.
func macOpenInBrowser(_ u: URL) -> Bool {
    guard let any = URL(string: "https://example.com"), let browser = NSWorkspace.shared.urlForApplication(toOpen: any) else { return false }
    NSWorkspace.shared.open([u], withApplicationAt: browser, configuration: NSWorkspace.OpenConfiguration())
    return true
}

func macOpenDocument(_ u: URL, _ app: String?) -> Bool {
    if let app, let appURL = NSWorkspace.shared.urlForApplication(withBundleIdentifier: app) {
        NSWorkspace.shared.open([u], withApplicationAt: appURL, configuration: NSWorkspace.OpenConfiguration())
        return true
    }
    return NSWorkspace.shared.open(u)
}

/// One second for a browser's answer, not the system's two minutes: this runs on the thread that also handles Stop.
/// One script asks for both, so a slow browser is waited for once.
func macTabAnswer(_ line: String) -> (String, String)? {
    var err: NSDictionary?
    guard let d = NSAppleScript(source: "with timeout of 1 second\n\(line)\nend timeout")?.executeAndReturnError(&err),
          d.numberOfItems == 2 else { return nil }
    return (d.atIndex(1)?.stringValue ?? "", d.atIndex(2)?.stringValue ?? "")
}

/// The front tab of a browser: title and address (Automation permission; Firefox has no AppleScript for tabs).
func macFrontTab(_ bundle: String) -> [String: String]? {
    let browsers = ["com.apple.Safari", "com.google.Chrome", "com.microsoft.edgemac", "com.brave.Browser", "company.thebrowser.Browser"]
    guard browsers.contains(bundle), !NSRunningApplication.runningApplications(withBundleIdentifier: bundle).isEmpty else { return nil }
    let what = bundle == "com.apple.Safari" ? "{name, URL} of current tab of front window" : "{title, URL} of active tab of front window"
    guard let (title, url) = macTabAnswer("tell application id \"\(bundle)\" to if (count of windows) > 0 then get \(what)") else { return nil }
    return ["title": String(title.prefix(300)), "url": String(url.prefix(2048))]
}

// MARK: - selftest

func macActionsSelftest() -> Int {
    var failed = 0
    func check(_ ok: Bool, _ what: String) { if !ok { failed += 1; print("FAIL mac: \(what)") } }
    // names and the block list, case-folded and NFC
    for n in [".ssh", ".SSH", "Library", "LIBRARY", "Keychains", "vault.kdbx", "Vault.KDBX", ".env", ".orch", "id.pem",
              "L\u{0130}brary".lowercased() == "library" ? "library" : "Library", "1Password"] {
        check(macBlocked(n), "\(n) is blocked")
    }
    for n in ["Offer.pdf", "Clients", "notes.txt", "Q4 report.xlsx"] { check(!macBlocked(n), "\(n) is fine") }
    check(macFold("Cafe\u{0301}") == macFold("Café"), "NFC folding")
    check(macRelParts("../x") == nil && macRelParts("/etc") == nil && macRelParts("a/.git/x") == nil && macRelParts("~/x") == nil,
          "bad relative paths")
    check(macRelParts("a/b.txt") == ["a", "b.txt"] && macRelParts("") == [], "good relative paths")
    // a real folder with a link out, a hidden file and a blocked folder
    let tmp = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("macsel-\(UUID().uuidString)")
    let base = tmp.appendingPathComponent("Clients")
    let outside = tmp.appendingPathComponent("Secret")
    try? FileManager.default.createDirectory(at: base.appendingPathComponent("Helvetia"), withIntermediateDirectories: true)
    try? FileManager.default.createDirectory(at: outside, withIntermediateDirectories: true)
    try? FileManager.default.createDirectory(at: base.appendingPathComponent("Library"), withIntermediateDirectories: true)
    try? Data("offer".utf8).write(to: base.appendingPathComponent("Helvetia/offer.txt"))
    try? Data("pw".utf8).write(to: outside.appendingPathComponent("pw.txt"))
    try? Data("x".utf8).write(to: base.appendingPathComponent(".hidden"))
    try? FileManager.default.createSymbolicLink(at: base.appendingPathComponent("out"), withDestinationURL: outside)
    try? FileManager.default.createSymbolicLink(at: base.appendingPathComponent("innerlink.txt"),
                                                withDestinationURL: base.appendingPathComponent("Helvetia/offer.txt"))
    let f = MacPickedFolder(id: "f_test", name: "Clients", path: base.path)
    if case .success(let u) = macResolve(f, "Helvetia/offer.txt") {
        check(macReadChecked(u, base: base.path, max: 100) == Data("offer".utf8), "read through the handle")
    } else { check(false, "a plain file resolves") }
    check(macResolve(f, "out/pw.txt") == .failure(.outside), "a link out is refused")
    check(macResolve(f, ".hidden") == .failure(.blocked), "a hidden file is refused")
    check(macResolve(f, "Library") == .failure(.blocked), "Library is refused")
    check(macResolve(f, "nothere.txt") == .failure(.missing), "a missing file")
    if case .success = macResolve(f, "innerlink.txt") {} else { check(false, "a link inside the folder is fine") }
    let home = NSHomeDirectory()
    check(macBaseOk(home) == nil && macBaseOk("/") == nil && macBaseOk((home as NSString).deletingLastPathComponent) == nil,
          "home, / and a folder holding home are refused at every action")
    check(macBaseOk(base.path) != nil && macBaseOk(base.appendingPathComponent("Library").path) == nil, "a plain folder, not Library")
    let swapped = tmp.appendingPathComponent("Swapped")
    try? FileManager.default.createSymbolicLink(at: swapped, withDestinationURL: URL(fileURLWithPath: home))
    check(macResolve(MacPickedFolder(id: "f_swap", name: "Swapped", path: swapped.path), "") == .failure(.blocked),
          "a picked folder swapped for a link to home is refused")
    let a = MacActions(puts: MacPuts(home: tmp.appendingPathComponent("support")), folders: { [f] })
    do {
        let id = f.id
        let l = a.filesList(["folder": id])
        let names = ((l.json["items"] as? [[String: Any]]) ?? []).compactMap { $0["name"] as? String }
        check(l.status == "done" && names.contains("Helvetia") && !names.contains(".hidden") && !names.contains("Library")
              && !names.contains("out"), "the list leaves hidden, blocked and linked items out: \(names)")
        let found = a.filesFind(["folder": id, "words": "OFFER"])
        check(((found.json["items"] as? [[String: Any]]) ?? []).compactMap { $0["path"] as? String } == ["Helvetia/offer.txt"],
              "find by name words: \(found.json)")
        let r = a.filesRead(["folder": id, "path": "Helvetia/offer.txt"])
        check(r.status == "done" && r.json["text"] as? String == "offer", "read a text file")
        check(a.filesGet(["folder": id, "path": "out/pw.txt"]).status == "refused", "get through a link out is refused")
        check(a.filesList([:]).json["items"] != nil, "no folder: the picked folders")
    }
    check(a.filesGet(["folder": "f_nope", "path": "x"]).reason == "unknown_folder", "an unknown folder id")
    // put and open: only plain documents, never in the same request
    a.downloads = tmp.appendingPathComponent("Downloads")
    let put = a.runPut(["name": "../.evil\u{202E}fdp.app"], file: Data("x".utf8))
    let putPath = put.json["path"] as? String ?? ""
    check(put.status == "done" && !putPath.contains("..") && !putPath.contains("\u{202E}") && putPath.hasPrefix("Downloads/From orch/"),
          "a put name is cleaned: \(putPath)")
    var q = [CChar](repeating: 0, count: 128)
    let full = tmp.appendingPathComponent(putPath).path
    check(getxattr(full, "com.apple.quarantine", &q, 128, 0, 0) > 0, "a put file has the quarantine mark")
    if let id = put.json["put_id"] as? String {
        check(a.openFile(["put_id": id]).reason == "not_a_plain_document", "an app-named file does not open")
    }
    check(macDocumentKind(name: "a.pdf", head: Data("%PDF-1.7".utf8)) == "pdf", "pdf")
    check(macDocumentKind(name: "a.pdf", head: Data("MZ".utf8)) == nil, "a pdf name with other bytes")
    check(macDocumentKind(name: "a.docm", head: Data([0x50, 0x4B, 3, 4])) == nil, "a macro document")
    for n in ["x.app", "x.command", "x.terminal", "x.webloc", "x.inetloc", "x.fileloc", "x.zip", "x.dmg", "x.pkg", "x.sh", "x.shortcut"] {
        check(macDocumentKind(name: n, head: Data("hello".utf8)) == nil, "\(n) never opens")
    }
    check(macDocumentKind(name: "a.md", head: Data("# hi".utf8)) == "text", "markdown")
    check(macHasMacros(Data("PK..word/vbaProject.bin..".utf8)), "macros inside a docx")
    check(macHasMacros(Data("PK..word/_rels/settings.xml.rels..".utf8)), "a template from elsewhere in a docx")
    check(macHasMacros(Data("PK..xl/externalLinks/externalLink1.xml..".utf8)), "a link to another workbook")
    check(macHasMacros(Data("PK..word/embeddings/oleObject1.bin..".utf8)), "an embedded object")
    check(macHasMacros(Data("PK..xl/connections.xml..".utf8)), "an Excel data connection")
    check(!macHasMacros(Data("PK..word/document.xml..word/_rels/document.xml.rels..".utf8)), "a plain docx opens")
    check(macCleanPutName("...") == nil && macCleanPutName("a/b:c.pdf") == "abc.pdf", "put names")
    // links
    check(macOpenableURL("https://github.com/x/pull/1") != nil, "https opens")
    check(macOpenableURL("shortcuts://run-shortcut?name=Backup") == nil && macOpenableURL("SHORTCUTS://x-callback-url/run-shortcut?name=Backup") == nil,
          "a link never runs a Shortcut (ORCH-4667)")
    for u in ["http://x.example", "file:///etc/passwd", "smb://srv/share", "https://user:pw@x.example", "https://x.example/a b",
              "javascript:alert(1)", "https://", "https://x.example/\u{0007}"] {
        check(macOpenableURL(u) == nil, "\(u) does not open")
    }
    let s = macClipboardSummary("line1\nline2\u{001B}[31m")
    check(s.lines == 2 && s.controls == 1, "clipboard summary \(s)")
    let hides = macHides(macHiddenApps)
    check(hides("com.Bitwarden.Desktop") && hides("com.lastpass.lastpassmacdesktop") && !hides("com.apple.Safari") && !hides(nil), "hidden apps in any case")
    check(macHiddenApps.allSatisfy(macIsNeverListed), "a hidden app is never in a session either")
    for n in ["AuthKey.p8", "id_ed25519", "server.jks", "secret.gpg"] { check(macBlocked(n), "\(n) is a key") }
    check(macCut("äöü", 4) == ("äö", true), "cut on a character boundary")
    try? FileManager.default.removeItem(at: tmp)
    if failed == 0 { print("ok   mac actions: folders, block list, put and open, links, clipboard") }
    return failed
}
