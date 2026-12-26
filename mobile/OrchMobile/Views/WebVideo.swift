import SwiftUI
import WebKit

/// A .webm video (what helpers record) played by WebKit, the one player on the phone that reads it. The page is ours:
/// one video tag beside the file, no script of its own, no link and nothing from the network.
enum WebVideo {
    static let pageName = "orch-player.html"

    /// Writes the player page beside the video and returns it.
    static func page(for video: URL) throws -> URL {
        let name = video.lastPathComponent.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? ""
        let html = """
        <!doctype html><html style="height:100%"><meta charset="utf-8">
        <meta http-equiv="Content-Security-Policy" content="default-src 'none'; media-src file:; style-src 'unsafe-inline'">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <body style="margin:0;height:100%;background:black">
        <video src="\(name)" style="width:100%;height:100%;object-fit:contain" controls autoplay playsinline></video>
        """
        let page = video.deletingLastPathComponent().appendingPathComponent(pageName)
        try Data(html.utf8).write(to: page, options: [.atomic, .completeFileProtection])
        return page
    }

    @MainActor static func make() -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        configuration.allowsInlineMediaPlayback = true
        configuration.mediaTypesRequiringUserActionForPlayback = []
        configuration.defaultWebpagePreferences.allowsContentJavaScript = false
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.isOpaque = false
        view.backgroundColor = .black
        view.scrollView.backgroundColor = .black
        view.scrollView.isScrollEnabled = false
        return view
    }

    @MainActor static func load(_ video: URL, in view: WKWebView) {
        guard let page = try? page(for: video) else { return }
        view.loadFileURL(page, allowingReadAccessTo: video.deletingLastPathComponent())
    }
}

struct WebVideoPlayer: UIViewRepresentable {
    let url: URL

    func makeUIView(context: Context) -> WKWebView {
        AudioSession.playback()
        let view = WebVideo.make()
        WebVideo.load(url, in: view)
        return view
    }

    func updateUIView(_ view: WKWebView, context: Context) {}

    static func dismantleUIView(_ view: WKWebView, coordinator: ()) {
        view.pauseAllMediaPlayback()
        view.stopLoading()
    }
}
