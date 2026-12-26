import Foundation

/// The words and choices of the "Send to orch" share sheet (ORCH-4004, look M from ORCH-3997: draft A's sheet). Built
/// into the app (tests) and the share extension, so it only uses Foundation.
enum ShareSheetRules {
    enum Kind: String, Sendable, Equatable { case photo, video, voice, pdf, file, link, text }

    /// Where the share goes.
    enum Target: Equatable, Sendable {
        case inbox
        case ticket(id: String, label: String)
        var ticketId: String? {
            guard case .ticket(let id, _) = self else { return nil }
            return id
        }
        var ticketLabel: String? {
            guard case .ticket(_, let label) = self else { return nil }
            return label
        }
    }

    static let title = "Send to orch"
    static let inboxTitle = "Inbox only"
    static let inboxNote = "Sort it later, here or on the computer"
    static let lastOpenNote = "Open last on this phone"
    static let pickedNote = "Picked by you"
    static let otherTicket = "Other ticket"
    static let firstDropNote = "Nothing here is read by a helper until you put it on a ticket."
    static let notPaired = "Open orch to connect first."
    static let noWorkspace = "Open orch once, then try again."

    /// A voice note goes as one more file: with the most files one message takes there is no room for it (ORCH-5267).
    static func voiceFits(files: Int, most: Int) -> Bool { files < most }
    static func voiceFull(most: Int) -> String { "\(most) files is the most: type a line" }

    /// "3 photos", "1 voice memo", "2 files and a line"; mixed kinds: "4 items".
    static func summary(_ kinds: [Kind]) -> String {
        let files = kinds.filter { $0 != .text && $0 != .link }
        let words = kinds.count - files.count
        guard !files.isEmpty else { return kinds.contains(.link) ? "A link" : "A note" }
        let n = files.count
        let one = Set(files).count == 1 ? files[0] : nil
        let noun: (String, String)
        switch one {
        case .photo: noun = ("photo", "photos")
        case .video: noun = ("video", "videos")
        case .voice: noun = ("voice memo", "voice memos")
        case .pdf: noun = ("PDF", "PDFs")
        case .file: noun = ("file", "files")
        default: noun = ("item", "items")
        }
        let head = "\(n) \(n == 1 ? noun.0 : noun.1)"
        return words > 0 ? head + (kinds.contains(.link) ? " and a link" : " and a note") : head
    }

    /// "Taken today 14:02 · Zürich · iPhone 17": what the first picture says about itself (time, place, camera; ORCH-3998).
    static func metaLine(taken: Date?, place: String?, camera: String?, now: Date = Date(), calendar: Calendar = .current,
                         locale: Locale = Locale(identifier: "en_GB")) -> String? {
        var parts: [String] = []
        if let taken {
            let time = DateFormatter()
            time.locale = locale; time.timeZone = calendar.timeZone; time.dateFormat = "HH:mm"
            let day: String
            if calendar.isDate(taken, inSameDayAs: now) { day = "today" }
            else if let y = calendar.date(byAdding: .day, value: -1, to: now), calendar.isDate(taken, inSameDayAs: y) { day = "yesterday" }
            else {
                let f = DateFormatter()
                f.locale = locale; f.timeZone = calendar.timeZone
                f.dateFormat = calendar.isDate(taken, equalTo: now, toGranularity: .year) ? "d MMM" : "d MMM yyyy"
                day = f.string(from: taken)
            }
            parts.append("Taken \(day) \(time.string(from: taken))")
        }
        if let place = place?.trimmingCharacters(in: .whitespaces), !place.isEmpty { parts.append(place) }
        if let camera = camera?.trimmingCharacters(in: .whitespaces), !camera.isEmpty { parts.append(camera) }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    /// The one main button names where it goes.
    static func sendTitle(_ target: Target) -> String {
        switch target {
        case .inbox: "Send to Inbox"
        case .ticket(_, let label): "Send to \(label)"
        }
    }

    /// The line above the button.
    static func footer(_ target: Target, kinds: [Kind]) -> String {
        switch target {
        case .inbox: "Waits in the Inbox until you put it on a ticket."
        case .ticket: "Goes on the ticket as one note with \(summary(kinds))."
        }
    }

    /// The person's own choice first; else Inbox only (the owner's default, ORCH-4004 note).
    static func initialTarget(picked: Target?) -> Target { picked ?? .inbox }

    /// The workspace the sheet starts on: the one sent to last if it is still paired, else the first.
    static func initialWorkspace(_ ids: [String], last: String?) -> String? {
        if let last, ids.contains(last) { return last }
        return ids.first
    }

    /// The tickets the "Other ticket" list shows for `query` (key or words in the title), newest first as given.
    static func search(_ rows: [ShareContext.TicketRow], _ query: String) -> [ShareContext.TicketRow] {
        let q = query.trimmingCharacters(in: .whitespaces).lowercased()
        guard !q.isEmpty else { return rows }
        return rows.filter { $0.label.lowercased().contains(q) }
    }

    /// Recording length as "0:07".
    static func clock(_ seconds: Int) -> String { "\(max(0, seconds) / 60):" + String(format: "%02d", max(0, seconds) % 60) }

    /// The words after Send.
    static func saved(_ target: Target) -> String {
        switch target {
        case .inbox: "On its way to your Inbox."
        case .ticket(_, let label): "On its way to \(label)."
        }
    }
}
