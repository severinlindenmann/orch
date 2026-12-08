import SwiftUI

struct RootView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.scenePhase) private var scenePhase
    private var watching: Bool { model.phase == .ready && scenePhase == .active }
    var body: some View {
        Group {
            if model.phase == .ready { ChatsListView() }
            else { OnboardingView() }
        }
        .task(id: watching) {
            guard watching else { return }
            // the 10 s pull and, on a relay with the feed, its live stream; both end when the app leaves the foreground
            await withTaskGroup(of: Void.self) { group in
                group.addTask { await model.watchWhileOpen() }
                group.addTask { await model.followFeedLive() }
            }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { model.reloadCredentialsIfNeeded() }
            else if model.phase == .ready { model.persistForBackground() }
        }
        .onChange(of: model.answerTick + model.sendTick + model.errorTick + model.noticeTick) { _, _ in
            if let text = model.announcement { AccessibilityNotification.Announcement(text).post() }
        }
        // ORCH-3434: a light tap when a choice is taken, success when the relay has it, a warning when it was refused
        .sensoryFeedback(.impact(weight: .light), trigger: model.tapTick)
        .sensoryFeedback(.success, trigger: model.doneTick)
        .sensoryFeedback(.warning, trigger: model.failTick)
        .overlay(alignment: .top) { StatusBarCover().frame(height: 0) }
        .foregroundStyle(Theme.text).tint(Theme.brand)
        .background(Theme.bg.ignoresSafeArea()).preferredColorScheme(.dark)
    }
}
