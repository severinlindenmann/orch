import SwiftUI

struct RootView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.scenePhase) private var scenePhase
    /// The bottom bar: Needs you (ORCH-5922), Tickets (ORCH-5923), Workspaces, Inbox (ORCH-4005). `-startTab tickets|chats|inbox` opens on another
    /// one (screenshots); `-homeTab` is what the UI tests start on when they name no `-startTab`.
    @State private var mainTab = MainTab.first(UserDefaults.standard)
    /// ORCH-4237: a short inactive moment (Control Center, a notification, the app switcher, a call) keeps the poll and
    /// the live stream; only the background ends them.
    private var watching: Bool { model.phase == .ready && scenePhase != .background }
    var body: some View {
        Group {
            if model.phase == .ready {
                TabView(selection: $mainTab) {
                    NeedsYouView()
                        .tabItem { Label(NeedsYouRules.title, systemImage: "checkmark.circle") }.tag(MainTab.needs)
                        .badge(model.needsYou.count)
                        .accessibilityIdentifier("tab-needs")
                    TicketsView()
                        .tabItem { Label(TicketTabRules.title, systemImage: "list.bullet.rectangle") }.tag(MainTab.tickets)
                        .accessibilityIdentifier("tab-tickets")
                    ChatsListView()
                        .tabItem { Label("Workspaces", systemImage: "bubble.left") }.tag(MainTab.chats)
                        .accessibilityIdentifier("tab-chats")
                    InboxScreen()
                        .tabItem { Label("Inbox", systemImage: "tray") }.tag(MainTab.inbox)
                        .badge(model.inboxWaitingCount)
                        .accessibilityIdentifier("tab-inbox")
                }
                .toolbarBackground(Theme.surface, for: .tabBar)
                .toolbarBackground(.visible, for: .tabBar)
                // a push tap, a link or Settings opens a chat screen: show Workspaces so it is seen (also one that was
                // already set when the bar appeared, at a cold start)
                .onChange(of: model.path, initial: true) { _, p in if !p.isEmpty { mainTab = .chats } }
                .onChange(of: model.tab) { _, t in if t == .settings { mainTab = .chats } }
            }
            else { OnboardingView() }
        }
        .task { await model.finishPendingSignOut() }   // a sign-out the relay has not heard yet (ORCH-3695)
        .task(id: watching) {
            guard watching else { return }
            // the 10 s pull (its first one at once) and, on a relay with the feed, its live stream; both end in the background
            await withTaskGroup(of: Void.self) { group in
                group.addTask { await model.watchWhileOpen() }
                group.addTask { await model.followFeedLive() }
            }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                model.reloadCredentialsIfNeeded(); Task { await model.finishPendingSignOut() }
                // fresh within a moment of coming back (ORCH-4237), unless the watch loop's first pass just ran
                if model.phase == .ready { Task { await model.refreshIfStale() }; Task { await model.tellDelivered() } }
            }
            else if model.phase == .ready { model.sendChosenAnswersNow(); model.persistForBackground() }
        }
        .onChange(of: model.answerTick + model.sendTick + model.errorTick + model.noticeTick) { _, _ in
            if let text = model.announcement { AccessibilityNotification.Announcement(text).post() }
        }
        // ORCH-3434: the five action haptics (Haptic.swift), at the touch
        .modifier(HapticPlayer(model: model))
        .environment(\.openURL, InAppLink.action)   // ORCH-5926: web pages open over the app
        .overlay(alignment: .top) { StatusBarCover().frame(height: 0) }
        .foregroundStyle(Theme.text).tint(Theme.brand)
        .background(Theme.bg.ignoresSafeArea()).preferredColorScheme(.dark)
    }
}
