import AppKit
import Foundation

// orch Companion: the ask card for a workspace's request to use this Mac (ORCH-4451, draft B, design note ORCH-4449
// §5 and challenge points 11/12).
//
// The same floating, non-activating card as the record question: it never takes the focus (a key press meant for
// another app never answers it), it has no default button and no Return or Esc answer, and Allow is grey for the
// first second so a click that was already on its way does not land on it. It names the workspace with the four
// characters of its check, the ticket and the exact folder and path or web host. A screenshot is shown first with
// Send / Don't send. Several cards stack downwards; no answer in 5 minutes counts as No (MacLink's timer).

/// The card's question for an action ("Read a file on this Mac?").
func macCardQuestion(_ a: MacAsk) -> String {
    switch a.action {
    case "mac.status": return "Say whether you are at the Mac?"
    case "mac.screenshot": return a.preview != nil ? "Send this picture?" : "Take a screenshot of \(a.what.isEmpty ? "the front window" : a.what)?"
    case "mac.whats_open": return "Tell which apps and windows are open?"
    case "mac.open_url": return "Open a link?"
    case "mac.open_file": return a.opens == "app" ? "Open an app on this Mac?" : a.opens == "reveal" ? "Show a file in Finder?" : "Open a file on this Mac?"
    case "mac.files_list": return "List the files in a folder?"
    case "mac.files_find": return "Find files on this Mac?"
    case "mac.files_read": return "Read a file on this Mac?"
    case "mac.files_get": return "Copy a file from this Mac to the ticket?"
    case "mac.files_put": return "Put a file on this Mac?"
    case "mac.clipboard_set": return "Put text on the clipboard?"
    case "mac.clipboard_get": return "Read the clipboard?"
    case "mac.tell": return "Show a message from a helper?"
    case "mac.session": return "Let a helper use your mouse and keyboard?"
    default: return "Use this Mac?"
    }
}

/// The card's rows: From, Ticket and the exact target ("Folder" + "File", "Link", "What").
func macCardRows(_ a: MacAsk) -> [(String, String)] {
    var rows: [(String, String)] = [(a.preview != nil ? "To" : "From", macWorkspaceLabel(a.wsName, a.wsShort))]
    if !a.ticket.isEmpty || !a.ticketTitle.isEmpty {
        rows.append(("Ticket", a.ticketTitle.isEmpty ? a.ticket : "“\(a.ticketTitle)”"))
    }
    if a.preview != nil { return rows }
    switch a.action {
    case "mac.open_file" where a.opens != "reveal": rows.append((a.opens == "app" ? "App" : "File", a.what))
    case "mac.files_list", "mac.files_find", "mac.files_read", "mac.files_get", "mac.open_file":
        let parts = a.what.components(separatedBy: " › ")
        rows.append(("Folder", parts.first ?? a.what))
        if parts.count > 1 { rows.append((a.action == "mac.files_find" ? "Words" : "File", parts.dropFirst().joined(separator: " › "))) }
    case "mac.open_url": rows.append(("Link", a.what))
    case "mac.files_put": rows.append(("Goes to", a.what))
    case "mac.clipboard_set": rows.append(("Text", a.what))
    case "mac.session":
        // ORCH-4580: the apps by the name and place Launch Services knows, never the helper's words
        guard let x = a.session else { break }
        rows.append(("For", "\(x.minutes) minutes. Any move of yours stops it."))
        for b in x.apps {
            let place = NSWorkspace.shared.urlForApplication(withBundleIdentifier: b).map { ($0.path as NSString).deletingLastPathComponent }
            rows.append(("App", place.map { "\(macAppName(b)) (\($0))" } ?? "\(b) (not on this Mac)"))
            if macMacroApps.contains(b) { rows.append(("", "\(macAppName(b)) can run macros.")) }
        }
        if !x.sites.isEmpty { rows.append(("Sites", x.sites.joined(separator: ", "))) }
        if !x.why.isEmpty { rows.append(("Why", x.why)) }
    case "mac.screenshot": rows.append(("What", "\(a.what.prefix(1).uppercased() + a.what.dropFirst()). You see the picture before it is sent."))
    default: if !a.what.isEmpty { rows.append(("What", a.what)) }
    }
    return rows
}

/// Never key: no key press (Return, Space, Esc) can reach its buttons; only a click answers it.
final class MacCardWindow: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

final class MacCards: NSObject {
    private var panels: [(id: String, panel: MacCardWindow)] = []
    private var allowButtons: [String: [NSButton]] = [:]  // request id -> its Allow buttons
    /// Opens the Rules tab ("Change the rule…").
    var onChangeRule: (() -> Void)?
    static let width: CGFloat = 400
    /// The time Allow stays grey (design note: 1 s).
    var delay: TimeInterval = 1

    func show(_ a: MacAsk, answer: @escaping (MacAnswer) -> Void) {
        // a picture that cannot be shown is never offered to send
        if let png = a.preview, NSImage(data: Data(png)) == nil { answer(.no); return }
        let p = make(a, answer: { [weak self] ans in self?.close(a.request); answer(ans) })
        panels.append((a.request, p))
        place()
        arm(a.request)
        p.orderFrontRegardless()
    }

    func close(_ id: String) {
        guard let i = panels.firstIndex(where: { $0.id == id }) else { return }
        panels[i].panel.close()
        panels.remove(at: i)
        allowButtons[id] = nil
        armGen[id] = nil
        place()
    }

    /// Stacks the cards downwards. A card that moves (another one above it closed) greys its Allow again for the
    /// full delay, so a click meant for the card that was there cannot land on Allow (security review, 20 Dec).
    private func place() {
        guard let screen = NSScreen.main else { return }
        let f = screen.visibleFrame
        var top = f.maxY - 8
        for (id, p) in panels {
            let origin = NSPoint(x: f.maxX - p.frame.width - 12, y: top - p.frame.height)
            if p.isVisible, p.frame.origin != origin { arm(id) }
            p.setFrameOrigin(origin)
            top -= p.frame.height + 8
        }
    }

    private var armGen: [String: Int] = [:]
    private func arm(_ id: String) {
        guard let buttons = allowButtons[id] else { return }
        buttons.forEach { $0.isEnabled = false }
        let g = (armGen[id] ?? 0) + 1
        armGen[id] = g
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in
            guard self?.armGen[id] == g else { return }
            buttons.forEach { $0.isEnabled = true }
        }
    }

    func make(_ a: MacAsk, answer: @escaping (MacAnswer) -> Void, armed: Bool = false) -> MacCardWindow {
        let p = MacCardWindow(contentRect: NSRect(x: 0, y: 0, width: Self.width, height: 200),
                           styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        p.level = .floating
        p.isFloatingPanel = true
        p.hidesOnDeactivate = false
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = true
        p.sharingType = .none
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        let bg = NSVisualEffectView()
        bg.material = .hudWindow
        bg.state = .active
        bg.blendingMode = .behindWindow
        bg.wantsLayer = true
        bg.layer?.cornerRadius = 16
        bg.layer?.masksToBounds = true
        p.contentView = bg

        let head = NSTextField(labelWithString: "ORCH COMPANION")
        head.font = .systemFont(ofSize: 10, weight: .semibold)
        head.textColor = .secondaryLabelColor
        let icon = NSImageView(image: NSImage(systemSymbolName: macCardSymbol(a.action), accessibilityDescription: nil) ?? NSImage())
        icon.contentTintColor = .labelColor
        let q = NSTextField(wrappingLabelWithString: macCardQuestion(a))
        q.font = .systemFont(ofSize: 14, weight: .semibold)
        q.preferredMaxLayoutWidth = Self.width - 70
        let title = NSStackView(views: [icon, q])
        title.spacing = 8
        title.alignment = .firstBaseline
        var parts: [NSView] = [head, title]

        if let png = a.preview, let img = NSImage(data: Data(png)) {
            let iv = NSImageView(image: img)
            iv.imageScaling = .scaleProportionallyUpOrDown
            iv.wantsLayer = true
            iv.layer?.cornerRadius = 6
            iv.layer?.masksToBounds = true
            iv.translatesAutoresizingMaskIntoConstraints = false
            let ratio = img.size.width > 0 ? img.size.height / img.size.width : 0.6
            iv.widthAnchor.constraint(equalToConstant: Self.width - 32).isActive = true
            iv.heightAnchor.constraint(equalToConstant: min(260, (Self.width - 32) * ratio)).isActive = true
            parts.append(iv)
        }

        // the facts as rows
        let grid = NSGridView(views: macCardRows(a).map { k, v in
            let kl = NSTextField(labelWithString: k)
            kl.font = .systemFont(ofSize: 11)
            kl.textColor = .secondaryLabelColor
            let vl = NSTextField(wrappingLabelWithString: v)
            vl.font = k == "Folder" || k == "File" || k == "Goes to" ? .monospacedSystemFont(ofSize: 11, weight: .regular)
                : .systemFont(ofSize: 11, weight: k == "From" || k == "To" ? .semibold : .regular)
            vl.preferredMaxLayoutWidth = Self.width - 120
            vl.isSelectable = false
            return [kl, vl]
        })
        grid.rowSpacing = 6
        grid.columnSpacing = 12
        grid.column(at: 0).width = 56
        if a.nameChanged {
            let warn = NSTextField(wrappingLabelWithString: "This workspace has a new name since you checked it.")
            warn.font = .systemFont(ofSize: 11)
            warn.textColor = .systemOrange
            warn.preferredMaxLayoutWidth = Self.width - 40
            parts.append(warn)
        }
        let gridBox = NSBox()
        gridBox.boxType = .custom
        gridBox.cornerRadius = 8
        gridBox.borderWidth = 0
        gridBox.fillColor = NSColor.white.withAlphaComponent(0.06)
        gridBox.contentViewMargins = NSSize(width: 10, height: 8)
        gridBox.contentView = grid
        gridBox.translatesAutoresizingMaskIntoConstraints = false
        gridBox.widthAnchor.constraint(equalToConstant: Self.width - 32).isActive = true
        parts.append(gridBox)
        if !a.text.isEmpty {
            // the whole text or link, never only its start (challenge point 11); the engine refuses control and
            // invisible characters and more than 1024 characters of text (2048 of a link) before a card is shown
            let tv = NSTextView()
            tv.string = a.text
            tv.font = .monospacedSystemFont(ofSize: 11, weight: .regular)
            tv.isEditable = false
            tv.isSelectable = false
            tv.drawsBackground = false
            tv.textContainerInset = NSSize(width: 6, height: 6)
            tv.textContainer?.widthTracksTextView = true
            let sc = NSScrollView()
            sc.documentView = tv
            sc.hasVerticalScroller = true
            sc.drawsBackground = false
            sc.borderType = .lineBorder
            tv.autoresizingMask = [.width]
            sc.translatesAutoresizingMaskIntoConstraints = false
            sc.widthAnchor.constraint(equalToConstant: Self.width - 32).isActive = true
            tv.frame = NSRect(x: 0, y: 0, width: Self.width - 34, height: 10)
            tv.layoutManager?.ensureLayout(for: tv.textContainer!)
            let h = (tv.layoutManager?.usedRect(for: tv.textContainer!).height ?? 40) + 14
            sc.heightAnchor.constraint(equalToConstant: min(140, max(32, h))).isActive = true
            parts.append(sc)
        }

        // the answers: no default button, Allow grey for the first second
        var allow: [NSButton] = []
        func btn(_ t: String, _ ans: MacAnswer, isAllow: Bool) -> NSButton {
            let b = ClosureButton(t) { answer(ans) }
            b.controlSize = .large
            b.keyEquivalent = ""
            if isAllow { b.isEnabled = armed; allow.append(b) }
            return b
        }
        let buttons: [NSButton]
        if a.preview != nil {
            buttons = [btn("Send", .once, isAllow: true), btn("Don't send", .no, isAllow: false)]
        } else {
            var b = [btn("Allow once", .once, isAllow: true)]
            if a.canAlways { b.append(btn("Always for this ticket", .always, isAllow: true)) }
            b.append(btn("No", .no, isAllow: false))
            buttons = b
        }
        let row = NSStackView(views: buttons)
        row.spacing = 8
        row.distribution = .fillEqually
        row.translatesAutoresizingMaskIntoConstraints = false
        row.widthAnchor.constraint(equalToConstant: Self.width - 32).isActive = true
        parts.append(row)

        let foot = NSMutableAttributedString(string: a.canAlways && a.preview == nil
            ? "“Always” covers this on this ticket, for 7 days. No answer in 5 minutes counts as No. "
            : "No answer in 5 minutes counts as No. ",
            attributes: [.font: NSFont.systemFont(ofSize: 10), .foregroundColor: NSColor.secondaryLabelColor])
        let footLabel = NSTextField(wrappingLabelWithString: "")
        footLabel.attributedStringValue = foot
        footLabel.preferredMaxLayoutWidth = Self.width - 40
        let change = ClosureButton("Change the rule…") { [weak self] in self?.onChangeRule?() }
        change.isBordered = false
        change.attributedTitle = NSAttributedString(string: "Change the rule…", attributes: [.font: NSFont.systemFont(ofSize: 10), .foregroundColor: NSColor.linkColor])
        let footRow = NSStackView(views: [footLabel, change])
        footRow.orientation = .vertical
        footRow.alignment = .leading
        footRow.spacing = 0
        parts.append(footRow)

        let stack = NSStackView(views: parts)
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 10
        stack.edgeInsets = NSEdgeInsets(top: 14, left: 16, bottom: 14, right: 16)
        stack.translatesAutoresizingMaskIntoConstraints = false
        bg.addSubview(stack)
        NSLayoutConstraint.activate([stack.leadingAnchor.constraint(equalTo: bg.leadingAnchor), stack.topAnchor.constraint(equalTo: bg.topAnchor),
                                     stack.widthAnchor.constraint(equalToConstant: Self.width)])
        bg.layoutSubtreeIfNeeded()
        p.setContentSize(NSSize(width: Self.width, height: stack.fittingSize.height))
        allowButtons[a.request] = allow  // show() greys them for the delay (arm), and again whenever the card moves
        return p
    }

    /// The card as a picture, never shown (review): --render-mac-card out.png [--screenshot|--file|--link|--first-second]
    func render(_ a: MacAsk, armed: Bool, to path: String) -> Bool {
        let p = make(a, answer: { _ in }, armed: armed)
        guard let view = p.contentView else { return false }
        view.appearance = NSAppearance(named: .darkAqua)
        view.layoutSubtreeIfNeeded()
        guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return false }
        view.cacheDisplay(in: view.bounds, to: rep)
        guard let png = rep.representation(using: .png, properties: [:]) else { return false }
        return FileManager.default.createFile(atPath: path, contents: png)
    }
}

func macCardSymbol(_ action: String) -> String {
    switch action {
    case "mac.screenshot": return "camera"
    case "mac.open_url": return "link"
    case "mac.clipboard_set", "mac.clipboard_get": return "doc.on.clipboard"
    case "mac.tell": return "text.bubble"
    case "mac.whats_open": return "macwindow.on.rectangle"
    case "mac.status": return "person.crop.circle"
    default: return "doc"
    }
}
