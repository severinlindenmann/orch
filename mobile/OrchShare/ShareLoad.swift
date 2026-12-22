import AVFoundation
import CoreLocation
import ImageIO
import UIKit
import UniformTypeIdentifiers

/// One thing the person shared, copied into the extension's temporary folder (never loaded into memory whole: a share
/// extension has about 120 MB).
struct SharedItem: Identifiable, Sendable {
    let id = UUID()
    var url: URL
    var name: String
    var type: String
    var kind: ShareSheetRules.Kind
}

/// What the first picture says about itself, for the sheet's meta line.
struct PhotoFacts: Sendable { var taken: Date?; var camera: String?; var lat: Double?; var lon: Double? }

/// Resumes its continuation once: either the loader's answer or the timeout.
final class Once<T: Sendable>: @unchecked Sendable {
    private let lock = NSLock()
    private var cont: CheckedContinuation<T, Error>?
    var progress: Progress?
    init(_ c: CheckedContinuation<T, Error>) { cont = c }
    @discardableResult func resume(_ r: Result<T, Error>) -> Bool {
        let c: CheckedContinuation<T, Error>? = lock.withLock { let c = cont; cont = nil; return c }
        c?.resume(with: r)
        return c != nil
    }
}

@MainActor
enum ShareLoad {
    enum Problem: Error { case stuck, unreadable }

    /// The kind of a shared thing by its type (pictures, videos, voice, PDF, any other file).
    nonisolated static func kind(_ type: String) -> ShareSheetRules.Kind {
        guard let t = UTType(type) else { return .file }
        if t.conforms(to: .image) { return .photo }
        if t.conforms(to: .movie) || t.conforms(to: .video) { return .video }
        if t.conforms(to: .audio) { return .voice }
        if t.conforms(to: .pdf) { return .pdf }
        return .file
    }

    /// The first registered type that is a file (picture, movie, audio, PDF, any data); plain text and links are words.
    nonisolated static func fileType(_ p: NSItemProvider) -> String? {
        p.registeredTypeIdentifiers.first { id in
            guard let t = UTType(id) else { return false }
            return t.conforms(to: .data) && !t.conforms(to: .plainText) && !t.conforms(to: .url)
        } ?? p.registeredTypeIdentifiers.first { UTType($0)?.conforms(to: .fileURL) == true || UTType($0) == .pdf }
    }

    /// iOS hands a temporary file that is gone when the handler returns: copy it first. A file that does not come within
    /// `timeout` (an iCloud picture that never downloads, spike finding 5) is cancelled.
    static func file(_ p: NSItemProvider, type: String, into dir: URL, timeout: Duration = .seconds(60)) async throws -> SharedItem {
        let suggested = p.suggestedName
        return try await withCheckedThrowingContinuation { (cont: CheckedContinuation<SharedItem, Error>) in
            let once = Once(cont)
            once.progress = p.loadFileRepresentation(forTypeIdentifier: type,
                                                     completionHandler: copier(once, suggested: suggested, type: type, dir: dir))
            Task {
                try? await Task.sleep(for: timeout)
                if once.resume(.failure(Problem.stuck)) { once.progress?.cancel() }
            }
        }
    }

    /// The loader's handler, made outside the main actor: iOS calls it on its own queue.
    nonisolated private static func copier(_ once: Once<SharedItem>, suggested: String?, type: String,
                                           dir: URL) -> @Sendable (URL?, (any Error)?) -> Void {
        { url, error in
            guard let url else { once.resume(.failure(error ?? Problem.unreadable)); return }
            var name = suggested ?? url.deletingPathExtension().lastPathComponent
            let ext = url.pathExtension.isEmpty ? (UTType(type)?.preferredFilenameExtension ?? "") : url.pathExtension
            if !ext.isEmpty, !name.lowercased().hasSuffix("." + ext.lowercased()) { name += "." + ext }
            let dest = dir.appendingPathComponent(UUID().uuidString + "-" + SharedDropStore.safeName(name))
            do {
                try FileManager.default.copyItem(at: url, to: dest)   // byte for byte: time, place and camera stay
                once.resume(.success(SharedItem(url: dest, name: name, type: type, kind: kind(type))))
            } catch { once.resume(.failure(error)) }
        }
    }

    static func text(_ p: NSItemProvider) async -> String? {
        await withCheckedContinuation { (cont: CheckedContinuation<String?, Never>) in
            _ = p.loadObject(ofClass: NSString.self, completionHandler: words(cont, link: false))
        }
    }

    static func link(_ p: NSItemProvider) async -> String? {
        await withCheckedContinuation { (cont: CheckedContinuation<String?, Never>) in
            _ = p.loadObject(ofClass: NSURL.self, completionHandler: words(cont, link: true))
        }
    }

    nonisolated private static func words(_ cont: CheckedContinuation<String?, Never>,
                                          link: Bool) -> @Sendable ((any NSItemProviderReading)?, (any Error)?) -> Void {
        { obj, _ in cont.resume(returning: link ? (obj as? NSURL)?.absoluteString : (obj as? NSString).map { String($0) }) }
    }

    /// A small picture of a shared photo or video (read from the file, never decoded whole).
    static func thumbnail(_ item: SharedItem, side: CGFloat = 180) async -> UIImage? {
        switch item.kind {
        case .photo:
            guard let src = CGImageSourceCreateWithURL(item.url as CFURL, nil) else { return nil }
            let opts: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceThumbnailMaxPixelSize: side,
                                         kCGImageSourceCreateThumbnailWithTransform: true]
            return CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary).map { UIImage(cgImage: $0) }
        case .video:
            let gen = AVAssetImageGenerator(asset: AVURLAsset(url: item.url))
            gen.appliesPreferredTrackTransform = true
            gen.maximumSize = CGSize(width: side, height: side)
            return (try? await gen.image(at: .zero).image).map { UIImage(cgImage: $0) }
        default:
            return nil
        }
    }

    /// Time, camera and position of a photo, as written in the file (Exif, TIFF, GPS).
    static func facts(_ item: SharedItem) -> PhotoFacts? {
        guard item.kind == .photo, let src = CGImageSourceCreateWithURL(item.url as CFURL, nil),
              let props = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any] else { return nil }
        let exif = props[kCGImagePropertyExifDictionary] as? [CFString: Any]
        let tiff = props[kCGImagePropertyTIFFDictionary] as? [CFString: Any]
        let gps = props[kCGImagePropertyGPSDictionary] as? [CFString: Any]
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX"); f.dateFormat = "yyyy:MM:dd HH:mm:ss"
        let taken = (exif?[kCGImagePropertyExifDateTimeOriginal] as? String).flatMap(f.date(from:))
        let camera = tiff?[kCGImagePropertyTIFFModel] as? String
        var lat = gps?[kCGImagePropertyGPSLatitude] as? Double, lon = gps?[kCGImagePropertyGPSLongitude] as? Double
        if (gps?[kCGImagePropertyGPSLatitudeRef] as? String) == "S" { lat = lat.map { -$0 } }
        if (gps?[kCGImagePropertyGPSLongitudeRef] as? String) == "W" { lon = lon.map { -$0 } }
        return PhotoFacts(taken: taken, camera: camera, lat: lat, lon: lon)
    }

    /// The town of a position ("Zürich"), or nil after a short wait (no network, nothing found).
    static func place(lat: Double, lon: Double) async -> String? {
        let geocoder = CLGeocoder()
        let found = Task { try? await geocoder.reverseGeocodeLocation(CLLocation(latitude: lat, longitude: lon)).first?.locality }
        let timer = Task { try? await Task.sleep(for: .seconds(3)); geocoder.cancelGeocode() }
        defer { timer.cancel() }
        return await found.value ?? nil
    }
}
