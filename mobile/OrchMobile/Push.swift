import SwiftUI
import UIKit
import UserNotifications

/// Push: `{"aps": {...}, "message_id": "m_…", "workspace": "ws_…"}` opens that question; `{"type": "text", "text_id": "m_…", "workspace": "ws_…"}` opens that workspace's messages.
@MainActor
final class AppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        PerfLog.shared.start()   // TestFlight builds: the hitch and hang logger (ORCH-4234)
        return true
    }

    /// Send to orch (ORCH-4004): iOS woke the app because shared files finished going up in the background.
    static var dropEventsDone: [String: () -> Void] = [:]
    static func finishDropEvents(_ identifier: String) { dropEventsDone.removeValue(forKey: identifier)?() }

    func application(_ application: UIApplication, handleEventsForBackgroundURLSession identifier: String,
                     completionHandler: @escaping () -> Void) {
        guard ShareSessions.isOurs(identifier) else { return completionHandler() }
        AppDelegate.dropEventsDone[identifier] = completionHandler
        BackgroundDropUploads.shared.onFinished = { Task { @MainActor in await AppDelegate.model?.sendSharedDrops() } }
        BackgroundDropUploads.shared.wake(identifier)
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        NSLog("orch push registration failed: \(error.localizedDescription)")
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        let hex = deviceToken.map { String(format: "%02x", $0) }.joined()
        #if DEBUG
        // scripts/signed-push-check.sh reads it to send a real sandbox push (the Simulator runs the extension only then).
        UserDefaults.standard.set(hex, forKey: "debugPushToken")
        #endif
        Task { await AppDelegate.model?.registerPush(token: hex) }
    }

    /// Tapped banner. Completion-handler form on purpose: the async form crashed (SIGABRT) when the app was in the background.
    /// UIKit calls this on the main thread; the handler is called exactly once, after the UI state is updated.
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                            withCompletionHandler completionHandler: @escaping @Sendable () -> Void) {
        let info = response.notification.request.content.userInfo
        let id = PushPayload.messageId(info), textWorkspace = PushPayload.textWorkspace(info), ticket = PushPayload.ticket(info)
        let textId = PushPayload.textId(info), workspace = info["workspace"] as? String
        // ORCH-5927: an option tapped on the notification itself; iOS keeps the app awake until the handler is called
        if let option = PushAnswer.option(of: response.actionIdentifier), let id, let ws = info["workspace"] as? String {
            let c = response.notification.request.content
            let shown = NoticeWords(title: c.title, subtitle: c.subtitle, body: c.body, category: c.categoryIdentifier)
            nonisolated(unsafe) let envelope = info["envelope"]
            Task { @MainActor in
                await AppDelegate.answer(messageId: id, workspace: ws, shown: shown, envelope: envelope, option: option)
                completionHandler()
            }
            return
        }
        DispatchQueue.main.async {
            if let id { (AppDelegate.model ?? AppDelegate.launched)?.takeBackHeld(id) }
            if let textWorkspace { AppDelegate.handleTap(textWorkspace: textWorkspace, ticket: ticket, textId: textId) } else { AppDelegate.handleTap(messageId: id, workspace: workspace) }
            completionHandler()
        }
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                            withCompletionHandler completionHandler: @escaping @Sendable (UNNotificationPresentationOptions) -> Void) {
        let info = notification.request.content.userInfo, workspace = info["workspace"] as? String
        let push = PushPayload.messageId(info) ?? PushPayload.textId(info), at = notification.date
        DispatchQueue.main.async {
            if let model = AppDelegate.model { Task { await model.refresh() } }
            if let model = AppDelegate.model, let push { Task { await model.tellDelivered(push, at: at) } }
            // hidden on this phone, and the relay did not hear of it yet (ORCH-6215)
            if let workspace, AppDelegate.model?.isHiddenHere(workspace) == true { return completionHandler([]) }
            completionHandler([.banner, .sound])
        }
    }

    /// The app's model from its first moment: iOS may start the app in the background for an answer, without any screen.
    static weak var launched: AppModel?
    static func answer(messageId: String, workspace: String, shown: NoticeWords, envelope: Any?, option: String) async {
        guard let model = model ?? launched else {
            return await AnswerNotice.open.post(messageId: messageId, workspace: workspace)
        }
        let holder = BackgroundTaskHolder()
        holder.id = UIApplication.shared.beginBackgroundTask(withName: "orch-notice-answer") { MainActor.assumeIsolated { holder.end() } }
        await model.answerFromNotice(messageId: messageId, workspace: workspace, shown: shown, envelope: envelope, option: option)
        holder.end()
    }

    /// A tap that arrives before the model exists (app launched from terminated by the tap) waits here.
    static var pendingQuestion: String?
    static var pendingQuestionWorkspace: String?
    static var pendingText: String?
    static var pendingTextTicket: String?
    static var pendingTextId: String?
    static weak var model: AppModel? {
        didSet {
            if let m = model, let id = pendingQuestion {
                let ws = pendingQuestionWorkspace; pendingQuestion = nil; pendingQuestionWorkspace = nil
                m.openQuestion(messageId: id, workspace: ws)
            }
            if let m = model, let ws = pendingText {
                pendingText = nil; let t = pendingTextTicket, tid = pendingTextId; pendingTextTicket = nil; pendingTextId = nil
                m.openMessages(workspaceId: ws, ticket: t, textId: tid)
            }
        }
    }

    @MainActor static func handleTap(textWorkspace: String, ticket: String? = nil, textId: String? = nil) {
        if let model { model.openMessages(workspaceId: textWorkspace, ticket: ticket, textId: textId) }
        else { pendingText = textWorkspace; pendingTextTicket = ticket; pendingTextId = textId }
    }

    @MainActor static func handleTap(messageId: String?, workspace: String? = nil) {
        guard let messageId else { return }
        if let model { model.openQuestion(messageId: messageId, workspace: workspace) }
        else { pendingQuestion = messageId; pendingQuestionWorkspace = workspace }
    }
}

enum PushPayload {
    /// `workspace` of a text push (`"type": "text", "text_id": …`, no `message_id`); nil for anything else.
    static func textWorkspace(_ userInfo: [AnyHashable: Any]) -> String? {
        guard userInfo["type"] as? String == "text", let ws = userInfo["workspace"] as? String, !ws.isEmpty else { return nil }
        return ws
    }

    /// `text_id` of a text push (the message the tap opens, ORCH-3183); nil when missing or malformed.
    static func textId(_ userInfo: [AnyHashable: Any]) -> String? {
        guard let id = userInfo["text_id"] as? String, id.range(of: "^m_[a-z0-9]{16}$", options: .regularExpression) != nil else { return nil }
        return id
    }

    /// `ticket` of a push about a topic (`"ticket": "t_…"`); nil for General or anything malformed.
    static func ticket(_ userInfo: [AnyHashable: Any]) -> String? {
        guard let t = userInfo["ticket"] as? String, t.range(of: "^t_[a-z0-9]{6,16}$", options: .regularExpression) != nil else { return nil }
        return t
    }

    /// `message_id` from a relay payload; nil when missing or not a non-empty string. Never traps.
    static func messageId(_ userInfo: [AnyHashable: Any]) -> String? {
        guard let id = userInfo["message_id"] as? String, !id.isEmpty else { return nil }
        return id
    }
}

/// Read elsewhere = seen here (ORCH-3018): when a chat was read on another device, its delivered notifications up to
/// that point leave the notification list; one that came after the mark stays.
enum PushClear {
    struct Note { let id: String; let workspace: String?; let ticket: String?; let date: Date }
    static func covered(_ notes: [Note], workspace: String, ticket: String, upTo: Date) -> [String] {
        notes.filter { $0.workspace == workspace && $0.ticket == ticket && $0.date <= upTo }.map(\.id)
    }
    /// A notification arrives a little after its line was written: up to a minute after the last line read, never
    /// after the reading itself. nil = a time that does not read.
    static func cutoff(lineAt: String, markAt: String) -> Date? {
        let parse = { (s: String) in SharedISO.iso.date(from: s) ?? SharedISO.isoFraction.date(from: s) }
        guard let line = parse(lineAt) else { return nil }
        let grace = line.addingTimeInterval(60)
        return parse(markAt).map { min($0, grace) } ?? line
    }
    static func covered(_ notes: [Note], workspace: String) -> [String] { notes.filter { $0.workspace == workspace }.map(\.id) }
    static func clear(workspace: String, ticket: String, upTo: Date?) {
        guard let upTo else { return }
        clear { covered($0, workspace: workspace, ticket: ticket, upTo: upTo) }
    }
    /// Read all, or hidden on this phone (ORCH-6215): everything this workspace has on the lock screen.
    static func clear(workspace: String) { clear { covered($0, workspace: workspace) } }
    private static func clear(_ which: @escaping @MainActor ([Note]) -> [String]) {
        Task { @MainActor in
            let center = UNUserNotificationCenter.current()
            let notes = await center.deliveredNotifications().map { n in
                let info = n.request.content.userInfo
                return Note(id: n.request.identifier, workspace: info["workspace"] as? String, ticket: PushPayload.ticket(info), date: n.date)
            }
            let ids = which(notes)
            if !ids.isEmpty { center.removeDeliveredNotifications(withIdentifiers: ids) }
        }
    }
}

enum PushPermission {
    /// Asks the system, then registers with APNs (Apple silicon Simulators get a real token too).
    @MainActor static func request() async -> Bool {
        let ok = (try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge])) ?? false
        if ok { UIApplication.shared.registerForRemoteNotifications() }
        return ok
    }
    /// On every launch of a paired phone: if notifications are allowed, ask APNs for the (current) token.
    @MainActor static func registerIfAuthorized() async {
        let settings = await UNUserNotificationCenter.current().notificationSettings()
        if settings.authorizationStatus == .authorized { UIApplication.shared.registerForRemoteNotifications() }
    }
    static var sandbox: Bool {
        #if DEBUG
        true
        #else
        false
        #endif
    }
}
