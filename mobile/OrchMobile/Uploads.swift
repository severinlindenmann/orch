import AVFoundation
import CoreLocation
import Foundation
import ImageIO
import UIKit
import UniformTypeIdentifiers

/// Media helpers for attachments (logic only, no views). A photo goes as the file it is, with its metadata (place, time,
/// camera: owner 11 Dec, ORCH-3998). Only a picture over 25 MB, or of a kind the workspace does not show, becomes a JPEG of
/// at most 2048 px (quality 0.8) with its metadata copied over. Any file is at most 25 MB (the relay's limit).
enum MediaPrep {
    static let maxPixel = 2048
    static let jpegQuality = 0.8
    static let maxFileBytes = SendRequest.maxBlobBytes
    /// Picture kinds that go as they are, by their type identifier: the file extension and mime they are sent with.
    static let keptKinds: [String: (ext: String, mime: String)] = [
        UTType.jpeg.identifier: ("jpg", "image/jpeg"), UTType.png.identifier: ("png", "image/png"),
        UTType.heic.identifier: ("heic", "image/heic"), UTType.heif.identifier: ("heic", "image/heic"),
        UTType.webP.identifier: ("webp", "image/webp"), UTType.gif.identifier: ("gif", "image/gif"),
    ]

    enum Problem: Error, Equatable, LocalizedError {
        case notAnImage, empty, tooBig(limitMB: Int), notAVideo, videoTooBig(limitMB: Int)
        var errorDescription: String? {
            switch self {
            case .notAnImage: "That picture could not be read."
            case .empty: "That file is empty."
            case .tooBig(let mb): "That file is too big. The limit is \(mb) MB."
            case .notAVideo: "That video could not be read."
            case .videoTooBig(let mb): "That video is too long to send. Choose a shorter one (up to \(mb) MB, about 3 minutes)."
            }
        }
    }

    /// Re-encodes any image (HEIC, PNG, TIFF...) as JPEG: orientation applied, scaled down to `maxPixel`, its metadata (Exif,
    /// GPS, TIFF, IPTC) kept; only the orientation and the old pixel size go, as they no longer fit the new pixels.
    static func jpeg(from data: Data, maxPixel: Int = MediaPrep.maxPixel, quality: Double = MediaPrep.jpegQuality) throws -> Data {
        guard let src = CGImageSourceCreateWithData(data as CFData, nil), CGImageSourceGetCount(src) > 0 else { throw Problem.notAnImage }
        let props = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any]
        let w = (props?[kCGImagePropertyPixelWidth] as? Int) ?? maxPixel, h = (props?[kCGImagePropertyPixelHeight] as? Int) ?? maxPixel
        let target = min(maxPixel, max(w, h))
        let opts: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceCreateThumbnailWithTransform: true,
                                     kCGImageSourceThumbnailMaxPixelSize: target, kCGImageSourceShouldCacheImmediately: true]
        guard let cg = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) else { throw Problem.notAnImage }
        let out = NSMutableData()
        guard let dest = CGImageDestinationCreateWithData(out, UTType.jpeg.identifier as CFString, 1, nil) else { throw Problem.notAnImage }
        let meta = NSMutableDictionary(dictionary: props ?? [:])
        for key in [kCGImagePropertyPixelWidth, kCGImagePropertyPixelHeight, kCGImagePropertyOrientation] { meta.removeObject(forKey: key) }
        if let tiff = (meta[kCGImagePropertyTIFFDictionary] as? NSDictionary)?.mutableCopy() as? NSMutableDictionary {
            tiff.removeObject(forKey: kCGImagePropertyTIFFOrientation); meta[kCGImagePropertyTIFFDictionary] = tiff
        }
        if let exif = (meta[kCGImagePropertyExifDictionary] as? NSDictionary)?.mutableCopy() as? NSMutableDictionary {
            exif.removeObject(forKey: kCGImagePropertyExifPixelXDimension); exif.removeObject(forKey: kCGImagePropertyExifPixelYDimension)
            meta[kCGImagePropertyExifDictionary] = exif
        }
        meta[kCGImageDestinationLossyCompressionQuality] = quality
        CGImageDestinationAddImage(dest, cg, meta as CFDictionary)
        guard CGImageDestinationFinalize(dest) else { throw Problem.notAnImage }
        return out as Data
    }

    /// Throws when the file is empty or over 25 MB; returns its size.
    @discardableResult
    static func checkFile(at url: URL) throws -> Int {
        let size = (try FileManager.default.attributesOfItem(atPath: url.path)[.size] as? Int) ?? 0
        guard size > 0 else { throw Problem.empty }
        guard size <= maxFileBytes else { throw Problem.tooBig(limitMB: maxFileBytes / 1_048_576) }
        return size
    }

    static func mime(forFileName name: String) -> String {
        UTType(filenameExtension: (name as NSString).pathExtension)?.preferredMIMEType ?? "application/octet-stream"
    }

    /// A picked photo (image bytes from the picker or camera) as a draft attachment, written to `directory` (a temp folder).
    /// The bytes go as they are (JPEG, PNG, HEIC, WebP, GIF up to 25 MB), named by their real kind; anything else is `jpeg(from:)`.
    static func photoDraft(from data: Data, name: String = "photo.jpg", directory: URL = FileManager.default.temporaryDirectory) throws -> DraftFile {
        guard let src = CGImageSourceCreateWithData(data as CFData, nil), CGImageSourceGetCount(src) > 0 else { throw Problem.notAnImage }
        let kept = (CGImageSourceGetType(src) as String?).flatMap { keptKinds[$0] }.flatMap { data.count <= maxFileBytes ? $0 : nil }
        let bytes = try kept == nil ? jpeg(from: data) : data
        let kind = kept ?? (ext: "jpg", mime: "image/jpeg")
        guard bytes.count <= maxFileBytes else { throw Problem.tooBig(limitMB: maxFileBytes / 1_048_576) }
        let file = Outbox.safeFileName((name as NSString).deletingPathExtension) + "." + kind.ext
        let url = directory.appendingPathComponent(UUID().uuidString + "-" + file)
        try bytes.write(to: url)
        return DraftFile(url: url, kind: .image, name: file, mime: kind.mime)
    }

    /// A camera picture (UIImagePickerController) as a JPEG with the metadata the camera gave (`.mediaMetadata`: time, camera
    /// and its settings); the pixels stay as taken, the orientation says how to show them.
    static func cameraJPEG(_ image: UIImage, metadata: [AnyHashable: Any]?, quality: Double = 1) -> Data? {
        guard let cg = image.cgImage else { return image.jpegData(compressionQuality: quality) }
        let meta = NSMutableDictionary(dictionary: metadata ?? [:])
        meta[kCGImagePropertyOrientation] = orientation(image.imageOrientation).rawValue
        if let tiff = (meta[kCGImagePropertyTIFFDictionary] as? NSDictionary)?.mutableCopy() as? NSMutableDictionary {
            tiff[kCGImagePropertyTIFFOrientation] = orientation(image.imageOrientation).rawValue; meta[kCGImagePropertyTIFFDictionary] = tiff
        }
        meta[kCGImageDestinationLossyCompressionQuality] = quality
        let out = NSMutableData()
        guard let dest = CGImageDestinationCreateWithData(out, UTType.jpeg.identifier as CFString, 1, nil) else { return nil }
        CGImageDestinationAddImage(dest, cg, meta as CFDictionary)
        return CGImageDestinationFinalize(dest) ? out as Data : nil
    }

    static func orientation(_ o: UIImage.Orientation) -> CGImagePropertyOrientation {
        switch o {
        case .up: .up
        case .upMirrored: .upMirrored
        case .down: .down
        case .downMirrored: .downMirrored
        case .left: .left
        case .leftMirrored: .leftMirrored
        case .right: .right
        case .rightMirrored: .rightMirrored
        @unknown default: .up
        }
    }

    /// A picked or filmed video (ORCH-3434) as a draft attachment: made smaller (medium quality MP4, fast start) with its
    /// metadata (place, time, device: ORCH-3998), then checked against the 25 MB limit. Sent as a file with mime video/mp4 and
    /// its length in `duration` (no new attachment kind: older workspaces see a file).
    static func videoDraft(from source: URL, name: String = "video.mp4", directory: URL = FileManager.default.temporaryDirectory) async throws -> DraftFile {
        let asset = AVURLAsset(url: source)
        guard (try? await asset.load(.isPlayable)) == true,
              let export = AVAssetExportSession(asset: asset, presetName: AVAssetExportPresetMediumQuality) else { throw Problem.notAVideo }
        let seconds = (try? await asset.load(.duration))?.seconds
        let base = Outbox.safeFileName((name as NSString).deletingPathExtension)
        let url = directory.appendingPathComponent(UUID().uuidString + "-" + base + ".mp4")
        export.shouldOptimizeForNetworkUse = true  // no metadataItemFilter: the asset's metadata is written as it is
        do { try await export.export(to: url, as: .mp4) }
        catch { try? FileManager.default.removeItem(at: url); throw error is CancellationError ? error : Problem.notAVideo }
        do { try checkFile(at: url) }
        catch Problem.tooBig(let mb) { try? FileManager.default.removeItem(at: url); throw Problem.videoTooBig(limitMB: mb) }
        catch { try? FileManager.default.removeItem(at: url); throw error }
        let length = seconds.flatMap { $0.isFinite && $0 > 0 ? $0 : nil }
        return DraftFile(url: url, kind: .file, name: base + ".mp4", mime: "video/mp4", duration: length)
    }

    /// A picked file (Files app, share sheet). Checked against the 25 MB limit; an image file goes through `photoDraft` instead.
    static func fileDraft(at url: URL) throws -> DraftFile {
        try checkFile(at: url)
        let name = Outbox.safeFileName(url.lastPathComponent)
        return DraftFile(url: url, kind: .file, name: name, mime: mime(forFileName: name))
    }
}

/// One-shot current location (not live). Logic only: the views call `current()` after the person taps "Location".
@MainActor
final class LocationFetcher: NSObject, CLLocationManagerDelegate {
    enum Problem: Error, Equatable, LocalizedError {
        case denied, unavailable
        var errorDescription: String? {
            switch self { case .denied: "Allow location in Settings to share where you are."; case .unavailable: "Could not find your location. Try again." }
        }
    }
    private let manager = CLLocationManager()
    private var continuation: CheckedContinuation<CLLocation, Error>?
    private var requested = false

    override init() { super.init(); manager.delegate = self; manager.desiredAccuracy = kCLLocationAccuracyNearestTenMeters }

    /// The location as it goes into a message. `accuracy_m` is left out when the system has no accuracy (negative value).
    nonisolated static func share(from l: CLLocation, label: String? = nil) -> LocationShare {
        LocationShare(lat: l.coordinate.latitude, lon: l.coordinate.longitude,
                      label: (label?.isEmpty ?? true) ? nil : String(label!.prefix(200)), accuracyM: l.horizontalAccuracy >= 0 ? l.horizontalAccuracy : nil)
    }

    func current(label: String? = nil) async throws -> LocationShare {
        guard continuation == nil else { throw Problem.unavailable }
        switch manager.authorizationStatus {
        case .denied, .restricted: throw Problem.denied
        default: break
        }
        requested = false
        let loc: CLLocation = try await withCheckedThrowingContinuation { c in
            continuation = c
            if manager.authorizationStatus == .notDetermined {
                manager.requestWhenInUseAuthorization()      // the location is requested from the authorization callback, once allowed
            } else { requested = true; manager.requestLocation() }
        }
        return Self.share(from: loc, label: label)
    }

    nonisolated func locationManager(_ m: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard let l = locations.last else { return }
        Task { @MainActor in self.continuation?.resume(returning: l); self.continuation = nil }
    }
    nonisolated func locationManager(_ m: CLLocationManager, didFailWithError error: Error) {
        let denied = (error as? CLError)?.code == .denied
        Task { @MainActor in self.continuation?.resume(throwing: denied ? Problem.denied : Problem.unavailable); self.continuation = nil }
    }
    nonisolated func locationManagerDidChangeAuthorization(_ m: CLLocationManager) {
        let status = m.authorizationStatus
        Task { @MainActor in
            guard self.continuation != nil else { return }
            switch status {
            case .authorizedWhenInUse, .authorizedAlways:
                if !self.requested { self.requested = true; self.manager.requestLocation() }
            case .denied, .restricted:
                self.continuation?.resume(throwing: Problem.denied); self.continuation = nil
            default: break
            }
        }
    }
}
