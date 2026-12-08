// orch Companion icon 2 "Listening ring" (ORCH-3432, owner's pick on 8 Dec 2026): the orch ring and dot with a small
// sound wave inside. The menu bar gets the one-colour version (a template image, so the Mac colours it for light and
// dark menu bars); while recording, the dot is red. The app icon itself is AppIcon.icns (icon/ holds its source).
// Drawn from the same 64-unit grid as icon/companion-menubar.svg.

import AppKit

/// The menu bar icon: ring with a gap for the dot, three wave bars, the dot (red while recording).
func companionBarIcon(recording: Bool, paused: Bool = false, size: CGFloat = 18) -> NSImage {
    let img = NSImage(size: NSSize(width: size, height: size), flipped: true) { rect in
        guard let ctx = NSGraphicsContext.current?.cgContext else { return false }
        let k = rect.width / 60
        ctx.scaleBy(x: k, y: k)
        ctx.translateBy(x: -2, y: -2)  // the SVG's viewBox starts at 2,2
        // template: black (the Mac colours it); recording: drawn at display time in the menu bar's own text colour
        let ink: NSColor = recording ? .labelColor : .black
        ink.setStroke()
        // the ring, cut where the dot sits (a clear circle of radius 13.5 around it)
        ctx.saveGState()
        let cut = CGMutablePath()
        cut.addRect(CGRect(x: 0, y: 0, width: 64, height: 64))
        cut.addEllipse(in: CGRect(x: 47 - 13.5, y: 17 - 13.5, width: 27, height: 27))
        ctx.addPath(cut)
        ctx.clip(using: .evenOdd)
        let ring = NSBezierPath(ovalIn: NSRect(x: 32 - 20.5, y: 32 - 20.5, width: 41, height: 41))
        ring.lineWidth = 6.5
        ring.stroke()
        ctx.restoreGState()
        // the sound wave (paused: two bars, the pause symbol)
        let wave = NSBezierPath()
        wave.lineWidth = 6.5
        wave.lineCapStyle = .round
        let bars: [(CGFloat, CGFloat, CGFloat)] = paused ? [(27, 25, 39), (37, 25, 39)] : [(23, 28, 36), (32, 23, 41), (41, 28, 36)]
        for (x, y0, y1) in bars { wave.move(to: NSPoint(x: x, y: y0)); wave.line(to: NSPoint(x: x, y: y1)) }
        wave.stroke()
        (recording ? NSColor.systemRed : ink).setFill()
        NSBezierPath(ovalIn: NSRect(x: 47 - 7.5, y: 17 - 7.5, width: 15, height: 15)).fill()
        return true
    }
    // a template image takes the menu bar's colour; the red dot only shows on a non-template image
    img.isTemplate = !recording
    img.accessibilityDescription = recording ? (paused ? "orch Companion: recording paused" : "orch Companion is recording")
        : "orch Companion"
    return img
}

/// The running time next to the icon while recording ("12:41", "1:02:05").
func barClock(_ seconds: Double) -> String {
    let s = max(0, Int(seconds))
    return s >= 3600 ? String(format: "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String(format: "%d:%02d", s / 60, s % 60)
}

func iconSelftest() -> Int {
    var failed = 0
    func check(_ ok: Bool, _ what: String) { if !ok { failed += 1; print("FAIL \(what)") } }
    _ = NSApplication.shared
    check(companionBarIcon(recording: false).isTemplate, "the menu bar icon is one colour (template) when idle")
    check(!companionBarIcon(recording: true).isTemplate, "while recording the icon keeps its red dot")
    check(companionBarIcon(recording: true).accessibilityDescription == "orch Companion is recording", "recording icon is named")
    check(barClock(761) == "12:41" && barClock(3725) == "1:02:05" && barClock(-3) == "0:00", "menu bar running time")
    check(NSImage(named: "AppIcon") != nil || Bundle.main.bundleURL.pathExtension != "app", "the app has its own icon")
    print(failed == 0 ? "ok   icon: listening ring, red dot while recording" : "FAIL icon")
    return failed
}

/// --render-menu out.png [--recording] [--dark]: the menu (draft A) as a picture for the PR and review, drawn from
/// the same helpers the live menu uses (menuHeader, menuRow, minutesWords, companionBarIcon) with sample recordings.
/// It is not the system's own menu drawing (that cannot be drawn off screen), so spacing differs slightly.
func renderMenu(_ out: String, recording: Bool, dark: Bool) -> Bool {
    _ = NSApplication.shared
    let width: CGFloat = 420
    typealias Row = (image: NSImage?, title: NSAttributedString?, key: String, check: Bool, kind: Int)  // kind 0 item 1 line 2 header 3 top
    var rows: [Row] = []
    func item(_ t: NSAttributedString, _ img: NSImage? = nil, key: String = "", check: Bool = false) { rows.append((img, t, key, check, 0)) }
    func plain(_ s: String, key: String = "", check: Bool = false) { item(NSAttributedString(string: s, attributes: [.font: NSFont.menuFont(ofSize: 13)]), key: key, check: check) }
    func line() { rows.append((nil, nil, "", false, 1)) }
    func header(_ s: String) { rows.append((nil, NSAttributedString(string: s, attributes: [.font: NSFont.boldSystemFont(ofSize: 11), .foregroundColor: NSColor.secondaryLabelColor]), "", false, 2)) }
    let h = menuHeader(recording: recording, paused: false, what: "Teams call", words: "", inCall: recording, offer: true, problem: nil)
    let ht = NSMutableAttributedString(string: h.title, attributes: [.font: NSFont.boldSystemFont(ofSize: 13)])
    ht.append(NSAttributedString(string: "\n" + shortTitle(h.detail, 50), attributes: [.font: NSFont.menuFont(ofSize: 11), .foregroundColor: NSColor.secondaryLabelColor]))
    rows.append((companionBarIcon(recording: recording, size: 24), ht, "", false, 3))
    line()
    let red = NSImage.SymbolConfiguration(paletteColors: [.systemRed])
    if recording {
        plain("Stop Recording", key: "⌃⌥R"); rows[rows.count - 1].image = NSImage(systemSymbolName: "stop.fill", accessibilityDescription: nil)?.withSymbolConfiguration(red)
        plain("Ask Everyone Again")
    } else {
        item(menuRow("Record Now", "In-person meeting · this Mac's microphone"),
             NSImage(systemSymbolName: "circle.fill", accessibilityDescription: nil)?.withSymbolConfiguration(red), key: "⌃⌥R")
        header("Needs you")
        item(menuRow("Try Again: Teams call, Yesterday 10:01", "The transcript could not be made · the recording is kept"),
             NSImage(systemSymbolName: "exclamationmark.triangle", accessibilityDescription: nil))
        item(menuRow("Choose a Workspace: Teams call", "Yesterday 15:00 · stays on this Mac until you choose"),
             NSImage(systemSymbolName: "questionmark", accessibilityDescription: nil))
    }
    header("Recent")
    let samples: [(String, String, Int, String, String?)] = [
        ("Quartalsplanung Q1 2027: Vertrieb, Marketing und Kundenprojekte Süd", "Yesterday 15:00", 187, "Sent to Kundenprojekte Zürich – Vertrieb & Marketing Süd", nil),
        ("Zoom call", "Today 07:30", 32, "Transcript in progress", "clock"),
        ("Wöchentlicher Jour fixe Qualitätssicherung Übersee", "Yesterday 09:00", 30, "Sent to Kistler Instrumente AG", nil)]
    for s in samples.prefix(recording ? 1 : 3) {
        item(menuRow(s.0, "\(s.1) · \(minutesWords(s.2)) · \(lowerFirst(s.3))"), s.4.flatMap { NSImage(systemSymbolName: $0, accessibilityDescription: nil) })
    }
    plain("All Recordings…", key: "⌘R")
    line()
    plain("Ask When a Call Starts", check: true)
    plain("Workspaces", key: "›")
    plain("Settings…", key: "⌘,")
    line()
    plain("Quit orch Companion", key: "⌘Q")
    func height(_ r: Row) -> CGFloat {
        switch r.kind { case 1: return 11; case 2: return 22; default:
            return (r.title?.string.contains("\n") == true ? 38 : 22) + (r.kind == 3 ? 8 : 0) }
    }
    let total = rows.reduce(CGFloat(12)) { $0 + height($1) }
    let size = NSSize(width: width, height: total)
    let view = NSView(frame: NSRect(origin: .zero, size: size))
    view.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
    guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return false }
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    view.effectiveAppearance.performAsCurrentDrawingAppearance {
        NSColor.windowBackgroundColor.setFill()
        NSBezierPath(roundedRect: view.bounds, xRadius: 10, yRadius: 10).fill()
        var y = total - 6
        for r in rows {
            let hgt = height(r)
            y -= hgt
            switch r.kind {
            case 1:
                NSColor.separatorColor.setFill(); NSRect(x: 14, y: y + 5, width: width - 28, height: 1).fill()
            case 2:
                r.title?.draw(at: NSPoint(x: 14, y: y + 4))
            default:
                let left: CGFloat = r.kind == 3 ? 46 : 34
                if r.check { NSAttributedString(string: "✓", attributes: [.font: NSFont.menuFont(ofSize: 13), .foregroundColor: NSColor.labelColor]).draw(at: NSPoint(x: 14, y: y + hgt - 20)) }
                if let img = r.image {
                    let s: CGFloat = r.kind == 3 ? 24 : 13
                    let tinted = img.isTemplate ? img.tinted(.labelColor) : img
                    tinted.draw(in: NSRect(x: 12, y: y + hgt - (r.kind == 3 ? 32 : 19), width: s, height: s))
                }
                let ts = NSMutableAttributedString(attributedString: r.title ?? NSAttributedString())
                ts.enumerateAttribute(.foregroundColor, in: NSRange(location: 0, length: ts.length)) { v, range, _ in
                    if v == nil { ts.addAttribute(.foregroundColor, value: NSColor.labelColor, range: range) }
                }
                ts.draw(in: NSRect(x: left, y: y, width: width - left - 40, height: hgt - (r.kind == 3 ? 6 : 2)))
                if !r.key.isEmpty {
                    let k = NSAttributedString(string: r.key, attributes: [.font: NSFont.menuFont(ofSize: 13), .foregroundColor: NSColor.tertiaryLabelColor])
                    k.draw(at: NSPoint(x: width - 14 - k.size().width, y: y + hgt - 19))
                }
            }
        }
    }
    NSGraphicsContext.restoreGraphicsState()
    guard let png = rep.representation(using: .png, properties: [:]) else { return false }
    return FileManager.default.createFile(atPath: out, contents: png)
}

private extension NSImage {
    func tinted(_ c: NSColor) -> NSImage {
        NSImage(size: size, flipped: false) { r in
            self.draw(in: r); c.set(); r.fill(using: .sourceAtop); return true
        }
    }
}

/// --render-icon out.png [--recording] [--dark]: the menu bar icon, large, on a menu bar colour (review).
func renderBarIcon(_ out: String, recording: Bool, dark: Bool) -> Bool {
    _ = NSApplication.shared
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 220, pixelsHigh: 44, bitsPerSample: 8, samplesPerPixel: 4,
                               hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)
    guard let rep else { return false }
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    (NSAppearance(named: dark ? .darkAqua : .aqua) ?? NSAppearance.currentDrawing()).performAsCurrentDrawingAppearance {
        NSColor.windowBackgroundColor.setFill(); NSRect(x: 0, y: 0, width: 220, height: 44).fill()
        let img = companionBarIcon(recording: recording, size: 36)
        (img.isTemplate ? img.tinted(.labelColor) : img).draw(in: NSRect(x: 8, y: 4, width: 36, height: 36))
        if recording {
            NSAttributedString(string: "12:41", attributes: [.font: NSFont.monospacedDigitSystemFont(ofSize: 26, weight: .regular),
                                                             .foregroundColor: NSColor.labelColor]).draw(at: NSPoint(x: 54, y: 6))
        }
    }
    NSGraphicsContext.restoreGraphicsState()
    guard let png = rep.representation(using: .png, properties: [:]) else { return false }
    return FileManager.default.createFile(atPath: out, contents: png)
}
