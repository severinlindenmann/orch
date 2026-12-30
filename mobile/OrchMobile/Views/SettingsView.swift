import SwiftUI
import UserNotifications

/// What the Notifications row shows, from the system permission.
enum NotificationAccess: Equatable {
    case allowed, denied, notAsked
    static func from(_ status: UNAuthorizationStatus) -> NotificationAccess {
        switch status {
        case .denied: .denied
        case .notDetermined: .notAsked
        default: .allowed
        }
    }
}

enum SignOutWording {
    static let base = "Disconnect this phone? You will need a new invitation to connect again."
    /// Items not yet stored by the relay are lost on sign-out.
    static func text(for items: [OutboxItem]) -> String {
        let n = notSent(items)
        return text(messages: n.messages, answers: n.answers)
    }
    static func text(messages: Int, answers: Int) -> String {
        guard let what = counted(messages: messages, answers: answers) else { return base }
        let verb = messages + answers == 1 ? "is" : "are"
        return base + " " + what + " \(verb) still waiting to be sent and will be lost."
    }
    /// Messages and answers the relay has not stored yet (waiting or refused).
    static func notSent(_ items: [OutboxItem]) -> (messages: Int, answers: Int) {
        let waiting = items.filter { $0.sentMessageId == nil }
        return (waiting.filter { $0.kind == .send }.count, waiting.filter { $0.kind == .answer }.count)
    }
    /// The relay refused this phone (401): the line after the sign-out names what was waiting and is now gone.
    static func revoked(notSent n: (messages: Int, answers: Int)) -> String {
        let signedOut = RelayError.unauthorized.localizedDescription
        guard let what = counted(messages: n.messages, answers: n.answers) else { return signedOut }
        let verb = n.messages + n.answers == 1 ? "was" : "were"
        return signedOut + " " + what + " waiting on this phone \(verb) not sent."
    }
    private static func counted(messages: Int, answers: Int) -> String? {
        var parts: [String] = []
        if messages > 0 { parts.append("\(messages) \(messages == 1 ? "message" : "messages")") }
        if answers > 0 { parts.append("\(answers) \(answers == 1 ? "answer" : "answers")") }
        return parts.isEmpty ? nil : parts.joined(separator: " and ")
    }
}

enum WorkspaceAlias {
    static func name(for ws: Workspace) -> String {
        (UserDefaults.standard.dictionary(forKey: "workspaceAlias") as? [String: String])?[ws.id] ?? ws.displayName
    }
    static func set(_ name: String?, for id: String) {
        var aliases = UserDefaults.standard.dictionary(forKey: "workspaceAlias") as? [String: String] ?? [:]
        let clean = name?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        aliases[id] = clean.isEmpty ? nil : clean
        guard aliases != (UserDefaults.standard.dictionary(forKey: "workspaceAlias") as? [String: String] ?? [:]) else { return }
        UserDefaults.standard.set(aliases, forKey: "workspaceAlias")
        UserDefaults.standard.set(UserDefaults.standard.integer(forKey: "workspaceAliasRevision") &+ 1, forKey: "workspaceAliasRevision")
    }
    /// The names the person gave belong to the pairing: gone with it (ORCH-5267).
    static func clear() { UserDefaults.standard.removeObject(forKey: "workspaceAlias") }
}

/// ORCH-4240: TestFlight builds only. Sends the smoothness report by itself after a freeze, to one of the person's own
/// workspaces; off until they turn it on.
struct FreezeReportSettings: View {
    @Environment(AppModel.self) private var model
    @AppStorage(FreezeReports.toKey) private var to = ""
    var body: some View {
        let choices = model.workspaceSummaries.map { (id: $0.id, name: WorkspaceAlias.name(for: $0.workspace)) }
        let name = choices.first { $0.id == to }?.name
        VStack(alignment: .leading, spacing: 6) {
            Toggle("Send it after a freeze", isOn: Binding(get: { name != nil }, set: { to = $0 ? (choices.first?.id ?? "") : "" }))
                .themeFont(17).tint(Theme.brand).disabled(choices.isEmpty).accessibilityIdentifier("freeze-reports")
            // the place is named also with one workspace, where there is nothing to pick
            Text("At most once a day, to the Inbox of \(name ?? choices.first?.name ?? "a workspace"), through your relay.")
                .themeFont(13).foregroundStyle(Theme.muted)
                .fixedSize(horizontal: false, vertical: true)
            if name != nil, choices.count > 1 {
                // a menu, as in Voice settings: the navigationLink style is plain text outside a List and cannot be tapped
                HStack {
                    Text("Workspace").themeFont(17)
                    Spacer(minLength: 8)
                    Picker("Workspace", selection: $to) {
                        ForEach(choices, id: \.id) { Text($0.name).tag($0.id).accessibilityIdentifier("freeze-to-\($0.id)") }
                    }.pickerStyle(.menu).tint(Theme.muted).labelsHidden().accessibilityIdentifier("freeze-reports-workspace")
                }.frame(minHeight: 44).accessibilityElement(children: .combine)
            }
        }.padding(16).frame(maxWidth: .infinity, minHeight: 52, alignment: .leading)
    }
}

struct SettingsView: View {
    @AppStorage("workspaceAliasRevision") private var aliasRevision = 0
    @Environment(AppModel.self) private var model
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var addWorkspace = false
    @State private var confirmSignOut = false
    @State private var signingOut = false
    /// TestFlight builds: the smoothness report file, made when Settings opens (ORCH-4234).
    @State private var perfReport: URL?
    private var statusText: String {
        switch model.connection {
        case .ok: "Connected"
        case .unreachable: "Can't reach the server"
        case .checking: "Checking…"
        }
    }
    private var statusColor: Color {
        switch model.connection { case .ok: Theme.online; case .unreachable: Theme.danger; case .checking: Theme.muted }
    }
    var body: some View {
        let _ = aliasRevision
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    section("Notifications") { MuteAllSettings() }
                    ModelMessage()
                    section("Workspaces") {
                        VStack(spacing: 0) {
                            HStack {
                                Text("Connection").themeFont(17)
                                Spacer()
                                Circle().fill(statusColor).frame(width: 8, height: 8).accessibilityHidden(true)
                                Text(statusText).themeFont(15).foregroundStyle(model.connection == .unreachable ? Theme.danger : Theme.muted)
                            }.padding(16).frame(minHeight: 52).accessibilityElement(children: .ignore)
                                .accessibilityLabel("Connection, \(statusText)").accessibilityIdentifier("settings-connection")
                            ShellDivider()
                            NavigationLink { WorkspacesSettingsView() } label: {
                                TimelineView(.everyMinute) { context in
                                    let all = model.workspaceSummaries.map { (name: WorkspaceAlias.name(for: $0.workspace), status: model.status(of: $0.id, now: context.date)) }
                                    row("square.grid.2x2", SettingsRules.workspaces(all.count), SettingsRules.workspacesLine(all)) { ShellChevron() }
                                }
                            }.buttonStyle(PressStyle()).accessibilityIdentifier("settings-workspaces")
                            ShellDivider().padding(.leading, 16)
                            Button { addWorkspace = true } label: {
                                HStack { Text("Add workspace"); Spacer(); Image(systemName: "plus") }.themeFont(17)
                                    .foregroundStyle(Theme.brand).padding(.horizontal, 16).frame(minHeight: 52).contentShape(Rectangle())
                            }.buttonStyle(PressStyle()).accessibilityIdentifier("add-workspace")
                        }
                    }
                    section("This phone") {
                        VStack(spacing: 0) {
                            NavigationLink { VoiceSettingsView() } label: { row("mic", "Voice", "Voice and languages") { ShellChevron() } }
                                .buttonStyle(PressStyle()).accessibilityIdentifier("voice-settings")
                            ShellDivider().padding(.leading, 16)
                            HStack(spacing: 14) {
                                icon("archivebox")
                                VStack(alignment: .leading, spacing: 4) {
                                    Toggle("Archive old chats automatically", isOn: Binding(get: { model.archive.autoDays > 0 },
                                        set: { model.setAutoArchive(days: $0 ? 7 : 0) }))
                                        .themeFont(17).tint(Theme.brand).accessibilityIdentifier("auto-archive")
                                    Text("A new message brings them back.").themeFont(13).foregroundStyle(Theme.muted)
                                }
                            }.padding(16).frame(minHeight: 52)
                            if model.archive.autoDays > 0 {
                                ShellDivider().padding(.leading, 16)
                                NavigationLink { AutoArchiveDaysView() } label: {
                                    HStack { Text("After"); Spacer(); Text("\(model.archive.autoDays) days").foregroundStyle(Theme.muted); ShellChevron() }
                                        .themeFont(17).padding(16).frame(minHeight: 52).contentShape(Rectangle())
                                }.buttonStyle(PressStyle()).accessibilityIdentifier("auto-archive-days")
                                    .accessibilityLabel("Archive after").accessibilityValue("\(model.archive.autoDays) days")
                            }
                            ShellDivider().padding(.leading, 16)
                            NavigationLink { SecuritySettingsView() } label: { row("lock", SettingsRules.security, SettingsRules.securityLine) { ShellChevron() } }
                                .buttonStyle(PressStyle()).accessibilityIdentifier("security-settings")
                        }
                    }
                    if PerfLog.enabled {
                        section("Test build") {
                            VStack(spacing: 0) {
                                if let perfReport {
                                    ShareLink(item: perfReport) {
                                        HStack(spacing: 12) {
                                            Image(systemName: "gauge.with.dots.needle.33percent").themeFont(20)
                                            VStack(alignment: .leading, spacing: 6) {
                                                Text("Share smoothness report").themeFont(17)
                                                Text("Where this phone stuttered or froze. No message text.").themeFont(13).foregroundStyle(Theme.muted)
                                                    .fixedSize(horizontal: false, vertical: true)
                                            }
                                            Spacer()
                                        }.padding(16).frame(minHeight: 52).contentShape(Rectangle())
                                    }.buttonStyle(PressStyle()).accessibilityIdentifier("share-smoothness-report")
                                } else {
                                    HStack { ProgressView(); Text("Preparing the smoothness report…").themeFont(15).foregroundStyle(Theme.muted) }
                                        .padding(16).frame(maxWidth: .infinity, minHeight: 52, alignment: .leading)
                                }
                                ShellDivider().padding(.leading, 16)
                                FreezeReportSettings()
                            }.task { perfReport = await PerfLog.shared.exportFile() }
                        }
                    }
                    Button { confirmSignOut = true } label: {
                        Text("Sign out").themeFont(17).foregroundStyle(Theme.danger).padding(.horizontal, 12)
                            .frame(maxWidth: .infinity, minHeight: 48, alignment: .leading).contentShape(Rectangle())
                    }.buttonStyle(PressStyle()).accessibilityLabel("Sign out")
                    if confirmSignOut {
                        VStack(alignment: .leading, spacing: 12) {
                            Text(SignOutWording.text(for: model.outbox.items)).themeFont(13).fixedSize(horizontal: false, vertical: true)
                            Button {
                                signingOut = true
                                Task { await model.signOut(); signingOut = false }
                            } label: {
                                HStack { if signingOut { ProgressView() }; Text(signingOut ? "Signing out…" : "Sign out of this phone") }
                            }.buttonStyle(WideButtonStyle(color: Theme.danger)).accessibilityIdentifier("signout-confirm")
                            Button("Cancel") { confirmSignOut = false }.buttonStyle(WideButtonStyle(color: Theme.muted))
                        }.orchCard().disabled(signingOut).id("signout-card")
                    }
                    HStack(spacing: 8) {
                        OrbitMark().frame(width: 24, height: 24)
                        Text("orch for iOS \(Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "1.0")")
                            .themeFont(11).foregroundStyle(Theme.muted)
                    }.frame(maxWidth: .infinity)
                }.padding(16)
            }.onChange(of: confirmSignOut) { _, shown in
                guard shown else { return }
                if reduceMotion { proxy.scrollTo("signout-card", anchor: .bottom) }
                else { withAnimation(Motion.smooth) { proxy.scrollTo("signout-card", anchor: .bottom) } }
            }
        }.background(Theme.bg.ignoresSafeArea()).foregroundStyle(Theme.text)
            .navigationTitle("Settings").navigationBarTitleDisplayMode(.inline).toolbar(.visible, for: .navigationBar)
            .sheet(isPresented: $addWorkspace) { AddWorkspaceView().presentationDetents([.medium, .large]) }
    }
    private func icon(_ symbol: String) -> some View {
        Image(systemName: symbol).themeFont(20).dynamicTypeSize(...DynamicTypeSize.xxxLarge).foregroundStyle(Theme.muted).frame(width: 28).accessibilityHidden(true)
    }
    /// One line of Settings: what it is, how it stands, and what is at its end.
    private func row<End: View>(_ symbol: String, _ title: String, _ line: String, @ViewBuilder end: () -> End) -> some View {
        HStack(spacing: 14) {
            icon(symbol)
            VStack(alignment: .leading, spacing: 6) {
                Text(title).themeFont(17)
                Text(line).themeFont(13).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }.multilineTextAlignment(.leading)
            Spacer(minLength: 0); end()
        }.padding(16).frame(minHeight: 52).contentShape(Rectangle())
    }
    private func section<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Eyebrow(text: title)
            content().background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
        }
        // Larger than this, "workspaces" and "automatically" broke inside the word in these rows (ORCH-6572).
        .dynamicTypeSize(...DynamicTypeSize.accessibility2)
    }
}

/// The words of the Settings lines that stand for a screen behind them (ORCH-6362).
enum SettingsRules {
    static let security = "Security"
    static let securityLine = "Accepted workspaces only, fingerprint"
    static func workspaces(_ count: Int) -> String { count == 0 ? "No workspaces" : count == 1 ? "1 workspace" : "\(count) workspaces" }
    /// "All online", "8 online · Home not reachable", "6 online · 3 not reachable"; without a connection the phone does not know.
    static func workspacesLine(_ all: [(name: String, status: WorkspaceStatus)]) -> String {
        guard !all.isEmpty else { return "Add one with an invitation" }
        if all.contains(where: { $0.status == .offline }) { return WorkspaceStatus.offline.text() }
        let away = all.filter { !$0.status.isOnline }, online = all.count - away.count
        guard !away.isEmpty else { return all.count == 1 ? "Online" : "All online" }
        let names = away.count == 1 ? "\(away[0].name) not reachable" : "\(away.count) not reachable"
        return online == 0 ? names : "\(online) online · " + names
    }
}

/// Settings > Workspaces: each with how it stands; a tap opens its own settings.
struct WorkspacesSettingsView: View {
    @AppStorage("workspaceAliasRevision") private var aliasRevision = 0
    @Environment(AppModel.self) private var model
    var body: some View {
        let _ = aliasRevision
        ScrollView {
            VStack(spacing: 0) {
                ForEach(model.workspaceSummaries) { summary in
                    NavigationLink { WorkspaceSettingsView(workspaceId: summary.id) } label: {
                        HStack(spacing: 12) {
                            WorkspaceBadge(name: WorkspaceAlias.name(for: summary.workspace), icon: summary.workspace.icon, color: summary.workspace.color, size: 42)
                            VStack(alignment: .leading, spacing: 6) {
                                Text(WorkspaceAlias.name(for: summary.workspace)).themeFont(17)
                                TimelineView(.everyMinute) { context in Text(model.status(of: summary.id, now: context.date).text(now: context.date)) }.themeFont(13).foregroundStyle(Theme.muted)
                            }
                            Spacer(); ShellChevron()
                        }.padding(16).frame(minHeight: 64).contentShape(Rectangle())
                    }.buttonStyle(PressStyle()).accessibilityIdentifier("settings-ws-\(summary.id)")
                    if summary.id != model.workspaceSummaries.last?.id { ShellDivider().padding(.leading, 16) }
                }
            }.background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous)).padding(16)
        }.background(Theme.bg.ignoresSafeArea()).foregroundStyle(Theme.text)
            .navigationTitle("Workspaces").navigationBarTitleDisplayMode(.inline)
    }
}

/// Settings > Security: which workspaces may write here, and the fingerprint they compare.
struct SecuritySettingsView: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                ModelMessage()
                VStack(alignment: .leading, spacing: 4) {
                    Toggle("Accepted workspaces only", isOn: Binding(get: { model.signedOnly }, set: { model.setSignedOnly($0) }))
                        .themeFont(17).tint(Theme.brand).accessibilityIdentifier("accepted-only")
                    Text("Messages from a workspace you have not accepted are not shown").themeFont(13).foregroundStyle(Theme.muted)
                }.padding(16).frame(maxWidth: .infinity, minHeight: 52, alignment: .leading)
                    .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                if let fingerprint = PhoneKey.fingerprint() {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("Fingerprint").themeFont(17)
                        Text(fingerprint).themeFont(15, design: .monospaced).foregroundStyle(Theme.text)
                            .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                        Text("Your workspaces show this when they accept this phone. Check that it matches.")
                            .themeFont(13).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
                        // One id on the combined element only: an id on the inner Text too shows up twice (duplicate-id UI test).
                        .accessibilityElement(children: .combine).accessibilityIdentifier("phone-fingerprint")
                        .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                }
            }.padding(16)
        }.background(Theme.bg.ignoresSafeArea()).foregroundStyle(Theme.text)
            .navigationTitle(SettingsRules.security).navigationBarTitleDisplayMode(.inline)
    }
}

struct WorkspaceSettingsView: View {
    let workspaceId: String
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var removing = false
    @State private var busy = false
    private var workspace: Workspace? { model.workspaceSummaries.first { $0.id == workspaceId }?.workspace }
    private var displayName: String { workspace.map { WorkspaceAlias.name(for: $0) } ?? "Workspace" }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                ModelMessage()
                VStack(alignment: .leading, spacing: 10) {
                    Eyebrow(text: "Name")
                    TextField("Workspace name", text: $name).themeFont(17).padding(16)
                        .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous)).accessibilityLabel("Workspace name")
                        .submitLabel(.done).onSubmit { WorkspaceAlias.set(name, for: workspaceId) }
                    Text("Only changes how it looks on this phone.").themeFont(13).foregroundStyle(Theme.muted)
                }
                TimelineView(.everyMinute) { context in
                    let value = MuteRules.notificationsValue(workspace?.mutedUntil, now: context.date)
                    Menu {
                        if value != "On" { Button("Unmute", systemImage: "bell") { changeMute(.off) } }
                        MuteChoices { changeMute($0) }
                    } label: {
                        HStack {
                            Text("Notifications").foregroundStyle(Theme.text).lineLimit(1).minimumScaleFactor(0.7)
                            Spacer()
                            Text(value).foregroundStyle(Theme.muted).lineLimit(1).minimumScaleFactor(0.8)
                            Image(systemName: "chevron.up.chevron.down").themeFont(13).foregroundStyle(Theme.muted).accessibilityHidden(true)
                        }.themeFont(17).padding(16).frame(minHeight: 52).contentShape(Rectangle())
                    }.background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous)).disabled(busy)
                        .accessibilityLabel("Notifications").accessibilityValue(value).accessibilityIdentifier("workspace-notifications")
                }
                Button("Remove from this phone") { removing = true }.buttonStyle(WideButtonStyle(color: Theme.danger, bordered: true)).disabled(busy).accessibilityIdentifier("remove-workspace")
            }.padding(16)
        }.background(Theme.bg.ignoresSafeArea()).foregroundStyle(Theme.text)
            .navigationTitle(displayName).navigationBarTitleDisplayMode(.inline)
            .onAppear { name = workspace.map { WorkspaceAlias.name(for: $0) } ?? "" }
            .onDisappear { if workspace != nil { WorkspaceAlias.set(name, for: workspaceId) } }
            .confirmationDialog("Remove \(displayName) from this phone?", isPresented: $removing, titleVisibility: .visible) {
                Button("Remove", role: .destructive) {
                    busy = true
                    Task {
                        await model.removeWorkspace(workspaceId); busy = false
                        if workspace == nil { WorkspaceAlias.set(nil, for: workspaceId); dismiss() }
                    }
                }
                Button("Cancel", role: .cancel) {}
            } message: { Text("Its chats disappear from this phone. You can add it again with a new invitation.") }
    }
    /// ORCH-3434: the value changes on the tap; only a "no" from the server takes it back (with Try again).
    private func changeMute(_ mute: Mute) {
        Task { await model.setMute(workspaceId, mute) }
    }
}

struct AutoArchiveDaysView: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        ScrollView {
            VStack(spacing: 0) {
                ForEach(ArchiveStore.dayChoices, id: \.self) { days in
                    Button { model.setAutoArchive(days: days) } label: {
                        HStack { Text("\(days) days"); Spacer(); if model.archive.autoDays == days { Image(systemName: "checkmark").foregroundStyle(Theme.brand).accessibilityHidden(true) } }
                            .themeFont(17).padding(16).frame(minHeight: 48).contentShape(Rectangle())
                    }.buttonStyle(PressStyle()).accessibilityAddTraits(model.archive.autoDays == days ? .isSelected : [])
                        .accessibilityIdentifier("auto-archive-\(days)")
                    if days != ArchiveStore.dayChoices.last { ShellDivider().padding(.leading, 16) }
                }
            }.background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous)).padding(16)
            Text("Finished chats move to Archived after a while. A new message brings them back. General chat stays: only its old messages move to Older messages.")
                .themeFont(13).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true).padding(.horizontal, 32)
        }.background(Theme.bg.ignoresSafeArea()).foregroundStyle(Theme.text)
            .navigationTitle("Archive after").navigationBarTitleDisplayMode(.inline)
    }
}

struct VoiceSettingsView: View {
    @Environment(AppModel.self) private var model
    @AppStorage(NewTopicRules.autoMicKey) private var autoMic = false
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                ModelMessage()
                VStack(alignment: .leading, spacing: 10) {
                    VStack(spacing: 0) {
                        row("Voice replies") {
                            Picker("Voice replies", selection: Binding(get: { model.settings.speak }, set: { update(SettingsPatch(speak: $0)) })) {
                                ForEach(PhoneSettings.Speak.allCases, id: \.self) { option in
                                    Text(option == .auto ? "Auto (long answers)" : option == .always ? "Always" : "Never")
                                        .tag(option).accessibilityIdentifier("speak-\(option.rawValue)")
                                }
                            }.accessibilityIdentifier("voice-replies-menu")
                        }
                        ShellDivider().padding(.leading, 16)
                        Toggle("I speak Swiss German", isOn: Binding(get: { model.settings.swissGerman }, set: { update(SettingsPatch(swissGerman: $0)) }))
                            .themeFont(17).tint(Theme.brand).padding(16).frame(minHeight: 52)
                        ShellDivider().padding(.leading, 16)
                        VStack(alignment: .leading, spacing: 4) {
                            Toggle("Start recording right away", isOn: $autoMic).themeFont(17).tint(Theme.brand)
                                .onChange(of: autoMic) { _, _ in model.haptic(.tick) }
                                .accessibilityIdentifier("auto-mic")
                            Text("New ticket opens with the microphone on").themeFont(13).foregroundStyle(Theme.muted)
                        }.padding(16).frame(minHeight: 52)
                    }.background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                    Text("Defaults for all chats").themeFont(13).foregroundStyle(Theme.muted).padding(.horizontal, 16)
                }
                VStack(alignment: .leading, spacing: 10) {
                    Eyebrow(text: "Voice budget")
                    row("Monthly limit (USD)") {
                        Picker("Monthly limit (USD)", selection: Binding(get: { model.settings.ttsCapUsd }, set: { update(SettingsPatch(ttsCapUsd: $0)) })) {
                            ForEach([0, 5, 10, 20, 50], id: \.self) { amount in
                                Text("$\(amount)").tag(Double(amount)).accessibilityIdentifier("limit-\(amount)")
                            }
                        }.accessibilityIdentifier("voice-limit-menu")
                    }.background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                    Text(String(format: "Used this month US$%.2f · left US$%.2f", model.settings.ttsUsedUsdMonth, model.settings.ttsLeftUsd))
                        .themeFont(13).foregroundStyle(Theme.muted).padding(.horizontal, 16)
                }
            }.padding(16)
        }.background(Theme.bg.ignoresSafeArea()).foregroundStyle(Theme.text)
            .navigationTitle("Voice").navigationBarTitleDisplayMode(.inline)

    }
    /// A Settings row: label left, value and menu right.
    private func row<Control: View>(_ label: String, @ViewBuilder control: () -> Control) -> some View {
        let menu = control().pickerStyle(.menu).tint(Theme.muted).labelsHidden().fixedSize()
        // The menu does not say how tall it is once its words wrap: it stood over the rows below. It keeps one line.
        return ViewThatFits(in: .horizontal) {
            HStack { Text(label).themeFont(17); Spacer(minLength: 8); menu }
            VStack(alignment: .leading, spacing: 4) { Text(label).themeFont(17); menu.dynamicTypeSize(...DynamicTypeSize.accessibility1) }
                .padding(.vertical, 12).frame(maxWidth: .infinity, alignment: .leading)
        }.padding(.horizontal, 16).frame(minHeight: 52).accessibilityElement(children: .combine)
    }
    /// ORCH-3434: the switch or menu changes on the tap; only a "no" from the server takes it back (with Try again).
    private func update(_ patch: SettingsPatch) {
        Task { await model.updateSettings(patch) }
    }
}
