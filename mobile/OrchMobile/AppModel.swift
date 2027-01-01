import AuthenticationServices
import Foundation
import Observation
#if canImport(UIKit)
import UIKit
import UserNotifications
#endif
import SafariServices

enum Tab: Hashable { case chats, settings }

/// Everything the views show. Lists come from the relay; only the credentials are stored.
@MainActor @Observable
final class AppModel {
    enum Phase: Equatable { case onboarding, notifyStep, ready }
    enum InviteState: Equatable { case none, found(host: String), connecting }

    // Session
    private(set) var phase: Phase = .onboarding
    private(set) var credentials: Credentials?
    private(set) var invite: PairingLink?
    /// A sign-in with the relay account is running (ORCH-6954), and to which relay (for the client until there is a token).
    private(set) var signingIn = false
    @ObservationIgnored private var signInRelay: URL?
    private(set) var inviteState: InviteState = .none
    /// An invitation opened while this phone is already paired: the Add workspace confirmation takes it (ORCH-2127).
    private(set) var incomingInvite: PairingLink?
    /// An Add workspace sheet is on screen (it takes `incomingInvite` itself; the Chats list then opens no second one).
    @ObservationIgnored var addWorkspaceOpen = false
    /// Invitation codes being redeemed right now: one code goes to the server once, even on a double tap.
    @ObservationIgnored private var redeeming: Set<String> = []
    private(set) var pairedWorkspaces: [WorkspaceRef] = []

    // Data
    /// Bumps whenever the content the derived data is built from (tickets, chat data, conversation inputs) changes; the
    /// derived values rebuild lazily, once per bump. Read marks, the outbox, the last contacts and the clock are their own
    /// parts (ORCH-4238): a view redraws only for the parts the value it read is built from.
    private(set) var contentRevision = 0
    @ObservationIgnored private var derivedCache = DerivedCache()
    #if DEBUG
    /// How often the workspace summaries (the expensive derived value) were rebuilt (tests: 4 reads without a change = 1 rebuild).
    var derivedRebuilds: Int { derivedCache.rebuilds }
    /// Perf tests: drop every derived value, as any change of an input does.
    func invalidateDerivedForTests() { contentRevision &+= 1 }
    /// Perf tests: forget the per-workspace summaries too, so the next read is a full rebuild.
    func dropSummaryMemoForTests() { summaryMemo = [:]; summaryKeys = WorkspaceSummaryKey.Memo(); ticketsMemo.drop(); contentRevision &+= 1 }
    #endif
    private(set) var workspaces: [Workspace] = [] { didSet { contentRevision &+= 1; rebuildGroups(); rememberSpaceChats() } }
    /// "<workspace>|<ticket>" of every Space chat this phone was told of: also after the Space is finished and left the
    /// list its chat never turns into a ticket row (ORCH-4228).
    private(set) var spaceChats = Set(UserDefaults.standard.stringArray(forKey: "spaceChats") ?? []) { didSet { contentRevision &+= 1 } }
    private func rememberSpaceChats() {
        let all = spaceChats.union(SpaceRules.chatKeys(workspaces))
        guard all != spaceChats else { return }
        spaceChats = all
        UserDefaults.standard.set(all.sorted(), forKey: "spaceChats")
    }
    /// Workspace id -> when it was last heard from (ORCH-4238). It moves with every read of the list, so it is kept apart
    /// from `workspaces`: there it emptied all prepared data and redrew every screen once a minute. Read `lastSeen(of:)`;
    /// the `lastSeen` inside `workspaces` is the one from its last other change.
    private(set) var contacts: [String: String] = [:]
    func lastSeen(of workspaceId: String) -> String? { contacts[workspaceId] ?? workspace(workspaceId)?.lastSeen }
    /// The workspace with its newest last contact.
    func current(_ w: Workspace) -> Workspace { var w = w; w.lastSeen = contacts[w.id] ?? w.lastSeen; return w }
    /// A new list: only what changed is set, and a moved last contact alone is no change of the list.
    private func setWorkspaces(_ new: [Workspace]) {
        let seen = Dictionary(new.compactMap { w in w.lastSeen.map { (w.id, $0) } }, uniquingKeysWith: { a, _ in a })
        let same = workspaces.count == new.count && zip(workspaces, new).allSatisfy { $0.sameExceptContact($1) }
        if contacts != seen { contacts = seen; contactsUnsaved = true }
        if !same { workspaces = new }
    }
    @ObservationIgnored private var contactsUnsaved = false
    private(set) var questions: [Question] = [] { didSet { contentRevision &+= 1 } }
    /// Texts between this phone and its workspaces, newest first.
    private(set) var messages: [PhoneMessage] = [] { didSet { contentRevision &+= 1; if skipGroupRebuild { skipGroupRebuild = false } else { rebuildGroups() } } }
    /// Set by `merge` when no new or changed message can affect the groups (no group message, none from this phone).
    @ObservationIgnored private var skipGroupRebuild = false
    private(set) var groups = GroupSnapshot(groups: [], dropped: [])
    /// Newest work update per ticket (`GET /v1/phone/updates`).
    private(set) var updates: [TicketUpdate] = [] { didSet { contentRevision &+= 1 } }
    /// question message id -> the answer this phone sent
    private(set) var answers: [String: String] = [:] { didSet { contentRevision &+= 1 } }
    /// question message id -> when this phone's answer was sent (this run only; the Make ticket card's 2-min wait)
    private(set) var answerSentAt: [String: Date] = [:]
    /// questions someone else answered first (409): `answers` then holds their answer
    private(set) var answeredElsewhere: Set<String> = []
    /// questions the relay refused an answer for with 409 taken_back (this run): their cards are gone
    private(set) var takenBackRefused: Set<String> = []
    /// When this phone first learned that a question was answered on the computer (shown as its time).
    private(set) var answeredElsewhereAt: [String: Date] = [:]
    private(set) var isLoading = false
    private(set) var hasLoaded = false
    /// When the last refresh succeeded (drives "Last updated ...").
    private(set) var lastUpdated: Date?
    /// Spoken to VoiceOver by the views (answer sent, message sent, errors).
    private(set) var announcement: String?
    /// Bumps on each successful answer / send (drives haptics).
    private(set) var answerTick = 0
    /// Bumped for announcements that are not an answer, send or error (e.g. answered on the computer).
    private(set) var noticeTick = 0
    private(set) var sendTick = 0
    private(set) var errorTick = 0
    /// Haptics (ORCH-3434, owner pick 8 Dec: actions only), played by RootView at the touch, never after the server answered.
    /// Only "Not sent" comes later, as it is the server's no. Opening a row stays silent.
    private(set) var hapticTicks: [Haptic: Int] = [:]
    func haptic(_ kind: Haptic) { hapticTicks[kind, default: 0] &+= 1 }
    func hapticCount(_ kind: Haptic) -> Int { hapticTicks[kind, default: 0] }
    /// The lists are checked in the back after an answer; the card never waits for it (one at a time).
    @ObservationIgnored var reconcileTask: Task<Void, Never>?
    var message: String?            // plain error / info line
    /// Transport health, separate from `message`: only a network failure marks the link down; a failed action does not.
    private(set) var transportDown = false

    /// The workspaces hidden on this phone (ORCH-6215, HiddenHere.swift).
    var hiddenHere = HiddenWorkspaces.load() { didSet { guard hiddenHere != oldValue else { return }; contentRevision &+= 1; hiddenHere.save() } }
    @ObservationIgnored let hiddenFlight = SingleFlight()
    /// The entries of Needs you marked as read on this phone (ORCH-6352, NeedsRead.swift).
    var needsRead = NeedsRead.load() { didSet { if needsRead != oldValue { needsRead.save() } } }
    /// The filter of the Tickets page (ORCH-6353, TicketFilter.swift): kept, so it is there at the next start.
    var ticketFilter = TicketFilter.load() { didSet { if ticketFilter != oldValue { ticketFilter.save() } } }
    /// Read all (ORCH-6215, ReadAll.swift): the one that can still be taken back, and per chat key what the person's
    /// other devices still have to hear (the value: how many news it took in), kept over a restart.
    @ObservationIgnored var readAllUndo: ReadAllUndo?
    @ObservationIgnored var readAllTimer: Task<Void, Never>?
    @ObservationIgnored var readAllDelay: Duration = ArchiveToast.duration
    @ObservationIgnored let readAllFlight = SingleFlight()
    var readAllWaiting: [String: Int] = UserDefaults.standard.dictionary(forKey: AppModel.readAllKey) as? [String: Int] ?? [:] {
        didSet {
            guard readAllWaiting != oldValue else { return }
            contentRevision &+= 1
            if readAllWaiting.isEmpty { UserDefaults.standard.removeObject(forKey: Self.readAllKey) } else { UserDefaults.standard.set(readAllWaiting, forKey: Self.readAllKey) }
        }
    }

    // Navigation
    var tab: Tab = .chats { didSet { PerfLog.shared.show(tab: tab, route: path.last) } }
    /// Chats navigation stack (workspace chat, ticket chat, new chat, info).
    var path: [ChatRoute] = [] { didSet { PerfLog.shared.show(tab: tab, route: path.last) } }
    /// Push tap: the question the open chat scrolls to.
    var focusedQuestion: String?
    /// "Write your own" on Needs you (ORCH-5922): the answer the chat puts in its message box when it opens.
    struct ReplyOnOpen: Equatable { let chat: ConversationID; let preview: ReplyPreview }
    var replyOnOpen: ReplyOnOpen?
    /// Every question seen since launch, so an answered one stays in its chat.
    private(set) var questionLog: [String: Question] = [:] { didSet { contentRevision &+= 1 } }
    /// Read state per chat (client only, kept in UserDefaults): its own store (ReadMarks.swift).
    @ObservationIgnored let reads = ReadMarks()
    var readState: ReadState { reads.state }
    /// Archive, delete and auto-archive of chats: phone-local (ArchiveStore.swift).
    private(set) var archive = ArchiveStore.load() { didSet { contentRevision &+= 1 } }
    /// Everything the phone writes (texts, voice, photos, files, locations, feedback, answers): durable, retried with the same client_id.
    private(set) var outbox: Outbox
    /// Per-phone settings kept on the relay (read aloud, Swiss German, monthly cap).
    private(set) var settings = PhoneSettings() { didSet { contentRevision &+= 1 } }
    /// Where `settings` comes from: what the relay said and the changes on their way. Change them only through it.
    @ObservationIgnored private var settingsLine = SettingsLine() { didSet { let now = settingsLine.shown; if settings != now { settings = now } } }
    /// Cursor for older messages (`GET /v1/phone/messages?after=`); nil = everything loaded.
    private(set) var messagesNext: String?
    // The new message format (ORCH-2600, MessageV2.swift): items of `GET /v1/phone/items`, folded.
    /// Command cards, the Always list and read marks the workspaces sent; rebuilt from the items as they come.
    private(set) var v2 = V2Fold() { didSet { contentRevision &+= 1; if groupLines.read(v2.notes) { rebuildGroups() } } }
    /// The group lines among the feed's notes (ORCH-6756, GroupLines.swift).
    @ObservationIgnored private var groupLines = GroupLines()
    @ObservationIgnored private var textsMemo = InputMemo<TextSources, [PhoneMessage]> { GroupLines.merged($0.messages, $0.lines) }
    /// Every text the chats and groups show, newest first: the older list and the group lines of the feed.
    private var texts: [PhoneMessage] { textsMemo.value(TextSources(messages: messages, lines: groupLines.lines)) }
    /// Load on open (ORCH-3541, AppModel+Load.swift): per "<workspace>|<ticket>", a load on its way or one that failed.
    var ticketLoads: [String: TicketLoad] = [:]
    /// The search that also asks the computers (ORCH-5923, AppModel+Find.swift); nil = nothing asked.
    var ticketFind: TicketFind?
    /// Files of a ticket that are on their way after a tap (ORCH-5924, AppModel+File.swift), by `FileFetch.key`.
    var fileFetches: Set<String> = []
    /// When each ticket's full page was last asked for (not shown; one ask per ticket per `TicketLoad.again`).
    @ObservationIgnored var ticketLoadAsked: [String: Date] = [:]
    /// An ask whose wait was cut off (the screen closed before the page came): the full page's revision it started
    /// from and when it was sent (ORCH-5504, AppModel+Load.swift).
    @ObservationIgnored var ticketLoadCut: [String: (base: Int?, at: Date)] = [:]
    /// Where the next `GET /v1/phone/items` goes on from (in memory: a new start reads the list again, oldest first).
    var v2Cursor: String?
    /// The relay has no item list (an older relay): asked again after a new start.
    var v2Missing = false
    /// The relay has the one device feed `/v1/feed` (§12, ORCH-2834): nil = not asked yet this start, false = an older
    /// relay (404; the phone keeps `/v1/phone/items` until the cut-over).
    var feedState: Bool?
    /// Where the next `GET /v1/feed` (and the live stream) goes on from: the relay's cursor, never a time.
    var feedCursor: String?
    /// Read the whole feed again with the next pull (ORCH-5779: a workspace was accepted, or its listed key changed).
    @ObservationIgnored var feedReread = false
    /// This start told the relay what the phone reads.
    var v2CapsTold = false
    /// Live feed items not shown yet: applied together a moment later, so a burst of items redraws once (ORCH-3276).
    @ObservationIgnored var livePending: [PhoneItem] = []
    @ObservationIgnored var liveFlushTask: Task<Void, Never>?
    /// A pull of `/v1/feed` is on its way: live items wait for its end (its fold was taken before they came).
    @ObservationIgnored var feedPulling = false
    /// How long a live item may wait for the next ones before they are shown (tests set it to zero).
    @ObservationIgnored var liveBatchDelay: Duration = .milliseconds(300)
    /// command id -> the choice being sent; grant id -> "take_back" while the Take back is on its way.
    private(set) var v2Pending: [String: String] = [:]
    /// A decision keeps its client_id on every retry of the same choice (§3.1).
    var v2ClientIds: [String: String] = UserDefaults.standard.dictionary(forKey: "v2ClientIds") as? [String: String] ?? [:]
    /// The message of a choice whose reply did not come, kept so a retry sends the very same one (§3.1, ORCH-5612).
    var v2Choices: [String: JSONValue] = (UserDefaults.standard.data(forKey: "v2Choices")).flatMap { try? JSONDecoder().decode([String: JSONValue].self, from: $0) } ?? [:] {
        didSet { UserDefaults.standard.set(try? JSONEncoder().encode(v2Choices), forKey: "v2Choices") }
    }
    /// The read mark (chat lines) last sent per ticket chat key, so the same mark is not sent twice.
    /// The tickets pinned on this phone, newest first (the Tickets tab, ORCH-5923; TicketPins.swift).
    var ticketPins: [PinnedTicket] = TicketTabRules.load() { didSet { TicketTabRules.save(ticketPins) } }
    var v2ReadSent: [String: Int] = UserDefaults.standard.dictionary(forKey: "v2ReadSent") as? [String: Int] ?? [:]
    /// Read marks from the workspaces already applied here, per chat id.
    var v2ReadApplied: [String: Int] = [:]
    func setV2(_ f: V2Fold) { if v2 != f { v2 = f; v2Changed.fire() } }
    /// ORCH-4237: one refresh and one feed pull at a time; a call while one runs waits for one more pass after it.
    @ObservationIgnored let refreshFlight = SingleFlight()
    @ObservationIgnored let feedFlight = SingleFlight()
    /// Fires when the fold changed (a pull, a live batch, a push): opening a ticket waits on it instead of a timer.
    @ObservationIgnored let v2Changed = ChangeSignal()
    /// Grows on every sign-out or new pairing: a refresh, pull or live stream started before it drops what it fetched.
    @ObservationIgnored var dataGeneration = 0
    /// The live stream is connected now: it brings new items within a moment, so nothing needs to poll for them.
    @ObservationIgnored var liveUp = false
    /// The pause before the stream is tried again, and between two looks whether the relay has one (tests shorten them).
    @ObservationIgnored var livePause: (Int) -> Duration = { AppModel.livePause(after: $0) }
    @ObservationIgnored var liveWait: Duration = .seconds(10)
    /// Texts typed but not sent yet, one per chat, kept over a restart (DraftStore.swift).
    @ObservationIgnored let drafts: DraftStore
    /// When the last refresh ended (a return to the app refreshes when this is older than a moment).
    @ObservationIgnored var lastRefreshAt: Date?
    func setV2Pending(_ id: String, _ v: String?) { v2Pending[id] = v }
    /// ORCH-3999: a request answer the relay took (card id -> option id), and one that did not go (card id -> option id).
    /// The card keeps the chosen answer in sight with its ticks or "Not sent" instead of showing its buttons again as if
    /// nothing happened. The taken one outlives `v2Pending`, which a settled fold clears (the relay settles at once).
    private(set) var v2Accepted: [String: String] = [:] { didSet { contentRevision &+= 1 } }   // the tickets read it (ORCH-6276)
    private(set) var v2Failed: [String: String] = [:]
    func setV2Answer(_ id: String, accepted: String?? = nil, failed: String?? = nil) {
        if let accepted { v2Accepted[id] = accepted }
        if let failed { v2Failed[id] = failed }
    }
    /// ORCH-5780: a request's answer in its undo window (card id -> choice), and the own words last sent per card, so the
    /// card can show them (memory only; the relay and the ticket keep them).
    struct ChosenRequest { let card: RequestCard; let option: RequestCard.Option; var at = Date()
        /// Seconds an answer tapped on a notification waits (ORCH-5927); nil = the card's own undo window.
        var hold: Double? = nil
    }
    /// How long a tap on "Answered: ..." takes an answer back. Longer than on a card: the person has to read the notification first.
    @ObservationIgnored var heldDelay: Duration = .seconds(8)
    /// Says on the notification what became of the answer (tests listen here).
    @ObservationIgnored var noticeSaid: (String, String, AnswerNotice) async -> Void = { id, ws, n in await n.post(messageId: id, workspace: ws) }
    private(set) var v2Chosen: [String: ChosenRequest] = [:]
    func setV2Chosen(_ id: String, _ c: ChosenRequest?) { v2Chosen[id] = c }
    @ObservationIgnored var v2ChosenTimers: [String: Task<Void, Never>] = [:]
    var v2OwnWords: [String: String] = [:]
    func setReadState(_ r: ReadState) { reads.set(r) }
    /// Read-aloud player (Speech.swift).
    let speech: SpeechPlayer
    /// question id -> option waiting out the undo window before it is sent
    private(set) var pendingAnswers: [String: String] = [:]
    /// When each pending answer was tapped: the visible countdown counts from this, not from when the card appeared.
    private(set) var pendingAnswerAt: [String: Date] = [:]
    private(set) var sendingAnswers: Set<String> = []
    private var undoTimers: [String: Task<Void, Never>] = [:]
    /// 2 s undo window (owner, 15 Dec, ORCH-4230 q1: 5 s held every answer back); UI tests widen it with `-undoSeconds N`.
    static let defaultUndoSeconds: Double = 2
    var undoDelay: Duration = {
        let v = UserDefaults.standard.double(forKey: "undoSeconds")
        return .milliseconds(Int((v > 0 ? v : AppModel.defaultUndoSeconds) * 1000))
    }()
    var undoSeconds: Double { Double(undoDelay.components.seconds) + Double(undoDelay.components.attoseconds) / 1e18 }
    var notificationsEnabled = true


    let useMock: Bool
    /// Workspaces the person accepted on this phone (ORCH-1204); the mock relay keeps them in memory.
    let trust: TrustStore
    /// Each signed message and question is checked once (ORCH-4235): the verdict is reused while its key holds.
    @ObservationIgnored let verdicts = SignatureVerdicts()
    /// Validly signed messages from a workspace not accepted yet: shown only after Accept (never acted on).
    private(set) var held: [String: [PhoneMessage]] = [:]
    /// Ids of messages refused per workspace (a wrong, missing or changed signature, or the relay's copy differs).
    private(set) var notValid: [String: Set<String>] = [:]
    /// Ids of messages per workspace that only "Accepted workspaces only" holds back (ORCH-5621): no envelope, from a
    /// workspace the person has not accepted (an older orch). Nothing was changed, so they are counted apart from
    /// `notValid`, and turning the switch off empties the count.
    private(set) var needsUpdate: [String: Set<String>] = [:]
    /// "Accepted workspaces only" (Settings, ORCH-2517; contracts/msgsig.md): this phone's own switch, kept on this
    /// phone. On: a message without an envelope is not shown, from any workspace. No relay and no message can change
    /// it, only the person.
    private(set) var signedOnly: Bool
    static let signedOnlyKey = "signedOnly"
    /// The in-process fake when `useMock` (tests flip its offline/delivery switches).
    let mock: MockRelay?
    @ObservationIgnored var sendingDrops = false
    /// An upload answer came while a pass ran: one more pass after it (ORCH-4004).
    @ObservationIgnored var sendDropsAgain = false
    private let session: URLSession
    let voiceMode: VoiceInput.Mode

    let outboxDirectory: URL
    /// Commands waiting to be sent again, read from their file once (AppModel+V2 `kept`).
    @ObservationIgnored var keptCommands: [JSONValue]?
    /// The last pull of the feed got to its end: only then an Accept that waited goes out (ORCH-6361).
    @ObservationIgnored var feedWhole = false
    /// Forgets the logins and pages of the in-app browser (Safari view); tests put their own in.
    static var clearBrowser: () -> Void = { SFSafariViewController.DataStore.default.clearWebsiteData(completionHandler: nil) }
    private let defaults: UserDefaults
    private let credentialStore: any CredentialStore
    /// The last credential read failed without saying the pairing is gone: queue and snapshot are kept, and the next
    /// refresh or return to the app reads again.
    private(set) var credentialsUnavailable = false
    /// Last known lists on disk (LocalSnapshot.swift): shown at launch before the first refresh answers.
    private let snapshotURL: URL
    /// Rows came from the snapshot: the Chats list shows them instead of the loading skeleton while the first refresh runs.
    private(set) var restoredFromSnapshot = false
    @ObservationIgnored private var snapshotTask: Task<Void, Never>?
    @ObservationIgnored private var snapshotRevision = -1
    /// The kept lists are being read (off the main thread, ORCH-5789); nothing is fetched, sent or written before they are shown.
    @ObservationIgnored private var restoring: Task<Void, Never>?
    /// When old tickets were last let go, and how many were left (AppModel+V2 `tidied`).
    @ObservationIgnored var feedTidied: (at: Date, tickets: Int) = (Date(), 0)
    /// Debounce before a changed state is written (tests shorten it).
    @ObservationIgnored var snapshotDelay: Duration = .seconds(2)
    /// The Chats list shows the loading placeholder only when there is nothing to show yet.
    var showsLoadingPlaceholder: Bool { !hasLoaded && !restoredFromSnapshot }
    static let installedMarkerKey = "installedMarker"
    static let credentialsUnavailableMessage = "orch can't read this phone's sign-in right now. Unlock your iPhone, then open orch again."
    static let credentialsNotSavedMessage = "This iPhone couldn't save its sign-in, so setup did not finish. Restart your iPhone, then open a new invitation."
    static let pairAgainMessage = "This phone needs to be paired again. Ask the person who invited you for a new invitation."

    init(useMock: Bool = AppModel.configuredMock, session: URLSession = .shared,
         voiceMode: VoiceInput.Mode = AppModel.configuredVoice, outboxDirectory: URL = Outbox.defaultDirectory(),
         speechCache: URL = SpeechPlayer.defaultCacheDirectory, systemAudioControls: Bool = true,
         defaults: UserDefaults = .standard, credentialStore: any CredentialStore = KeychainCredentials(),
         pendingSignOut: PendingSignOut.Store? = nil) {
        self.useMock = useMock
        self.pendingSignOut = pendingSignOut ?? (useMock ? .memory() : .keychain)
        self.trust = useMock ? .memory() : .appKeychain
        let mock = useMock ? MockRelay(today: Self.configuredMock) : nil
        self.mock = mock
        self.session = session
        self.voiceMode = voiceMode
        self.outboxDirectory = outboxDirectory
        self.drafts = DraftStore(besideOutbox: outboxDirectory)
        self.defaults = defaults
        self.signedOnly = AppModel.signedOnlyAtStart(defaults, useMock: useMock)
        self.credentialStore = credentialStore
        self.snapshotURL = LocalSnapshotStore.url(besideOutbox: outboxDirectory)
        var read = credentialStore.read()
        // The keychain outlives deleting the app. No marker in this app container = a fresh install: drop the stale pairing
        // quietly and show the welcome screen (the red "signed out" message is only for a real sign-out/revoke while installed).
        // A failed read says nothing about a fresh install (the app may have been woken before the first unlock): keep all.
        if !defaults.bool(forKey: AppModel.installedMarkerKey), !read.isUnavailable {
            credentialStore.delete(); PhoneKey.delete(); trust.clear(); if !useMock { TrustStore.savePhoneId(nil) }
            defaults.removeObject(forKey: "pairedPhoneId")
            defaults.set(true, forKey: AppModel.installedMarkerKey)
            read = .missing
        }
        let creds = read.credentials
        // Unreadable credentials: the queue stays with the phone id it was paired as. An unknown owner opens nothing,
        // so no queued item is dropped as "another phone's".
        let owner = creds?.phoneId ?? (read.isUnavailable ? defaults.string(forKey: "pairedPhoneId") ?? "" : "")
        // Every stored property is set first; only then is `self` used (the Observation macros need that).
        let holder = ClientHolder()
        let box = Outbox(directory: outboxDirectory, phone: owner)
        self.outbox = box
        self.speech = SpeechPlayer(fetch: { id, lang in try await holder.client().speech(messageId: id, lang: lang) },
                                   cacheDirectory: speechCache, systemControls: systemAudioControls)
        holder.make = { [weak self] in self?.client }
        switch read {
        case .found(let c):
            credentials = c; phase = .ready; if !useMock { TrustStore.savePhoneId(c.phoneId) }
            restoreSnapshot(phoneId: c.phoneId)
        case .unavailable:
            // Known owner: the last rows and the queue stay on screen. Unknown: the welcome screen, nothing wiped.
            credentialsUnavailable = true; message = AppModel.credentialsUnavailableMessage
            if !owner.isEmpty { phase = .ready; restoreSnapshot(phoneId: owner) }
        case .missing:
            box.wipe(); drafts.wipe(); KeptCommands.wipe(besideOutbox: outboxDirectory)
            if defaults.object(forKey: "pairedPhoneId") != nil {
                Self.forgetOpened()
                message = AppModel.pairAgainMessage
                defaults.removeObject(forKey: "pairedPhoneId")
            }
            LocalSnapshotStore.delete(at: snapshotURL)
        }
        memoryWarning = NotificationCenter.default.addObserver(forName: UIApplication.didReceiveMemoryWarningNotification,
                                                               object: nil, queue: nil) { [bytes = blobCache] _ in
            bytes.empty(); NotificationCenter.default.post(name: .orchTextMemoEmpty, object: nil)
        }
    }

    /// Reads the credentials again after an unavailable read (refresh, back in the app). Found: carry on with the same
    /// queue and rows. Missing now: a real sign-out, handled like one at launch. Still unavailable: keep waiting.
    func reloadCredentialsIfNeeded() {
        guard credentialsUnavailable else { return }
        let read = credentialStore.read()
        if read.isUnavailable { return }
        credentialsUnavailable = false
        if !defaults.bool(forKey: AppModel.installedMarkerKey) {
            // The launch could not tell a fresh install apart; now it can: drop the stale pairing quietly, as at launch.
            credentialStore.delete(); PhoneKey.delete(); trust.clear(); if !useMock { TrustStore.savePhoneId(nil) }
            reset()
            defaults.set(true, forKey: AppModel.installedMarkerKey)
            return
        }
        switch read {
        case .unavailable: return
        case .found(let c):
            credentials = c; phase = .ready
            if !useMock { TrustStore.savePhoneId(c.phoneId) }
            defaults.set(c.phoneId, forKey: "pairedPhoneId")
            if outbox.phone != c.phoneId { outbox = Outbox(directory: outboxDirectory, phone: c.phoneId) }
            if !hasLoaded && !restoredFromSnapshot && restoring == nil { restoreSnapshot(phoneId: c.phoneId) }
            if message == AppModel.credentialsUnavailableMessage { message = nil }
        case .missing:
            let paired = defaults.object(forKey: "pairedPhoneId") != nil
            PhoneKey.delete(); trust.clear(); if !useMock { TrustStore.savePhoneId(nil) }
            reset()
            if paired { message = AppModel.pairAgainMessage }
        }
    }

    /// Cold launch: the last known rows, read and tidied off the main thread (ORCH-5789: with 2,000 tickets the first
    /// picture waited over a second for them), then shown. Everything that fetches, sends or writes waits for `restored()`.
    private func restoreSnapshot(phoneId: String) {
        let url = snapshotURL, generation = dataGeneration, waiting = waitingTickets
        restoring = Task { [weak self] in
            let kept = await Task.detached(priority: .userInitiated) {
                var s = LocalSnapshotStore.load(from: url, phoneId: phoneId)
                s?.forgetOld(waiting: waiting)
                return s
            }.value
            guard let self, generation == self.dataGeneration else { return }   // signed out meanwhile
            if let kept { self.show(kept) }
            self.restoring = nil
        }
    }

    /// Returns once the kept lists are shown (at once when nothing is being read).
    func restored() async { await restoring?.value }

    private func show(_ s: LocalSnapshot) {
        let sp = PerfSignpost.begin("AppModel.restoreSnapshot"); defer { PerfSignpost.end(sp) }
        workspaces = s.workspaces
        // ORCH-4235: the rows were checked before they were saved; while the key that signed each one is still accepted
        // it is shown at once, without a check on the main thread
        verdicts.restore(s.verdicts ?? [:], messages: s.messages, questions: s.questions)
        // With the switch on, kept questions get the full check again before the first frame (never an unchecked row).
        questions = signedOnly ? checkedQuestions(s.questions) : s.questions
        questionLog = signedOnly ? s.questionLog.filter { $0.value.message.envelope != nil } : s.questionLog
        updates = s.updates
        ownReviews.merge(s.ownReviews ?? [:]) { now, _ in now }
        answers = s.answers
        messagesNext = s.messagesNext
        if let kept = s.feed, var fold = kept.fold, feedCursor == nil, v2 == V2Fold() {   // ORCH-3535: go on from here
            if fold.checked != true { fold.recheck(feedKeys) }   // saved by an app that did not check the feed (ORCH-5779)
            // accepted, but the app ended before the feed was read again
            let accepted = trust.accepted()
            if fold.waiting?.contains(where: { !$0.value.isEmpty && accepted[$0.key] != nil }) == true { feedReread = true }
            if fold.oldPages == true { feedReread = true }
            v2 = fold; feedCursor = kept.cursor; feedTidied = (Date(), fold.tickets.count)
        }
        merge(s.messages)
        lastUpdated = s.savedAt
        restoredFromSnapshot = true
        snapshotRevision = contentRevision
    }

    /// Writes the current lists a moment after the last change (never while nothing changed since the last write).
    private func scheduleSnapshot() {
        guard credentials != nil, contentRevision != snapshotRevision else { return }
        snapshotTask?.cancel()
        snapshotTask = Task { [weak self, delay = snapshotDelay] in
            try? await Task.sleep(for: delay)
            if Task.isCancelled { return }
            self?.persistSnapshotNow()
        }
    }

    /// Hands the current lists to the background writer now.
    func persistSnapshotNow() {
        snapshotTask?.cancel(); snapshotTask = nil
        // while the kept lists are still being read, writing would replace them with empty ones
        guard restoring == nil, let phone = credentials?.phoneId, contentRevision != snapshotRevision else { return }
        snapshotRevision = contentRevision
        let listed = ticketOnly.isEmpty ? messages : messages.filter { !ticketOnly.contains($0.id) }
        let kept = LocalSnapshot.kept(listed, wholeTo: messagesWholeTo)
        let cut = listed.count > kept.count
        LocalSnapshotStore.save(LocalSnapshot(phoneId: phone, savedAt: lastUpdated ?? Date(), workspaces: workspaces.map(current), questions: questions,
            questionLog: questionLog, messages: kept, updates: updates, answers: answers,
            ownReviews: ownReviews, messagesNext: cut ? nil : messagesNext, feed: feedCursor.map { KeptFeed(cursor: $0, fold: v2) },
            verdicts: verdicts.saved(messages: kept, questions: questions)), to: snapshotURL)
    }

    /// The ticket of a sent message by its client_id (from the list, else the workspace's ack).
    func ticket(forClientId clientId: String, firstId: String? = nil) -> String? {
        guard let mine = messages.first(where: { ($0.clientId ?? $0.message.body.clientId) == clientId || ($0.id == firstId && firstId != nil) }) else { return nil }
        return mine.message.ticket ?? ack(for: mine.id)?.ticket
    }
    /// Extra takes that waited for their topic go to it as soon as the workspace has acked the first take; before that they
    /// leave once the relay listed the first take (ORCH-3546).
    func resolveJoinedTakes() {
        outbox.resolveJoins(ticketFor: { ticket(forClientId: $0) },
                            messageFor: { c in messages.first(where: { $0.fromPhone && ($0.clientId ?? $0.message.body.clientId) == c })?.id })
    }

    /// The app is leaving the foreground (inactive/background, or being swiped away): hands the lists to the writers now and waits
    /// until the snapshot and the outbox index are on disk, inside a background task so iOS does not suspend the process first.
    func persistForBackground() {
        // ORCH-4238: a last contact that moved alone is written here, not every minute
        if contactsUnsaved { contactsUnsaved = false; snapshotRevision = -1 }
        persistSnapshotNow()
        let url = snapshotURL
        #if canImport(UIKit)
        let app = UIApplication.shared
        let holder = BackgroundTaskHolder()
        holder.id = app.beginBackgroundTask(withName: "orch-persist") { MainActor.assumeIsolated { holder.end() } }
        #endif
        outbox.submitCurrentIndex(); drafts.saveNow()
        DispatchQueue.global(qos: .userInitiated).async {
            LocalSnapshotStore.flush(at: url)
            Outbox.flushAllWrites(); DraftStore.flush(); ReadMarks.flush()
            #if canImport(UIKit)
            DispatchQueue.main.async { MainActor.assumeIsolated { holder.end() } }
            #endif
        }
    }

    /// Lets the (Sendable) speech fetch reach the current client, which changes with sign-in.
    private final class ClientHolder: @unchecked Sendable {
        var make: (@MainActor @Sendable () -> (any RelayAPI)?)?
        func client() async throws -> any RelayAPI {
            guard let make, let c = await make() else { throw RelayError.unauthorized }
            return c
        }
    }

    /// `-relayMode mock` (launch argument or UserDefaults, UI tests) uses the in-process mock; every real build talks to the relay named in the invitation.
    static var configuredMock: Bool { UserDefaults.standard.string(forKey: "relayMode") == "mock" }
    /// `-voiceFile <path>`: an audio file stands in for the microphone (real-relay check in the Simulator).
    static var configuredVoice: VoiceInput.Mode {
        let d = UserDefaults.standard
        if let path = d.string(forKey: "voiceFile") { return .file(URL(fileURLWithPath: path)) }
        if d.bool(forKey: "fakeVoice") { return .scripted }
        #if targetEnvironment(simulator)
        return configuredMock ? .scripted : .live
        #else
        return .live
        #endif
    }

    var relayClient: any RelayAPI { client }
    private var client: any RelayAPI {
        if let mock { return mock }
        let c = credentials
        return URLSessionRelayClient(base: c?.relay ?? signInRelay ?? invite?.relay ?? URL(string: "https://relay.invalid")!, credentials: c, session: session)
    }

    enum Connection { case checking, ok, unreachable }
    var connection: Connection { Self.connection(transportDown: transportDown, hasLoaded: hasLoaded) }
    /// A failed action (bad answer, server refusal) is not "offline": only a transport failure is.
    static func connection(transportDown: Bool, hasLoaded: Bool) -> Connection {
        transportDown ? .unreachable : (hasLoaded ? .ok : .checking)
    }
    /// Network failures (no route, timeout, relay unreachable) count as transport errors; API refusals do not.
    static func isTransportError(_ error: Error) -> Bool { isOffline(error) }
    /// P49: pairing failed because the invitation itself is no good (expired, used, unknown); a new one is needed.
    private(set) var inviteNeedsReplacement = false
    var lastUpdatedText: String? {
        guard let lastUpdated else { return nil }
        let now = Date()
        if now.timeIntervalSince(lastUpdated) < 60 { return "Last updated just now" }
        return "Last updated \(SharedISO.relative.localizedString(for: min(lastUpdated, now), relativeTo: now))"
    }

    var relayHost: String { credentials?.relay.host ?? invite?.host ?? "your server" }
    var phoneName: String { credentials?.phoneName ?? "This iPhone" }
    /// "Your tickets": Needs you, Working on, Done.
    /// The older update list, then the tickets of workspaces on the one feed (ORCH-3183; a newer feed update wins).
    var tickets: [Ticket] { cached(\.tickets) { ticketsMemo.value(TicketInputs(updates: updates, v2: v2.tickets, questions: questions, answers: answers, asking: askingTickets)) } }
    /// What the tickets are built from. Kept across changes (ORCH-3460): a read mark or a new message no longer rebuilds
    /// every ticket (~110 ms with 30 workspaces x 200 chats); unchanged lists compare by storage.
    private struct TicketInputs: Equatable {
        var updates: [TicketUpdate]; var v2: [String: TicketUpdate]; var questions: [Question]; var answers: [String: String]
        var asking: Set<String>
    }
    private var askingTickets: Set<String> {
        TicketBuilder.asking(requests: Array(v2.requests.values), commands: Array(v2.commands.values), answered: Set(v2Accepted.keys), known: Set(workspaces.map(\.id)))
    }
    @ObservationIgnored private var ticketsMemo = InputMemo<TicketInputs, [Ticket]> {
        TicketBuilder.build(updates: $0.updates + V2Fold.sortedTicketUpdates($0.v2), questions: $0.questions, answers: $0.answers, asking: $0.asking)
    }
    /// The v2 card lists as arrays, the same array while their dictionary is unchanged (the list key compares by storage).
    @ObservationIgnored private var v2Commands = InputMemo<[String: CommandCard], [CommandCard]> { Array($0.values) }
    @ObservationIgnored private var v2Requests = InputMemo<[String: RequestCard], [RequestCard]> { Array($0.values) }

    /// The time the prepared data is built for (tests set it).
    @ObservationIgnored var clock: () -> Date = { Date() }
    /// Cached derived data: valid while `contentRevision` and the outbox items are unchanged (the two parts that move with the clock: also the minute).
    private struct DerivedCache {
        var content = -1
        var outbox: [OutboxItem] = []
        /// The read marks `rooms`, `summaries` and `archivedCount` were built with.
        var read: ReadState?
        var minute = 0
        var rebuilds = 0
        var tickets: [Ticket]?
        var chatData: ChatData?
        var inputs: ConversationInputs?
        var prepared: ConversationBuilder.Prepared?
        var ticketsByKey: [String: Ticket]?
        var summaries: [WorkspaceSummary]?
        var rooms: [RoomRow]?
        var allRooms: [RoomRow]?
        var archivedCount: Int?
        var items: [ConversationID: [ConvItem]] = [:]
        var resolved: [ConversationID: ConversationID] = [:]
    }
    /// Returns the cached value, or builds and stores it. The cache is dropped first if an input changed. Reading
    /// `contentRevision` and `outbox.items` (with `marks`, the read marks too) registers the observation, so a view that
    /// reads a derived value redraws when it can have changed.
    private func cached<T>(_ key: WritableKeyPath<DerivedCache, T?>, marks: Bool = false, _ make: () -> T) -> T {
        validateCache()
        if marks { validateMarks() }
        if let v = derivedCache[keyPath: key] { return v }
        PerfCount.add(.derivedBuild)
        let v = PerfSignpost.measure("AppModel.derivedBuild", make)
        derivedCache[keyPath: key] = v
        return v
    }
    /// Same, for a value per conversation (items, resolved id).
    private func cached<K: Hashable, T>(_ key: WritableKeyPath<DerivedCache, [K: T]>, _ k: K, _ make: () -> T) -> T {
        validateCache()
        if let v = derivedCache[keyPath: key][k] { return v }
        PerfCount.add(.derivedBuild)
        let v = PerfSignpost.measure("AppModel.derivedBuild", make)
        derivedCache[keyPath: key][k] = v
        return v
    }
    private func validateCache() {
        let rev = contentRevision, items = outbox.items, minute = Int(clock().timeIntervalSince1970 / 60)
        if derivedCache.content != rev || derivedCache.outbox != items {
            PerfCount.add(.cacheDrop)
            derivedCache = DerivedCache(content: rev, outbox: items, minute: minute, rebuilds: derivedCache.rebuilds)
        } else if derivedCache.minute != minute {
            // ORCH-4238: only these two move with the clock (who is online, what archives itself); the rest stays
            derivedCache.minute = minute; derivedCache.summaries = nil; derivedCache.archivedCount = nil
        }
    }
    /// Only what counts unread messages goes when a read mark changes.
    private func validateMarks() {
        let read = reads.state
        guard derivedCache.read != read else { return }
        derivedCache.read = read
        derivedCache.rooms = nil; derivedCache.allRooms = nil; derivedCache.summaries = nil; derivedCache.archivedCount = nil
    }

    /// Everything the chat views draw from.
    var chatData: ChatData { cached(\.chatData) { buildChatData() } }
    private func buildChatData() -> ChatData {
        ChatData(workspaces: workspaces, messages: texts, tickets: tickets.filter { !isSpaceChat($0.workspace, $0.ticket) },
                 questions: questionLog.values.sorted { $0.message.createdAt < $1.message.createdAt }.map { $0 }, answers: answers,
                 outbox: outbox.items.filter { $0.kind == .send && $0.text != nil }.map { QueuedText(id: $0.clientId, workspace: $0.workspace, ticket: $0.ticket, text: $0.text ?? "", at: $0.createdAt, phone: $0.phone) },
                 erased: archive.erased, old: (v2.old ?? [:]).filter { !spaceChats.contains($0.key) })
    }
    var chatRooms: [RoomRow] {
        cached(\.rooms, marks: true) {
            var d = chatData
            d.workspaces = shownWorkspaces   // hidden on this phone: not in Tickets, the search or the count
            return ChatBuilder.rooms(d, read: readState)
        }
    }
    /// With the ones hidden on this phone: only the search of the Tickets page looks there (ORCH-6353).
    var allChatRooms: [RoomRow] {
        hiddenHere.hidden.isEmpty ? chatRooms : cached(\.allRooms, marks: true) { ChatBuilder.rooms(chatData, read: readState) }
    }
    var totalUnread: Int { chatRooms.reduce(0) { $0 + $1.unread } }
    func workspace(_ id: String) -> Workspace? { workspaces.first { $0.id == id } }
    /// "<workspace>|<ticket>" -> the first ticket with that key: one lookup instead of a scan per row (ORCH-3276).
    func ticket(_ ws: String, _ t: String) -> Ticket? {
        cached(\.ticketsByKey) {
            var byKey: [String: Ticket] = [:]
            for x in tickets { if let id = x.ticket, byKey[x.workspace + "|" + id] == nil { byKey[x.workspace + "|" + id] = x } }
            return byKey
        }[ws + "|" + t] ?? v2.old?[ws + "|" + t]?.ticket(id: ws + "|" + t)
    }

    func markRead(_ chat: String, items: [ChatItem], atBottom: Bool = true, lastVisibleId: String? = nil) {
        guard let last = ReadRules.readUpTo(items.map { ($0.id, $0.at, $0.incoming) }, atBottom: atBottom, lastVisibleId: lastVisibleId) else { return }
        var r = readState; r.markRead(chat, upTo: last)
        setReadState(r)
    }

    // MARK: Answer with undo

    /// Tap = the card shows Answered at once (owner pick A, 8 Dec) and the undo window starts; the answer is sent when it
    /// ends, or at once when the app leaves the screen (`sendChosenAnswersNow`). A refused one reopens the card: choosing
    /// again drops the refused copy first.
    func chooseAnswer(_ q: Question, _ option: String, discard: Bool = false) {
        guard answers[q.id] == nil, pendingAnswers[q.id] == nil, !sendingAnswers.contains(q.id) else { return }
        dropRefusedAnswer(to: q.id)
        if let refused = outbox.items.first(where: { $0.kind == .answer && $0.questionMessageId == q.id && $0.failure != nil }) {
            outbox.discard(refused.clientId)
        }
        guard queuedAnswers[q.id] == nil else { return }   // still on its way: one answer per question
        pendingAnswers[q.id] = option; pendingAnswerAt[q.id] = Date(); chosenAnswers[q.id] = (q, discard); haptic(.light)
        undoTimers[q.id] = Task { [weak self, undoDelay] in
            try? await Task.sleep(for: undoDelay)
            guard !Task.isCancelled else { return }
            await self?.sendChosenAnswer(q.id)
        }
    }
    func undoAnswer(_ q: Question) {
        guard !sendingAnswers.contains(q.id), pendingAnswers[q.id] != nil else { return }
        undoTimers[q.id]?.cancel(); undoTimers[q.id] = nil; pendingAnswers[q.id] = nil; pendingAnswerAt[q.id] = nil
        chosenAnswers[q.id] = nil; takeBackAccept(q.id)
        haptic(.light)
    }
    /// An Accept on Needs you shows as the chosen answer while it can be undone (HeldAccept.swift sends it); nil ends that.
    func holdPending(_ qid: String, _ option: String?, at: Date = Date()) {
        pendingAnswers[qid] = option; pendingAnswerAt[qid] = option == nil ? nil : at
    }
    @ObservationIgnored var acceptTimers: [String: Task<Void, Never>] = [:]
    /// The Undo of an Accept on Needs you (ORCH-6361): longer than on a card, a whole result is accepted.
    @ObservationIgnored var acceptHold: Double = 5
    /// The chat this phone just answered in: it offers the next one that needs the person (WalkRules).
    var walkFrom: WalkRules.Answered?
    /// The question and Discard flag of each answer in its undo window.
    @ObservationIgnored private var chosenAnswers: [String: (question: Question, discard: Bool)] = [:]
    /// Ends the undo window of one answer and sends it (a second call for the same answer does nothing).
    func sendChosenAnswer(_ qid: String) async {
        guard let chosen = chosenAnswers.removeValue(forKey: qid), let option = pendingAnswers[qid] else { return }
        sendingAnswers.insert(qid)
        await answer(chosen.question, with: option, discard: chosen.discard)
        sendingAnswers.remove(qid); pendingAnswers[qid] = nil; pendingAnswerAt[qid] = nil; undoTimers[qid] = nil
    }
    /// The app leaves the screen: answers in their undo window go now (owner pick A: "leaving the app sends at once"),
    /// inside a background task so iOS lets the request finish. A permission (Allow) goes the same way: the phone asks
    /// no Face ID for any answer (owner pick ORCH-3696: one rule for every approve action).
    func sendChosenAnswersNow() {
        sendChosenInboxNow()
        sendReadAllNow()
        sendChosenRequestsNow()
        let moving = moves.filter { $0.value.phase == .chosen }.map(\.key)
        for id in moving { moveTimers[id]?.cancel(); moveTimers[id] = nil }
        if !moving.isEmpty {
            #if canImport(UIKit)
            let holder = BackgroundTaskHolder()
            holder.id = UIApplication.shared.beginBackgroundTask(withName: "orch-move") { MainActor.assumeIsolated { holder.end() } }
            #endif
            Task { [weak self] in
                for id in moving { await self?.sendChosenMove(id) }
                #if canImport(UIKit)
                holder.end()
                #endif
            }
        }
        let due = Array(chosenAnswers.keys)
        guard !due.isEmpty else { return }
        #if canImport(UIKit)
        let holder = BackgroundTaskHolder()
        holder.id = UIApplication.shared.beginBackgroundTask(withName: "orch-answer") { MainActor.assumeIsolated { holder.end() } }
        #endif
        for qid in due { undoTimers[qid]?.cancel() }
        Task { [weak self] in
            for qid in due { await self?.sendChosenAnswer(qid) }
            #if canImport(UIKit)
            holder.end()
            #endif
        }
    }
    // MARK: Move with undo (ORCH-3430, "Sorted for you")

    /// A Move of one of this phone's General texts: chosen (Undo window), on its way, sent (waiting for the workspace's
    /// new line) or not sent. Keyed by the text's id.
    struct PendingMove: Equatable {
        enum Phase: Equatable { case chosen, sending, sent, failed }
        let workspace: String
        let to: String
        let label: String
        /// The line the text had when the Move was chosen: a newer one means the workspace has done it.
        let lineAt: String?
        /// One client_id per Move: a Try again after a lost reply is the same message (the relay answers duplicate).
        var clientId = UUID().uuidString.lowercased()
        var phase: Phase = .chosen
        var at = Date()
    }
    private(set) var moves: [String: PendingMove] = [:]
    @ObservationIgnored private var moveTimers: [String: Task<Void, Never>] = [:]
    /// The person's Inbox actions (ORCH-4005): shown at once with Undo, sent when the window ends (AppModel+Inbox).
    var inboxPending: [InboxPending] = []
    @ObservationIgnored var inboxTimers: [String: Task<Void, Never>] = [:]
    /// workspace -> when this phone last asked it for a fresh Inbox view (`inbox.do = load`).
    @ObservationIgnored var inboxLoadAsked: [String: Date] = [:]

    /// Tap on a place = the line says so at once and the undo window starts (the answers' Undo, ORCH-3434); the Move is
    /// sent when it ends, or at once when the app leaves the screen (`sendChosenAnswersNow`).
    func chooseMove(_ item: ConvItem, workspace: String, to: String, label: String) {
        guard SortedRules.isMoveTarget(to), moves[item.id].map({ $0.phase == .failed || $0.phase == .sent }) ?? true else { return }
        moves[item.id] = PendingMove(workspace: workspace, to: to, label: label, lineAt: item.sortedAt)
        haptic(.light)
        moveTimers[item.id] = Task { [weak self, undoDelay] in
            try? await Task.sleep(for: undoDelay)
            guard !Task.isCancelled else { return }
            await self?.sendChosenMove(item.id)
        }
    }
    func undoMove(_ itemId: String) {
        guard moves[itemId]?.phase == .chosen else { return }
        moveTimers[itemId]?.cancel(); moveTimers[itemId] = nil; moves[itemId] = nil
        haptic(.light)
    }
    /// Ends the undo window and sends the Move (`POST /v1/phone/send` with `move`, with its envelope like every send).
    func sendChosenMove(_ itemId: String) async {
        guard var m = moves[itemId], m.phase == .chosen || m.phase == .failed else { return }
        moveTimers[itemId] = nil
        m.phase = .sending; moves[itemId] = m
        var request = SendRequest(to: m.workspace, clientId: m.clientId, general: true)
        request.move = ItemMove(item: itemId, to: m.to)
        do {
            try request.validate()
            request.envelope = MessageSigner.envelope(forText: request, phoneId: credentials?.phoneId)
            _ = try await client.send(request)
            guard moves[itemId] != nil else { return }   // signed out meanwhile
            m.phase = .sent; m.at = Date(); moves[itemId] = m
            await refresh(quiet: true)
        } catch {
            guard moves[itemId] != nil else { return }
            m.phase = .failed; moves[itemId] = m
            haptic(.error)
        }
    }
    /// The Move of this text as the line shows it now; a sent one ends when the workspace's newer line arrives or
    /// after `SortedRules.moveWait` (then the line it has is the truth).
    func move(for item: ConvItem, now: Date = Date()) -> PendingMove? {
        guard let m = moves[item.id] else { return nil }
        if m.phase == .sent && (item.sortedAt != m.lineAt || now.timeIntervalSince(m.at) > SortedRules.moveWait) { return nil }
        return m
    }

    /// The "Got it" line the workspace sent for a text of this phone.
    func ack(for messageId: String) -> TicketUpdate? { updates.first { $0.replyTo == messageId && $0.kind == "ack" } }
    var openQuestionCount: Int { questions.filter { !$0.isReview && !$0.isMakeTicket && answers[$0.id] == nil }.count }

    // MARK: Onboarding

    /// An `orch://pair?…` link (opened from the admin portal, pasted or scanned).
    /// On a paired phone it only holds the link for the Add workspace confirmation: the pairing stays as it is.
    func openInvite(_ text: String) {
        if credentials != nil {
            guard let link = try? PairingLink(text) else { message = RelayError.badLink.localizedDescription; return }
            incomingInvite = link; message = nil
            return
        }
        do {
            let link = try PairingLink(text)
            invite = link; inviteState = .found(host: link.host); message = nil; inviteNeedsReplacement = false
        } catch { message = error.localizedDescription }
    }

    func openSampleInvite() { openInvite(PairingLink.sample.link) }

    /// The Add workspace sheet takes the opened invitation; closing the sheet without Add drops it unused.
    func takeIncomingInvite() -> PairingLink? { defer { incomingInvite = nil }; return incomingInvite }

    /// The invitation is for the server this phone is paired with (only then may its code be sent).
    func isForPairedServer(_ link: PairingLink) -> Bool {
        guard let relay = credentials?.relay else { return false }
        return IncomingInvite.sameOrigin(link.relay, relay)
    }

    /// Drops the current invitation and goes back to scan / paste.
    func clearInvite() { invite = nil; inviteState = .none; inviteNeedsReplacement = false; message = nil }

    /// Sign in with the relay account (ORCH-6954). `authorize` opens the relay's page and answers where it went back
    /// to (the mock answers by itself).
    func signIn(address: String, phoneName: String, authorize: ((URL) async throws -> URL)? = nil) async {
        guard let relay = RelaySignIn.address(address) else { message = AppModel.badAddressMessage; return }
        signInRelay = relay; signingIn = true; message = nil
        defer { signingIn = false; signInRelay = nil }
        do {
            let verifier = RelaySignIn.secret(), state = RelaySignIn.secret()
            let page = try await client.signInStart(challenge: RelaySignIn.challenge(verifier), state: state, name: phoneName)
            guard RelayURL.isSafe(page) else { throw RelayError.badLink }
            let back: URL
            if let authorize { back = try await authorize(page) }
            else if let mock { back = await mock.signInBack() }
            else { back = try await RelaySignInWindow().open(page) }
            guard let code = RelaySignIn.code(from: back, state: state) else { throw RelayError.badLink }
            // this install's key stays across sign-ins: the relay then keeps one record of this phone
            let key = try PhoneKey.current() ?? PhoneKey.makeNew()
            let r = try await client.signInToken(code: code, verifier: verifier, publicKey: PhoneKey.publicKeyText(key))
            if !adopt(r, relay: relay, phoneName: phoneName) {
                message = AppModel.credentialsNotSavedMessage; errorTick += 1; announcement = message
            }
        } catch is CancellationError {
        } catch let e as ASWebAuthenticationSessionError where e.code == .canceledLogin {
        } catch {
            message = Self.isNoConnection(error) ? "Can't reach the server. Check the address and your connection." : error.localizedDescription
        }
    }
    nonisolated static let badAddressMessage = "That address does not look right. It looks like relay.example.com."

    /// Keeps the token of a new pairing or sign-in and moves to the next step. False: it could not be saved.
    private func adopt(_ r: PairResponse, relay: URL, phoneName: String) -> Bool {
        let c = Credentials(relay: relay, phoneId: r.phoneId, token: r.token, phoneName: phoneName)
        guard credentialStore.save(c) else { return false }
        credentials = c; credentialsUnavailable = false
        if !useMock { TrustStore.savePhoneId(c.phoneId) }   // the notification extension checks "for this phone"
        defaults.set(c.phoneId, forKey: "pairedPhoneId")
        if outbox.phone != c.phoneId { LocalSnapshotStore.delete(at: snapshotURL); outbox.wipe(); drafts.wipe(); keptCommands = []; KeptCommands.wipe(besideOutbox: outboxDirectory); SharedDropStore.shared()?.removeAll(); ShareUploadPass.save(nil); outbox = Outbox(directory: outboxDirectory, phone: c.phoneId) }
        pairedWorkspaces = r.workspaces
        inviteState = .none
        phase = .notifyStep
        return true
    }

    func connect(phoneName: String) async {
        guard let invite else { return }
        inviteState = .connecting; message = nil
        do {
            // A new pairing makes a new key in this phone's keychain; only its public half goes to the relay.
            let key = try PhoneKey.makeNew()
            let r = try await client.pair(code: invite.code, name: phoneName, publicKey: PhoneKey.publicKeyText(key))
            guard adopt(r, relay: invite.relay, phoneName: phoneName) else {
                // The relay has used the code; without a stored token this phone can't sign in, so setup stops here.
                PhoneKey.delete()
                inviteState = .found(host: invite.host); inviteNeedsReplacement = true
                message = AppModel.credentialsNotSavedMessage; errorTick += 1; announcement = message
                return
            }
        } catch {
            inviteState = .found(host: invite.host)
            if case RelayError.api(let status, _, _) = error, status == 401 || status == 404 || status == 410 {
                inviteNeedsReplacement = true
                message = InviteWording.expired
            } else if Self.isNoConnection(error) {
                message = "Can't reach the server. Check your connection, then tap Connect this phone again."
            } else { message = error.localizedDescription }
        }
    }

    func finishSetup(allowNotifications: Bool) async {
        notificationsEnabled = allowNotifications
        if allowNotifications { notificationsEnabled = await PushPermission.request() }
        phase = .ready; tab = .chats
        await refresh()
    }

    // MARK: Data

    /// Wait before the one automatic retry of a first load that found the network not ready yet (tests shorten it).
    var retryDelay: Duration = .seconds(1)
    /// Unit tests of the loop against the mock set this instead of the launch argument.
    var watchInMock = false
    /// While the live stream is up the list poll waits this many ticks (ORCH-4235): only the lists the feed does not
    /// carry (workspaces online, settings, the older routes) are read, once a minute instead of every 10 s.
    nonisolated static let ticksPerPollWhileLive = 6

    /// Whether this tick of the watch loop reads the lists (`quietTicks`: ticks since the last read).
    nonisolated static func pollsOnTick(liveUp: Bool, quietTicks: Int) -> Bool {
        !liveUp || quietTicks >= ticksPerPollWhileLive
    }

    /// Keeps lists and chats current: the app shell runs one loop while paired and active, cancelling it in the background.
    /// 10 s; nothing runs against the in-process mock unless `-watchLoop YES` (UI tests must see an idle app).
    /// The first refresh runs at once (ORCH-4237: coming back to the app waited up to 10 s for fresh data).
    func watchWhileOpen(every interval: Duration = .seconds(10)) async {
        if useMock && !UserDefaults.standard.bool(forKey: "watchLoop") && !watchInMock { return }
        let pollInterval: Duration = useMock && UserDefaults.standard.bool(forKey: "mockMakeTicket") ? .seconds(2) : interval
        var first = true, quietTicks = 0
        while !Task.isCancelled {
            // ORCH-4235: no list poll while the live stream is up (a quiet minute does no work); it runs when the stream is down
            if first || Self.pollsOnTick(liveUp: liveUp, quietTicks: quietTicks) {
                await refresh(retry: first, quiet: true)   // the first one may meet a network that is not ready yet
                quietTicks = 0
            }
            first = false
            try? await Task.sleep(for: pollInterval)
            quietTicks += 1
        }
        persistSnapshotNow()   // the app went to the background: keep what the debounce has not written yet
    }

    /// `quiet`: the periodic refresh must not flip `isLoading`.
    /// One refresh at a time (ORCH-4237): the poll, a push, pull to refresh and an answer all came here at once, and a
    /// slower, older answer was shown after a newer one. A call while one runs waits for one more pass after it.
    func refresh(retry: Bool = true, quiet: Bool = false) async {
        reloadCredentialsIfNeeded()
        guard phase == .ready || phase == .notifyStep, credentials != nil else { return }
        if !quiet { isLoading = true }
        defer { if !quiet { isLoading = false } }
        await restored()
        if retry { refreshRetry = true }   // a call that joins a run keeps its cold-start retry for the next pass
        await refreshFlight.run { [weak self] in await self?.refreshPass() }
    }
    /// Some caller of the pass to come asked for the one quiet retry of a network that is not ready yet.
    @ObservationIgnored private var refreshRetry = false

    /// Back in the app (ORCH-4237): fresh at once unless a refresh just ended (the watch loop's first pass, a push).
    func refreshIfStale(olderThan seconds: TimeInterval = 2) async {
        if refreshFlight.isRunning { return }   // one just started (the watch loop's first pass on the way back)
        if let at = lastRefreshAt, Date().timeIntervalSince(at) < seconds { return }
        await refresh(quiet: true)
    }

    private func refreshPass() async {
        let retry = refreshRetry
        refreshRetry = false
        guard phase == .ready || phase == .notifyStep, credentials != nil else { return }
        let generation = dataGeneration
        defer { if generation == dataGeneration { lastRefreshAt = Date() } }
        do {
            do { try await load(generation) }
            catch where retry && !useMock && Self.isOffline(error) {
                // Cold start: the first request can run before the network is ready. Once more before the banner.
                try await Task.sleep(for: retryDelay)
                try await load(generation)
            }
        } catch { if generation == dataGeneration { handle(error) } }
    }

    /// The phone did not reach the relay at all (ORCH-3698: the client turns a URLError into `RelayError.network`).
    static func isNoConnection(_ error: Error) -> Bool {
        if error is URLError { return true }
        if case RelayError.network = error { return true }
        return false
    }
    /// No network yet (cold start) or the relay is unreachable: worth one quiet retry before the offline banner.
    private static func isOffline(_ error: Error) -> Bool {
        if error is URLError { return true }
        if case RelayError.network = error { return true }
        if case RelayError.api(let status, _, _) = error, [502, 503, 504].contains(status) { return true }  // relay or gateway down
        return false
    }

    /// `generation`: a sign-out or new pairing while the requests ran drops their answers.
    private func load(_ generation: Int) async throws {
        do {
            let hidesBefore = hideTaps
            async let w = client.workspaces()
            async let q = client.questions()
            let beforeUpdates = updates
            async let u = (try? await client.updates()) ?? beforeUpdates  // an older relay without /updates must not break the rest
            let settingsBefore = settingsLine.version
            async let st = try? await client.settings()
            // Assign only what changed: an unchanged poll must not redraw (XCUITest idle, battery).
            var newWorkspaces = try await w
            let newQuestions0 = try await q.deduplicated(), newUpdates = await u
            let newSettings = await st
            guard generation == dataGeneration else { return }
            if hidesBefore != hideTaps {   // a Hide or Show was tapped meanwhile: this list may be from before it
                for i in newWorkspaces.indices {
                    if let now = workspace(newWorkspaces[i].id) { newWorkspaces[i].hidden = now.hidden }
                }
            }
            let oldHints = keyHints
            setWorkspaces(newWorkspaces)
            // another listed key decides again what waits or was refused in the feed (ORCH-5779)
            let hints = keyHints
            for ws in Set((v2.waiting ?? [:]).keys).union((v2.refused ?? [:]).keys) where oldHints[ws] != hints[ws] { feedReread = true }
            await warmVerdicts(questions: newQuestions0)   // new ones are checked off the main thread
            let newQuestions = checkedQuestions(newQuestions0)   // after the workspaces: their listed keys are the hints
            if questions != newQuestions { questions = newQuestions }
            if updates != newUpdates { updates = newUpdates }
            if let st = newSettings, settingsBefore == settingsLine.version { settingsLine.read(st) }   // else it may be from before a tap
            await syncV2()
            for qid in QuestionClosing.closedByTicket(questions: questions, updates: updates, answers: answers, pending: Set(pendingAnswers.keys)) {
                answers[qid] = ""; markAnsweredElsewhere(qid)
            }
            await reloadMessages()
            guard credentials != nil, generation == dataGeneration else { return }   // a 401 on /messages logged the phone out: keep that message, load nothing more
            applyTakenBack()
            for item in questions where questionLog[item.id] != item { questionLog[item.id] = item }
            if message != nil { message = nil }
            if transportDown { transportDown = false }
            if !hasLoaded { hasLoaded = true }
            if lastUpdated == nil || Date().timeIntervalSince(lastUpdated ?? .distantPast) > 30 { lastUpdated = Date() }
            resolveJoinedTakes()
            await flushOutbox()
            await settleHidden()
            await sendReadAll()
            await sendSharedDrops()
            scheduleSnapshot()
        }
    }

    /// The newest page of `/v1/phone/messages`, merged into what is loaded (older pages stay). An older relay without it keeps the list.
    func reloadMessages() async {
        let page: ListResponse<PhoneMessage>
        do { page = try await client.messages(after: nil, limit: pageSize) }
        catch RelayError.unauthorized { handle(RelayError.unauthorized); return }
        catch { return }
        await warmVerdicts(messages: page.items)
        let known = Set(messages.map(\.id)).subtracting(ticketOnly)
        merge(page.items)
        let hadHole = await closeGap(after: page, known: known)
        // the relay answers again: the earlier-messages row may try again, at most once a minute
        if olderFailed, Date().timeIntervalSince(olderFailedAt ?? .distantPast) >= olderRetryAfter { olderFailed = false }
        if ticketPages.values.contains(where: { $0.mayRetry(after: olderRetryAfter) }) {
            ticketPages = ticketPages.mapValues { var p = $0; if p.mayRetry(after: olderRetryAfter) { p.failedAt = nil }; return p }
        }
        // (a list read to its beginning stays read: the first page's cursor would walk it all again)
        if !hadHole, (messagesNext == nil && !readToTheStart) || page.next == nil || messages.count - ticketOnly.count <= page.items.count { messagesNext = page.next }
        // A message we sent can be beyond the first page (lots of other traffic): page on until it is listed, at most 5 more pages.
        var cursor = page.next, extra = 0
        while extra < 5, let c = cursor, !unlistedSentClientIds().isEmpty {
            do {
                let p = try await client.messages(after: c, limit: pageSize)
                await warmVerdicts(messages: p.items)
                merge(p.items); cursor = p.next; messagesNext = p.next; extra += 1
            } catch RelayError.unauthorized { handle(RelayError.unauthorized); return } catch { break }
        }
        outbox.reconcile(with: messages)
    }
    /// Messages are missing between the newest ones and those kept from before (away for long, ORCH-6216): the list is
    /// whole only down to this time. nil = no hole.
    private(set) var messagesWholeTo: String?
    /// How many more pages one refresh reads to meet what the phone kept; the rest comes when the person scrolls up.
    static let gapPages = 5
    /// The older pages were read until there was none left.
    private var readToTheStart = false
    /// General draws one running chat from the kept messages, so a hole in it would not be seen: read on until a message
    /// the phone already had.
    /// False: there was none.
    private func closeGap(after page: ListResponse<PhoneMessage>, known: Set<String>) async -> Bool {
        guard !known.isEmpty, page.next != nil, let end = page.items.last, !page.items.contains(where: { known.contains($0.id) }) else { return false }
        messagesWholeTo = end.message.createdAt; messagesNext = page.next; readToTheStart = false
        ticketPages = [:]   // a ticket read to its beginning may have new texts in the hole
        for _ in 0..<Self.gapPages where messagesWholeTo != nil {
            guard messagesNext != nil, !loadingOlder else { return true }
            await loadOlderMessages()
            if olderFailed { return true }
        }
        return true
    }
    private var firstSeen: [String: Date] = [:]
    private var arrival: [String: Int] = [:]
    private var arrivalCounter = 0
    /// A text's place among those of the same second, oldest first, as the relay lists them (ORCH-5844): its times have
    /// whole seconds, so texts that went out together had only their random ids to go by.
    private var placeInSecond: [String: Int] = [:]

    private func rebuildGroups() {
        let sp = PerfSignpost.begin("AppModel.rebuildGroups"); defer { PerfSignpost.end(sp) }
        let names = Dictionary(workspaces.map { ($0.id, $0.displayName) }, uniquingKeysWith: { first, _ in first })
        let now = Date()
        for m in groupLines.lines where firstSeen[m.id] == nil { firstSeen[m.id] = now }
        var seen = firstSeen, order = arrival
        GroupLines.place(groupLines.lines, after: arrivalCounter, seen: &seen, arrival: &order)
        let snapshot = GroupStore.build(messages: texts, workspaces: names, ownPhoneId: credentials?.phoneId ?? "",
                                        ownMessageIds: Set(messages.filter(\.fromPhone).map(\.id)), receivedAt: seen, arrival: order)
        #if DEBUG
        for drop in snapshot.dropped where !groups.dropped.contains(drop) {
            print("group drop \(drop.rule) \(drop.messageId)")
        }
        #endif
        if groups != snapshot { groups = snapshot }
        // A group that closed while an answer waited out its undo window: that answer is not sent any more.
        for id in GroupRoomRules.answersToCancel(snapshot.groups, pending: Set(pendingAnswers.keys), sending: sendingAnswers) {
            undoTimers[id]?.cancel(); undoTimers[id] = nil; pendingAnswers[id] = nil
        }
        for id in GroupRoomRules.answersToCancel(snapshot.groups, pending: Set(v2Chosen.keys), sending: []) { undoRequest(id) }
    }

    /// Each workspace's listed key (a hint for Accept and for holding), raw bytes.
    private var keyHints: [String: [UInt8]] {
        Dictionary(workspaces.compactMap { w in w.signingKey.flatMap { MessageSignature.b64urlDecodeStrict($0.publicKey) }.map { (w.id, $0) } },
                   uniquingKeysWith: { a, _ in a })
    }

    /// What the feed's items are checked against now (FeedCheck, ORCH-5779).
    var feedKeys: FeedCheck.Keys { FeedCheck.Keys(accepted: trust.accepted(), hints: keyHints, signedOnly: signedOnly) }
    /// The Accept card's counts: the older list and the feed together, a message on both once.
    func waitingCount(_ workspaceId: String) -> Int {
        Set((held[workspaceId] ?? []).map(\.id)).union(v2.waiting?[workspaceId] ?? []).count
    }
    func refusedCount(_ workspaceId: String) -> Int { (notValid[workspaceId] ?? []).union(v2.refused?[workspaceId] ?? []).count }

    /// Runs the envelope checks of rows not seen yet off the main thread (ORCH-4235); `checked` then only looks them up.
    private func warmVerdicts(messages: [PhoneMessage] = [], questions: [Question] = []) async {
        guard let me = credentials?.phoneId ?? (useMock ? "ph_mock000000" : nil) else { return }
        let accepted = trust.accepted(), hints = keyHints, signedOnly = signedOnly, store = verdicts
        await Task.detached(priority: .userInitiated) {
            store.warm(messages: messages, questions: questions, me: me, accepted: accepted, hints: hints, signedOnly: signedOnly)
        }.value
    }

    /// The phone's own check of what workspaces send (contracts/msgsig.md): only accepted, unchanged (or, until the
    /// hard cut, unsigned) messages are shown; validly signed ones from a workspace not accepted yet wait in `held`.
    private func checked(_ items: [PhoneMessage]) -> [PhoneMessage] {
        let sp = PerfSignpost.begin("AppModel.checked"); defer { PerfSignpost.end(sp) }
        guard let me = credentials?.phoneId ?? (useMock ? "ph_mock000000" : nil) else { return items.filter(\.fromPhone) }
        let accepted = trust.accepted(), hints = keyHints
        return items.compactMap { m in
            // Only this phone's own messages skip the check; one that claims another phone is never shown.
            if m.fromPhone { return m.message.from == me ? m : nil }
            // What is shown is rebuilt from the signed bytes, never the relay's JSON fields (ORCH-1296).
            let (verdict, copy) = verdicts.shown(m.message, me: me, accepted: accepted, hints: hints, signedOnly: signedOnly)
            let shown = copy.map { PhoneMessage(message: $0, workspaceName: m.workspaceName, deliveredAt: m.deliveredAt, clientId: m.clientId) }
            switch (verdict, shown) {
            case (.ok, let s?), (.unsigned, let s?): return s
            case (.held, let s?):
                if !(held[m.workspaceId]?.contains { $0.id == m.id } ?? false) { held[m.workspaceId, default: []].append(s) }
                return nil
            default:
                countNotShown(m.id, in: m.workspaceId, heldBackOnly: m.message.envelope == nil && accepted[m.message.from] == nil)
                return nil
            }
        }
    }

    /// Questions get the same check (ORCH-1296): the card shows the question as the workspace signed it. A question
    /// from a workspace not accepted yet stays off the list until Accept; the next refresh brings it back.
    private func checkedQuestions(_ items: [Question]) -> [Question] {
        let sp = PerfSignpost.begin("AppModel.checkedQuestions"); defer { PerfSignpost.end(sp) }
        guard let me = credentials?.phoneId ?? (useMock ? "ph_mock000000" : nil) else { return [] }
        let accepted = trust.accepted(), hints = keyHints
        return items.compactMap { q in
            let (verdict, copy) = verdicts.shown(q.message, me: me, accepted: accepted, hints: hints, signedOnly: signedOnly)
            switch (verdict, copy) {
            case (.ok, let s?), (.unsigned, let s?): return Question(message: s, workspaceName: q.workspaceName)
            case (.held, _): return nil
            default:
                countNotShown(q.id, in: q.message.from, heldBackOnly: q.message.envelope == nil && accepted[q.message.from] == nil)
                return nil
            }
        }
    }

    /// Counts a message that is not shown (ORCH-5621). `heldBackOnly`: it has no envelope and its workspace is not
    /// accepted, so only the switch holds it back (without the switch it would show) and it is not "changed".
    /// Everything else (a wrong or changed envelope, or none from an accepted workspace) is not valid.
    private func countNotShown(_ id: String, in workspaceId: String, heldBackOnly: Bool) {
        if heldBackOnly {
            needsUpdate[workspaceId, default: []].insert(id)
        } else {
            notValid[workspaceId, default: []].insert(id)
            if needsUpdate[workspaceId]?.remove(id) != nil, needsUpdate[workspaceId]?.isEmpty == true { needsUpdate[workspaceId] = nil }
        }
    }

    /// "Accepted workspaces only" is on by default (ORCH-2764, not an option): a workspace's unsigned message
    /// is not shown, unless the person turned the switch off in Settings (that choice is kept). The demo (mock relay)
    /// keeps it off: its sample messages carry no envelope.
    static func signedOnlyAtStart(_ defaults: UserDefaults, useMock: Bool) -> Bool {
        if let chosen = defaults.object(forKey: signedOnlyKey) as? Bool { return chosen }
        return !useMock
    }

    /// Turn "Accepted workspaces only" on or off (a person's tap in Settings). On: what is on screen without an
    /// envelope goes away at once, and the next refresh counts it as not shown.
    func setSignedOnly(_ on: Bool) {
        guard on != signedOnly else { return }
        haptic(.tick)
        signedOnly = on
        defaults.set(on, forKey: AppModel.signedOnlyKey)
        if on {
            messages = messages.filter { $0.fromPhone || $0.message.envelope != nil }
            questions = questions.filter { $0.message.envelope != nil }
            questionLog = questionLog.filter { $0.value.message.envelope != nil }
            var fold = v2; fold.dropUnsigned(feedKeys); setV2(fold)
        } else {
            needsUpdate = [:]   // the switch alone held these back: they show with the refresh below
        }
        feedReread = true   // on: checked ticket pages only; off: unchecked items of workspaces not accepted yet come back
        contentRevision &+= 1
        Task { await refresh() }
    }

    /// The workspace's state for the Accept card in its chat.
    func senderState(_ workspaceId: String) -> IncomingCheck.SenderState {
        guard let w = workspaces.first(where: { $0.id == workspaceId }) else { return .noKey }
        return IncomingCheck.senderState(w, accepted: trust.accepted())
    }

    /// The fingerprint the Accept card shows: from the key the relay lists, computed here.
    func fingerprint(of workspaceId: String) -> String? {
        keyHints[workspaceId].map(MessageSignature.fingerprint)
    }

    /// The person accepts the key whose fingerprint the card showed (a tap in its chat). If the listed key changed
    /// meanwhile nothing is accepted and the card shows the new fingerprint. Held messages are checked again.
    @discardableResult
    func acceptWorkspace(_ workspaceId: String, shownFingerprint: String) -> Bool {
        guard let w = workspaces.first(where: { $0.id == workspaceId }), let k = w.signingKey,
              let raw = MessageSignature.b64urlDecodeStrict(k.publicKey),
              MessageSignature.fingerprint(raw) == shownFingerprint,
              trust.accept(workspaceId, key: k.publicKey, name: w.displayName) else { return false }
        let waiting = held.removeValue(forKey: workspaceId) ?? []
        var fold = v2; fold.dropUnsigned(of: workspaceId); setV2(fold)
        feedReread = true   // what waited in the feed is read again and shown (ORCH-5779)
        contentRevision &+= 1
        merge(waiting)
        Task { await refresh() }   // its held questions come back with the next list
        return true
    }

    #if DEBUG
    func testSetWorkspaces(_ w: [Workspace]) { contacts = [:]; workspaces = w }
    func testMerge(_ items: [PhoneMessage]) { merge(items) }
    func testCheckQuestions(_ items: [Question]) -> [Question] { checkedQuestions(items) }
    #endif

    private func merge(_ items: [PhoneMessage], ofTicket: Bool = false) {
        let sp = PerfSignpost.begin("AppModel.merge"); defer { PerfSignpost.end(sp) }
        // The page's last second may go on in the next page: there a place already known stays.
        var places: [String: Int] = [:], moved = false
        for m in items.reversed() {
            let at = m.message.createdAt, n = places[at, default: 0]
            places[at] = n + 1
            // one ticket's page holds only some of a second's texts: a place already known stays
            if let old = placeInSecond[m.id], ofTicket || old == n || at == items.last?.message.createdAt { continue }
            if placeInSecond.updateValue(n, forKey: m.id) != nil { moved = true }
        }
        let items = checked(items)
        for m in items { if !ofTicket { ticketOnly.remove(m.id) } else if arrival[m.id] == nil { ticketOnly.insert(m.id) } }
        for m in items.reversed() where arrival[m.id] == nil {
            arrival[m.id] = arrivalCounter
            arrivalCounter += 1
            firstSeen[m.id] = Date()
        }
        // Incremental: only new or changed ids touch the list (newer data, e.g. delivered_at, replaces the old copy).
        // `messages` is sorted newest first; a poll that brings nothing new costs one dictionary lookup per item.
        var index = [String: Int](minimumCapacity: messages.count)
        for (i, m) in messages.enumerated() { index[m.id] = i }
        var next = messages, touched: [PhoneMessage] = [], needsFullSort = moved
        var pendingInserts: [String: PhoneMessage] = [:]
        for m in items {
            if let i = index[m.id] {
                guard next[i] != m else { continue }
                if next[i].message.createdAt != m.message.createdAt { needsFullSort = true }
                next[i] = m; touched.append(m)
            } else { pendingInserts[m.id] = m }          // the last copy of an id in `items` wins
        }
        if touched.isEmpty && pendingInserts.isEmpty && !moved { return }
        func before(_ a: PhoneMessage, _ b: PhoneMessage) -> Bool {
            (a.message.createdAt, placeInSecond[a.id] ?? 0, a.id) > (b.message.createdAt, placeInSecond[b.id] ?? 0, b.id)
        }
        for m in pendingInserts.values {
            var lo = 0, hi = next.count
            while lo < hi { let mid = (lo + hi) / 2; if before(next[mid], m) { lo = mid + 1 } else { hi = mid } }
            next.insert(m, at: lo); touched.append(m)
        }
        if needsFullSort { next.sort(by: before) }
        skipGroupRebuild = !touched.contains { $0.message.body.group != nil || $0.fromPhone }
        messages = next
        skipGroupRebuild = false
        applyTakenBack()
    }
    /// A question the workspace took back leaves Needs, the Review stack and "Needs your OK" at once (TakenBackRules).
    private func applyTakenBack() {
        let all = questions + Array(questionLog.values)
        let closed = TakenBackRules.closedIds(questions: all, messages: messages, refused: takenBackRefused)
        guard !closed.isEmpty else { return }
        if questions.contains(where: { closed.contains($0.id) }) { questions.removeAll { closed.contains($0.id) } }
        for id in closed where questionLog[id] != nil { questionLog[id] = nil }
    }
    /// client_ids of messages the relay stored (first tick) that `/messages` has not listed yet.
    private func unlistedSentClientIds() -> Set<String> {
        let listed = Set(messages.compactMap { $0.clientId ?? $0.message.body.clientId })
        return Set(outbox.items.filter { $0.kind == .send && $0.sentMessageId != nil && !listed.contains($0.clientId) }.map(\.clientId))
    }
    /// Messages per page (tests make it small).
    var pageSize = 100

    /// An older page is being fetched / the last try failed. A failed try hides the row at the top of the chat (no
    /// error line, ORCH-4335: it showed in almost every chat); the next good refresh of the newest page lets it try again.
    private(set) var loadingOlder = false
    private(set) var olderFailed = false
    private var olderFailedAt: Date?
    /// After a failed older page the row stays hidden this long (a refresh every few seconds must not make it blink).
    var olderRetryAfter: TimeInterval = 60
    /// Scrolling up: the next older page. No-op when everything is loaded or a page is already on its way.
    /// A cancelled try (the row scrolled away, the chat closed) is no failure: the row tries again when it shows.
    func loadOlderMessages() async {
        guard let cursor = messagesNext, !loadingOlder else { return }
        loadingOlder = true; olderFailed = false
        defer { loadingOlder = false }
        do {
            let page = try await client.messages(after: cursor, limit: pageSize)
            await warmVerdicts(messages: page.items)
            let met = messagesWholeTo != nil && (page.next == nil || page.items.contains { arrival[$0.id] != nil && !ticketOnly.contains($0.id) })
            merge(page.items); messagesNext = page.next
            readToTheStart = page.next == nil
            if met { messagesWholeTo = nil } else if messagesWholeTo != nil, let end = page.items.last { messagesWholeTo = end.message.createdAt }
            scheduleSnapshot()
        } catch RelayError.unauthorized { handle(RelayError.unauthorized) } catch {
            if !Task.isCancelled && !(error is CancellationError) { olderFailed = true; olderFailedAt = Date() }
        }
    }
    var hasOlderMessages: Bool { messagesNext != nil }

    // MARK: one ticket's own older messages (ORCH-6290)

    /// How far one ticket's chat was read by its own pages, apart from the list of all messages.
    struct TicketPage: Equatable {
        var next: String? = nil
        var end = false
        var loading = false
        var failedAt: Date? = nil
        func mayRetry(after: TimeInterval) -> Bool { failedAt.map { Date().timeIntervalSince($0) >= after } ?? false }
    }
    private(set) var ticketPages: [String: TicketPage] = [:]
    /// The relay ignored the ticket filter (an older one): ticket chats page through all messages, as before.
    private var relayLacksTicketPages = false
    /// Messages only a ticket's page brought: older than the list of all messages reaches. They say nothing about how
    /// far that list is whole, and are not kept for the next start.
    private var ticketOnly: Set<String> = []
    /// The ticket whose own pages this chat reads; nil = the chat goes by the list of all messages.
    private func pagedTicket(_ id: ConversationID) -> (key: String, workspace: String, ticket: String)? {
        guard !relayLacksTicketPages, case .topic(let w, let t) = id else { return nil }
        return ("\(w)|\(t)", w, t)
    }
    func hasOlderMessages(in id: ConversationID) -> Bool {
        guard let t = pagedTicket(id) else { return hasOlderMessages }
        // the list of all messages read to its beginning holds this ticket's too
        return hasOlderMessages && ticketPages[t.key]?.end != true
    }
    func olderFailed(in id: ConversationID) -> Bool {
        guard let t = pagedTicket(id) else { return olderFailed }
        return ticketPages[t.key]?.failedAt != nil
    }
    func loadingOlder(in id: ConversationID) -> Bool {
        guard let t = pagedTicket(id) else { return loadingOlder }
        return ticketPages[t.key]?.loading == true
    }
    /// Changes with every page read, so the row that is still on screen asks for the next one.
    func olderCursor(in id: ConversationID) -> String? {
        guard let t = pagedTicket(id) else { return messagesNext }
        return ticketPages[t.key]?.next
    }
    func loadOlderMessages(in id: ConversationID) async {
        guard let t = pagedTicket(id) else { return await loadOlderMessages() }
        guard hasOlderMessages(in: id), !loadingOlder(in: id) else { return }
        var state = ticketPages[t.key] ?? TicketPage()
        state.loading = true; state.failedAt = nil
        ticketPages[t.key] = state
        do {
            let page = try await client.ticketMessages(workspace: t.workspace, ticket: t.ticket, after: state.next, limit: pageSize)
            await warmVerdicts(messages: page.items)
            // signed out or a hole found meanwhile: this page belongs to nothing any more
            guard ticketPages[t.key]?.loading == true else { return }
            if page.ticket == nil {
                relayLacksTicketPages = true; ticketPages = [:]
                return await loadOlderMessages()
            }
            merge(page.items, ofTicket: true)
            ticketPages[t.key] = TicketPage(next: page.next, end: page.next == nil)
            scheduleSnapshot()
        } catch RelayError.unauthorized { handle(RelayError.unauthorized) } catch {
            guard ticketPages[t.key] != nil else { return }
            ticketPages[t.key]?.loading = false
            if !Task.isCancelled && !(error is CancellationError) { ticketPages[t.key]?.failedAt = Date() }
        }
    }

    /// Discard (ORCH-3336): close a question that no longer matters, with the same undo as an answer.
    func chooseDiscard(_ q: Question) {
        guard QuestionCardRules.showsDiscard(q) else { return }
        chooseAnswer(q, QuestionCardRules.discarded, discard: true)
    }

    /// `queued`: called with its client_id when the answer is in the outbox, before it is sent.
    func answer(_ q: Question, with option: String, discard: Bool = false, queued: (String) async -> Void = { _ in }) async {
        if discard && !QuestionCardRules.showsDiscard(q) { return }
        if q.isAllow && !q.message.body.options.contains(option) { return }
        let me = credentials?.phoneId
        dropRefusedAnswer(to: q.id)
        let item = outbox.enqueueAnswer(question: q, answer: option, discard: discard)
        markAnswered(q)
        walked(q.message.ticket.map { .topic(workspace: q.message.from, ticket: $0) } ?? .general(workspace: q.message.from))
        await queued(item.clientId)
        let events = await outbox.flush(using: client, route: answerRoute)
        guard credentials?.phoneId == me, me != nil || useMock else { return }   // signed out meanwhile: drop the late result
        if events.contains(.offline) { transportDown = true; announcement = "No connection. Your answer waits on this phone." }
        await handle(events)
        // ORCH-3434: the card shows Sent now; the lists are checked in the back (a full refresh took seconds with many workspaces)
        if events.contains(where: { if case .answered = $0 { true } else { false } }) { reconcileSoon() }
    }

    /// One quiet refresh in the back after the relay took an answer; a second call while one runs adds nothing.
    func reconcileSoon() {
        guard reconcileTask == nil else { return }
        reconcileTask = Task { [weak self] in
            await self?.refresh(retry: false, quiet: true)
            self?.reconcileTask = nil
        }
    }

    // MARK: Review stack (P4)

    /// The Outbox item of a swiped review card, if any.
    func verdictItem(for questionId: String) -> OutboxItem? { outbox.items.first { $0.kind == .answer && $0.questionMessageId == questionId && $0.verdict != nil } }

    /// Swipe result: queue (or, while still on this phone, change) the verdict, then try to send. Throws `Outbox.VerdictProblem`.
    /// `files`: voice recordings, pictures and files the person added to a talk (ORCH-444); the Outbox copies them.
    func submitVerdict(_ item: ReviewItem, _ verdict: ReviewVerdict, files: [DraftFile] = []) async throws {
        let summary = ReviewStackRules.summary(item, verdict: verdict, files: files.count)
        if verdictItem(for: item.id) != nil { try outbox.changeVerdict(question: item.question, answer: summary, verdict: verdict, files: files, known: messages) }
        else { try outbox.enqueueAnswer(question: item.question, answer: summary, verdict: verdict, files: files, known: messages) }
        markAnswered(item.question)
        await flushAnswers()
    }

    /// A card file of the stack (size and sha256 are checked by the client); nil = open it on the computer.
    func cardFile(_ file: CardFile) async -> Data? {
        // Only bytes that passed the size + sha256 check for exactly this card file; never the raw blobCache (filled without hashes).
        let key = "\(file.blobId)|\(file.sha256)|\(file.size)"
        if let d = verifiedCardFiles[key] { return d }
        guard let d = try? await client.cardFile(file) else { return nil }
        verifiedCardFiles[key] = d; return d
    }
    private var verifiedCardFiles: [String: Data] = [:]

    /// Take a swipe back (only while it is still on this phone, M4).
    func undoVerdict(_ questionId: String) {
        guard let i = verdictItem(for: questionId), i.canChangeVerdict else { return }
        outbox.discard(i.clientId)
    }

    func flushAnswers() async {
        let me = credentials?.phoneId
        let events = await outbox.flush(using: client, route: answerRoute)
        guard credentials?.phoneId == me, me != nil || useMock else { return }
        if events.contains(.offline) { transportDown = true; announcement = "No connection. Your answer waits on this phone." }
        await handle(events)
        if events.contains(where: { if case .answered = $0 { true } else { false } }) { await refresh() }
    }

    /// Answers waiting on this phone (question id -> option), shown as "sending" until the relay has them. A refused one
    /// is not in here: its card is open again with "Not sent · Try again" (ORCH-3434).
    var queuedAnswers: [String: String] {
        Dictionary(outbox.items.compactMap { i in i.kind == .answer && i.isWaiting ? i.questionMessageId.map { ($0, i.answer ?? "") } : nil }, uniquingKeysWith: { a, _ in a })
    }

    private func markAnsweredElsewhere(_ qid: String) {
        answeredElsewhere.insert(qid)
        if answeredElsewhereAt[qid] == nil { answeredElsewhereAt[qid] = Date() }
    }

    /// This phone's own answers to results the relay took (question or request id -> words and time): kept over a restart, so
    /// the ticket's chat still shows them (ORCH-6358).
    private(set) var ownReviews: [String: OwnReview] = [:] { didSet { contentRevision &+= 1 } }
    func keepReview(_ id: String, words: String) {
        guard questionLog[id]?.isReview == true || questions.contains(where: { $0.id == id && $0.isReview }) || v2.requests[id]?.isReview == true else { return }
        ownReviews[id] = OwnReview(words: words, at: Date())
        for old in ownReviews.sorted(by: { $0.value.at > $1.value.at }).dropFirst(OwnReview.keep) { ownReviews[old.key] = nil }
        scheduleSnapshot()
    }

    func answerTime(for questionId: String) -> Date? {
        if let sent = answerSentAt[questionId] { return sent }
        return outbox.items.first { $0.kind == .answer && $0.questionMessageId == questionId }
            .flatMap { SharedISO.iso.date(from: $0.createdAt) }
    }

    /// Acts on what the outbox did: answers recorded, refusals announced, sign-out handled.
    private func handle(_ events: [Outbox.Event]) async {
        for e in events {
            switch e {
            case .answered(_, let qid, let opt):
                answerSentAt[qid] = Date(); keepReview(qid, words: opt)
                let shown = questions.first { $0.id == qid }.map { QuestionCardRules.label($0, opt) } ?? opt
                answers[qid] = opt; answerTick += 1; announcement = "Answer sent: \(shown)"
            case .answerTaken(_, let qid, let text):
                // Only the answer value is kept; "" = answered elsewhere, value unknown (the card then shows no chip).
                answers[qid] = Outbox.takenAnswer(from: text) ?? ""; markAnsweredElsewhere(qid); message = nil
                noticeTick += 1; announcement = "Answered on your computer"
            case .questionTakenBack(_, let qid, let text):
                takenBackRefused.insert(qid); applyTakenBack()
                message = text; errorTick += 1; announcement = text
            case .sent: sendTick += 1; announcement = "Message sent"
            case .failed(let cid, let status, _):
                // ORCH-1942: never the relay's own text; the bubble keeps the sentence after this goes.
                let item = outbox.item(clientId: cid)
                if item?.kind == .answer { message = NotSentNote.answer; announcement = NotSentNote.answer; haptic(.error) }
                else {
                    message = NotSentNote.banner(workspace: item.flatMap { workspace($0.workspace) }.map { displayName($0.name) })
                    announcement = NotSentNote.spoken(NotSentNote.text(status: status))
                }
                errorTick += 1
            case .feedAnswered:
                announcement = "Answer sent"
                Task { [weak self] in await self?.pullItemsNow() }
            case .answerClosed:
                sayAlreadyAnswered()
                Task { [weak self] in await self?.pullItemsNow() }
            case .unauthorized: handle(RelayError.unauthorized)
            case .throttled: announcement = "Try again later"
            case .offline: break
            }
        }
    }

    /// Only the "Got it" lines, for the sent screen.
    func refreshUpdates() async {
        if let u = try? await client.updates() {
            if updates != u { updates = u }   // the same list again must not empty every prepared list (ORCH-4238)
            for qid in QuestionClosing.closedByTicket(questions: questions, updates: u, answers: answers, pending: Set(pendingAnswers.keys)) {
                answers[qid] = ""; markAnsweredElsewhere(qid)
            }
        }
    }

    /// Today's chat composer: plain text. `ticket` nil = a new topic. Offline it waits in the outbox.
    enum SendResult: Equatable { case sent(id: String), queued, failed }
    func sendChat(to workspaceId: String, text: String, ticket: String? = nil) async -> SendResult {
        let target: SendTarget = ticket.map { .topic(workspace: workspaceId, ticket: $0) } ?? .newTopic(workspace: workspaceId)
        guard let item = try? await send(MessageDraft(text: text), to: target) else { return .failed }
        if let id = outbox.item(clientId: item.clientId)?.sentMessageId ?? messages.first(where: { $0.clientId == item.clientId })?.id { return .sent(id: id) }
        return outbox.item(clientId: item.clientId)?.failure != nil ? .failed : .queued
    }

    // MARK: Messenger API (v3)

    /// Queue a message (text, voice, photos, files, location, feedback) and send what can be sent. Returns once the relay has it or
    /// the phone is offline (the item then waits in `outbox`, shown with a clock). Throws `SendRequest.Problem` for an empty or
    /// invalid draft. A text for a topic of the relay add-on resolves later via `ConversationBuilder.resolve`.
    /// `wait: false` (ORCH-3540, New topic): returns as soon as the message is saved on this phone; it leaves in the back,
    /// so the next ticket can be written at once. The placeholder ("Starting topic") shows from the outbox meanwhile.
    @discardableResult
    func send(_ draft: MessageDraft, to target: SendTarget, wait: Bool = true) async throws -> OutboxItem {
        var draft = draft
        if let replyTo = draft.replyTo, isGroupCopy(replyTo) { draft.replyTo = nil }
        let item = try await sendInternal(draft, to: target, wait: wait)
        // an @ tag with a task is also a command to the tagged workspace (§5.9, ORCH-2600); the id comes from the
        // message's client_id, so sending the same message again never makes a second command
        if case .topic(let host, let ticket) = target, let text = draft.text, !text.isEmpty, !draft.mentions.isEmpty {
            await sendTaskCommands(text: text, mentions: draft.mentions, host: host, ticket: ticket, seed: item.clientId)
        }
        return item
    }

    /// Any line that says it is of a group, also one no group shows (held behind a gap, over a limit, or in a form this
    /// app cannot read): an answer that names it goes to every member, so a plain send never does.
    func isGroupCopy(_ id: String) -> Bool {
        v2.notes[id]?.raw["body"]?["group"] != nil || texts.contains { $0.id == id && !$0.fromPhone && $0.message.body.group != nil }
    }

    /// Group sends explicitly opt into fan-out; plain sends strip group-copy quotes first.
    func sendInternal(_ draft: MessageDraft, to target: SendTarget, wait: Bool = true) async throws -> OutboxItem {
        let item = try outbox.enqueue(draft, to: target)
        // ORCH-2125: only a written index survives a relaunch. Until then the composer's copy is the only safe one.
        if await !outbox.waitUntilSaved(item.clientId), outbox.holdUnsaved(item.clientId, target: target) {
            throw Outbox.SaveProblem.notSaved
        }
        guard wait else {
            Task { [weak self] in await self?.flushOutbox() }
            return item
        }
        await flushOutbox()
        if let now = outbox.item(clientId: item.clientId) { return now }
        // Already listed by the relay (so removed from the outbox): report it as sent.
        var done = item; done.sentMessageId = messages.first { ($0.clientId ?? $0.message.body.clientId) == item.clientId }?.id
        return done
    }
    /// Try a refused message again / drop it.
    func retrySend(_ clientId: String) async { outbox.retry(clientId); await flushOutbox() }
    func discardSend(_ clientId: String) {
        // the files of an answer dropped in the chat: the answer goes too, its words come back (ORCH-6312)
        if let answer = outbox.items.first(where: { $0.after == clientId }) { discardAnswer(answer.clientId) } else { outbox.discard(clientId) }
    }

    // MARK: An answer in own words with files (ORCH-6312)

    /// Hands an answer with its files over: both are saved on this phone in one write, then they leave in the back, also
    /// after a restart. Throws when nothing was kept (the composer still has everything).
    func answerWithFiles(_ files: [DraftFile], to questionId: String, question: Question? = nil, feed: JSONValue? = nil,
                         answer: String, typed: String, in target: SendTarget) async throws {
        dropRefusedAnswer(to: questionId)
        let item = try outbox.enqueueAnswer(to: questionId, question: question, feed: feed, answer: answer, typed: typed, files: files, in: target)
        if await !outbox.waitUntilSaved(item.clientId), outbox.dropUnsaved(answer: item.clientId) { throw Outbox.SaveProblem.notSaved }
        if let question { markAnswered(question) }
        sendingAnswers.insert(questionId)
        Task { [weak self] in await self?.flushOutbox(); self?.sendingAnswers.remove(questionId) }
    }
    private var answerRoute: Outbox.AnswerRoute {
        .init(sendFeed: { [weak self] in try await self?.sendDevice($0) },
              isClosed: { [weak self] item in
                  guard let self, let q = item.questionMessageId else { return false }
                  if item.feedAnswer != nil { return self.v2.requests[q].map { !$0.isOpen } ?? false }
                  return self.answers[q] != nil || self.takenBackRefused.contains(q)
              },
              closed: { [weak self] in self?.putBack($0) },
              answered: { [weak self] item in
                  guard let self, let q = item.questionMessageId else { return }
                  self.keepReview(q, words: item.answer ?? "")
                  if item.feedAnswer != nil { self.setV2Answer(q, accepted: .some(RequestCard.Option.ownId), failed: .some(nil)) }
                  else { self.answerSentAt[q] = Date(); self.answers[q] = item.answer ?? "" }
              })
    }
    /// A refused answer with files whose question closed has no card left with Try again: its words come back, it goes.
    private func dropRefusedOfClosed() {
        let route = answerRoute
        for item in outbox.items where item.typedWords != nil && item.failure != nil && route.isClosed(item) {
            discardAnswer(item.clientId); sayAlreadyAnswered()
        }
    }
    /// Another answer takes the place of a refused one with files: what was typed comes back.
    func dropRefusedAnswer(to questionId: String) {
        for item in outbox.items where item.typedWords != nil && item.failure != nil && item.mayBeStored != true && item.questionMessageId == questionId { discardAnswer(item.clientId) }
    }
    private func sayAlreadyAnswered() { message = "This question is already answered."; errorTick += 1; announcement = message }
    /// Words of an answer that did not get there: they wait in the message box of their chat, below what is typed there.
    /// On the disk before the answer leaves the outbox, so they are never in neither place.
    private(set) var wordsBackTick = 0
    func putBack(_ item: OutboxItem) {
        guard let words = item.typedWords, !words.isEmpty else { return }
        let key = DraftStore.Key(target: item.answerChat), typed = drafts[key] ?? ""
        drafts[key] = typed.isEmpty ? words : typed + "\n" + words
        drafts.saveNow(); DraftStore.flush(); wordsBackTick += 1
    }

    func flushOutbox() async {
        await restored()
        let me = credentials?.phoneId
        dropRefusedOfClosed()
        guard !outbox.items.isEmpty, credentials != nil || useMock else { return }
        if outbox.items.contains(where: { $0.isWritingDown && !writingDown.contains($0.clientId) }) {
            Task { [weak self] in await self?.writeDownWaitingVoices() }   // left from before a relaunch
        }
        let events = await outbox.flush(using: client, route: answerRoute)
        guard credentials?.phoneId == me else { return }
        if events.contains(.offline) {
            transportDown = true
            announcement = outbox.lastSaveError == nil ? "No connection. The message waits on this phone." : "No connection."
        }
        await handle(events)
        if events.contains(where: { if case .sent = $0 { true } else { false } }) { await reloadMessages(); await refreshUpdates(); await refreshNews() }
    }

    /// What the conversation builders read.
    var conversationInputs: ConversationInputs {
        cached(\.inputs) {
            ConversationInputs(workspaces: workspaces, messages: texts, tickets: tickets, questions: chatData.questions, answers: answers, ownReviews: ownReviews,
                               outbox: outbox.items, speak: settings.speak, erased: archive.erased,
                               commands: v2Commands.value(v2.commands), requests: v2Requests.value(v2.requests),
                               notes: groupLines.plain, news: newsLeft(TicketNewsRules.unseen(settings.ticketNews)), spaceChats: spaceChats)
        }
    }
    /// The workspace list: presence, General and topics with status, unread, "Starting topic…".
    /// The inputs sorted into conversations once per change (ORCH-3276): the list and every open chat read from it.
    private var preparedInputs: ConversationBuilder.Prepared { cached(\.prepared) { ConversationBuilder.prepare(conversationInputs) } }
    var workspaceSummaries: [WorkspaceSummary] {
        let all = allWorkspaceSummaries
        return hiddenHere.hidden.isEmpty ? all : all.filter { !isHiddenHere($0.id) }
    }
    /// With the ones hidden on this phone: for a page that is open anyway.
    var allWorkspaceSummaries: [WorkspaceSummary] {
        cached(\.summaries, marks: true) { derivedCache.rebuilds += 1; return incrementalSummaries() }
    }
    /// Per workspace: the inputs its summary was built from and the summary. Kept across changes (ORCH-3434): with 30
    /// workspaces x 200 chats a full rebuild took over half a second on every new message.
    @ObservationIgnored private var summaryMemo: [String: (key: WorkspaceSummaryKey, summary: WorkspaceSummary)] = [:]
    @ObservationIgnored private var summaryKeys = WorkspaceSummaryKey.Memo()
    #if DEBUG
    /// Workspaces rebuilt by the last list rebuild (tests).
    @ObservationIgnored private(set) var lastSummaryBuilds = 0
    #endif
    private func incrementalSummaries() -> [WorkspaceSummary] {
        let d = conversationInputs, read = readState
        let keys = summaryKeys.keys(d, read: read)
        var memo: [String: (key: WorkspaceSummaryKey, summary: WorkspaceSummary)] = [:]
        var built = 0
        let out = d.workspaces.map { w -> WorkspaceSummary in
            let key = keys[w.id] ?? WorkspaceSummaryKey(workspace: w), presence = Presence.of(lastSeen: contacts[w.id] ?? w.lastSeen, now: clock())
            if let old = summaryMemo[w.id], old.key == key {
                let s = old.summary.at(presence)
                memo[w.id] = (key, s); return s
            }
            built += 1
            let s = ConversationBuilder.summary(of: w, d, read: read, preparedInputs).at(presence)
            memo[w.id] = (key, s); return s
        }
        summaryMemo = memo
        #if DEBUG
        lastSummaryBuilds = built
        #endif
        return ConversationBuilder.order(out)
    }
    func conversationItems(_ id: ConversationID) -> [ConvItem] {
        let r = resolve(id)
        return cached(\.items, r) { ConversationBuilder.items(r, conversationInputs, preparedInputs) }
    }
    /// A "starting" conversation becomes its topic once the workspace acked it; others are returned unchanged.
    func resolve(_ id: ConversationID) -> ConversationID { cached(\.resolved, id) { ConversationBuilder.resolve(id, conversationInputs) } }
    func presence(of workspaceId: String, now: Date = Date()) -> Presence { Presence.of(lastSeen: lastSeen(of: workspaceId), now: now) }
    func status(of workspaceId: String, now: Date = Date()) -> WorkspaceStatus { WorkspaceStatus.of(connection: connection, presence: presence(of: workspaceId, now: now)) }

    func unread(_ id: ConversationID) -> Int {
        max(readState.unread(ReadState.key(id), in: conversationItems(id)), conversationInputs.news[ReadState.key(id)] ?? 0)
    }
    // Archive, delete, auto-archive (phone-local)

    private func lastAt(_ id: ConversationID) -> String? {
        let summary = allWorkspaceSummaries.first { $0.id == id.workspace }
        if case .general = id { return summary?.general.lastAt }
        return summary?.topics.first { $0.id == id }?.lastAt
    }
    private func change(_ edit: (inout ArchiveStore) -> Void) { var a = archive; edit(&a); archive = a; a.save() }
    func archiveChat(_ id: ConversationID) {
        if case .general = id { return }   // always there (ORCH-6216)
        haptic(.firm); let at = lastAt(id); change { $0.archive(ReadState.key(id), lastAt: at) }
    }
    func moveBack(_ id: ConversationID) { let at = lastAt(id); change { $0.moveBack(ReadState.key(id), lastAt: at) } }
    /// Delete = this phone's copy only; the ticket and the workspace are untouched.
    func deleteChat(_ id: ConversationID) {
        if case .general = id { return }
        guard let last = conversationItems(id).map(\.at).max() else { return }
        haptic(.warning)
        change { $0.erase(ReadState.key(id), upTo: last) }
    }
    func setAutoArchive(days: Int) { change { $0.autoDays = days } }
    /// What the list of one workspace shows, and what is archived.
    func split(_ summary: WorkspaceSummary) -> (topics: [TopicSummary], archived: [ArchivedChat]) { archive.split(summary) }
    /// Read on every Chats list draw: built once per change (the archive and the minute are inputs of the cache too).
    var archivedCount: Int { cached(\.archivedCount, marks: true) { workspaceSummaries.reduce(0) { $0 + archive.split($1).archived.count } } }

    /// Opening a conversation (or a new message arriving in the open one) marks it read, but only what was seen:
    /// while scrolled up, new messages stay unread. Phone-local.
    /// Answering is reading (ORCH-3018): the question's chat counts as read up to the question on this phone at once;
    /// the workspace marks it read on every other device when the answer arrives. What came after it stays unread.
    func markAnswered(_ q: Question) {
        var r = readState; r.markRead(ReadState.key(ReadRules.conversation(of: q)), upTo: q.message.createdAt)
        setReadState(r)
    }

    func markRead(_ id: ConversationID, atBottom: Bool = true) {
        if atBottom, case .topic(let w, let t) = id { seenNews(w, t) }
        let items = conversationItems(id)
        guard let last = ReadRules.readUpTo(items.map { ($0.id, $0.at, $0.incoming) }, atBottom: atBottom) else { return }
        var r = readState; r.markRead(ReadState.key(id), upTo: last)
        if atBottom {
            switch id {
            case .topic(let w, let t): sendReadMark(workspace: w, ticket: t)
            case .general(let w):
                if let seq = items.compactMap(\.seq).max() { r.markSequenceRead(ReadState.key(id), upTo: seq) }
                sendReadMark(workspace: w, ticket: nil)
            default: break
            }
        }
        setReadState(r)
    }

    // Settings, mute, remove, invitations

    // ORCH-3434: the bell and the switches change on the tap and are sent behind; only when the server says no (or
    // cannot be reached) the control goes back and one line says so with Try again (`tapProblem`).
    func updateSettings(_ patch: SettingsPatch) async {
        guard patch.isValid else { return }
        haptic(.tick)
        let id = settingsLine.tap { $0 = TapRules.applied(patch, to: $0) }
        do {
            let all = try await client.updateSettings(patch)
            if settingsLine.saved(id, whole: all) { message = nil; tapProblem = nil }
        } catch {
            guard settingsLine.refused(id) else { return }
            tapFailed(error, TapRules.settingNotSaved) { [weak self] in await self?.updateSettings(patch) }
        }
    }
    func muteAll(_ mute: Mute) async {
        haptic(.tick)
        let id = settingsLine.tap { $0.muteAllUntil = mute.wire }
        do {
            let all = try await client.muteAll(mute)
            if settingsLine.saved(id, whole: all, { $0.muteAllUntil = all.muteAllUntil }) { message = nil; tapProblem = nil }
        } catch {
            guard settingsLine.refused(id) else { return }
            tapFailed(error, TapRules.muteNotSaved) { [weak self] in await self?.muteAll(mute) }
        }
    }
    func setGroupMute(_ key: GroupKey, _ mute: Mute) async {
        haptic(.tick)
        let id = settingsLine.tap { $0.groupMutes = TapRules.groupMutes($0.groupMutes ?? [], key: key, mute: mute) }
        do {
            let result = try await client.setGroupMute(key, mute: mute)
            let known = settingsLine.saved(id) {
                var groups = ($0.groupMutes ?? []).filter { $0.key != key }
                if MuteRules.isMuted(result.mutedUntil) { groups.append(result) }
                $0.groupMutes = groups
            }
            if known { message = nil; tapProblem = nil }
        } catch {
            guard settingsLine.refused(id) else { return }
            tapFailed(error, TapRules.muteNotSaved) { [weak self] in await self?.setGroupMute(key, mute) }
        }
    }

    // News of a ticket (ORCH-5921)
    func ticketNews(_ workspace: String, _ ticket: String?) -> TicketNews? { TicketNewsRules.find(settings.ticketNews, workspace: workspace, ticket: ticket) }
    func setTicketNews(_ workspace: String, _ ticket: String, on: Bool) async {
        haptic(.tick)
        let patch = TicketNewsPatch(news: on)
        let id = settingsLine.tap { $0.ticketNews = TicketNewsRules.applied(patch, to: $0.ticketNews, workspace: workspace, ticket: ticket) }
        do {
            let list = try await client.setTicketNews(workspace: workspace, ticket: ticket, patch)
            if settingsLine.saved(id, { $0.ticketNews = list }) { message = nil; tapProblem = nil }
        } catch {
            guard settingsLine.refused(id) else { return }
            tapFailed(error, TapRules.newsNotSaved) { [weak self] in await self?.setTicketNews(workspace, ticket, on: on) }
        }
    }
    /// The open ticket's newest was on screen: read here is read on every device of the person. Quiet: without a
    /// connection the count comes back with the next refresh and is told again.
    private func seenNews(_ workspace: String, _ ticket: String) {
        guard let n = ticketNews(workspace, ticket), n.unseen > 0 else { return }
        settingsLine.told { $0.ticketNews = TicketNewsRules.applied(.seen, to: $0.ticketNews, workspace: workspace, ticket: ticket) }
        Task { [weak self, client] in
            guard let list = try? await client.setTicketNews(workspace: workspace, ticket: ticket, .seen), let self, self.credentials != nil || self.useMock else { return }
            self.setTicketNews(list)
        }
    }
    func setTicketNews(_ list: [TicketNews]) { if settings.ticketNews != list { settingsLine.told { $0.ticketNews = list } } }
    /// After an own line: the relay turned the news of its ticket on.
    private func refreshNews() async {
        guard let s = try? await client.settings(), credentials != nil || useMock, settings.ticketNews != s.ticketNews else { return }
        settingsLine.told { $0.ticketNews = s.ticketNews }
    }

    /// A control that changed on the tap and went back (ORCH-3434): what to say, and the same change again.
    struct TapProblem: Identifiable {
        let id = UUID()
        let text: String
        let retry: @MainActor () async -> Void
    }
    private(set) var tapProblem: TapProblem?
    func dismissTapProblem() { tapProblem = nil }
    /// The server said no: the control is back, one line with Try again, the error haptic. A lost sign-in still signs out.
    private func tapFailed(_ error: Error, _ text: String, retry: @escaping @MainActor () async -> Void) {
        if case RelayError.unauthorized = error { handle(error); return }
        if Self.isOffline(error) { transportDown = true }
        tapProblem = TapProblem(text: text, retry: retry)
        haptic(.error); errorTick += 1; announcement = text
    }
    func isMutedAll(now: Date = Date()) -> Bool { MuteRules.isMuted(settings.muteAllUntil, now: now) }
    func isGroupMuted(_ key: GroupKey, now: Date = Date()) -> Bool {
        (settings.groupMutes ?? []).contains { $0.key == key && MuteRules.isMuted($0.mutedUntil, now: now) }
    }
    func notificationsMuted(workspace: String, group: GroupKey? = nil, now: Date = Date()) -> Bool {
        MuteRules.isMuted(all: settings.muteAllUntil, workspace: self.workspace(workspace)?.mutedUntil,
                          group: group, groups: settings.groupMutes ?? [], now: now)
    }
    func setMute(_ workspaceId: String, _ mute: Mute) async {
        haptic(.tick)
        let before = workspace(workspaceId)?.mutedUntil
        setLocalMute(workspaceId, mute.wire)
        do {
            let w = try await client.setMute(workspace: workspaceId, mute: mute)
            if let i = workspaces.firstIndex(where: { $0.id == w.id }) { workspaces[i] = w }
            message = nil; tapProblem = nil
        } catch {
            setLocalMute(workspaceId, before)
            tapFailed(error, TapRules.muteNotSaved) { [weak self] in await self?.setMute(workspaceId, mute) }
        }
    }
    /// Hide or Show in the person's lists (ORCH-4525): on the tap, back when the relay says no. Chats, questions and
    /// pushes of the workspace stay as they are.
    func setHidden(_ workspaceId: String, _ hidden: Bool) async {
        haptic(.tick)
        let before = workspace(workspaceId)?.hidden
        setLocalHidden(workspaceId, hidden)
        let tap = hideTaps
        hideLast[workspaceId] = tap
        do {
            let w = try await client.setHidden(workspace: workspaceId, hidden: hidden)
            guard hideLast[workspaceId] == tap else { return }   // tapped again meanwhile: that tap decides
            setLocalHidden(w.id, w.hidden ?? hidden)
            message = nil; tapProblem = nil
        } catch {
            guard hideLast[workspaceId] == tap else { return }
            setLocalHidden(workspaceId, before)
            tapFailed(error, TapRules.hideNotSaved) { [weak self] in await self?.setHidden(workspaceId, hidden) }
        }
    }
    private func setLocalHidden(_ workspaceId: String, _ hidden: Bool?) {
        hideTaps += 1
        guard let i = workspaces.firstIndex(where: { $0.id == workspaceId }), workspaces[i].hidden != hidden else { return }
        workspaces[i].hidden = hidden
    }
    func setLocalMute(_ workspaceId: String, _ until: String?) {
        guard let i = workspaces.firstIndex(where: { $0.id == workspaceId }), workspaces[i].mutedUntil != until else { return }
        workspaces[i].mutedUntil = until
    }
    /// Team chat step 2 (ORCH-1175): workspaces the person asked to add, per ticket chat, until the host lists them.
    /// When each was asked; an ask counts for `TeamChatRules.askWindow`, so a refused Add can be tried again.
    var teamAsked: [String: [String: Date]] = [:]
    /// Counts Hide and Show taps: a list that was on its way meanwhile keeps what the person tapped (ORCH-4525).
    @ObservationIgnored private var hideTaps = 0
    @ObservationIgnored private var hideLast: [String: Int] = [:]
    func teamPending(_ workspace: String, _ ticket: String, members: [GroupMember], now: Date = Date()) -> Set<String> {
        TeamChatRules.pending(teamAsked[Self.teamKey(workspace, ticket)] ?? [:], members: members, now: now)
    }
    static func teamKey(_ workspace: String, _ ticket: String) -> String { workspace + "|" + ticket }

    /// The person's Add in a ticket chat: a text with the choice to the ticket's workspace, which adds the workspace
    /// (only one it may add) and sends the change to the phones. The text carries the phone's envelope like every other
    /// send (ORCH-2814: it went without one, so a workspace or relay that takes only texts with an envelope dropped it).
    /// The phone then waits a few seconds for the outcome: the new member in the chat's list, or the workspace's note
    /// on this text saying why it could not add it. `nil` = it could not be asked (the error is in `message`); an older relay drops the choice (no
    /// `team: true` in the reply), then the text stands alone and the app says so.
    @discardableResult
    func addToTicketChat(workspace: String, ticket: String, add: Workspace, waitTries: Int = 6) async -> TeamAddOutcome? {
        let idKey = Self.teamKey(workspace, ticket) + "|" + add.id
        var request = SendRequest(to: workspace, clientId: teamAddClientId(workspace: workspace, ticket: ticket, add: add.id),
                                  text: TeamChatRules.addText(WorkspaceAlias.name(for: add)), ticket: ticket,
                                  team: TeamChoice(add: add.id))
        do {
            try request.validate()
            request.envelope = MessageSigner.envelope(forText: request, phoneId: credentials?.phoneId)
            let receipt: SendReceipt
            do { receipt = try await client.send(request) }
            catch { if !Self.isRetryable(error) { teamAddClientIds[idKey] = nil }; throw error }
            teamAddClientIds[idKey] = nil   // the relay has it: a later Add is a new ask
            await refresh(quiet: true)
            guard receipt.team == true else { message = TeamChatRules.notReady; announcement = message; return nil }
            let key = Self.teamKey(workspace, ticket)
            teamAsked[key, default: [:]][add.id] = Date()
            message = nil
            for i in 0..<max(waitTries, 1) {
                if i > 0 { try? await Task.sleep(for: .milliseconds(700)); await refresh(quiet: true) }
                let group = TeamChatRules.group(in: groups.groups, workspace: workspace, ticket: ticket)
                let members = TeamChatRules.members(group, workspace: workspace, workspaceName: self.workspace(workspace)?.displayName ?? "")
                let note = teamNote(replyingTo: receipt.id, from: workspace)
                switch TeamChatRules.outcome(add: add.id, members: members, note: note) {
                case .asked: continue
                case .refused(let why):
                    teamAsked[key]?[add.id] = nil   // it can be picked again at once
                    announcement = why
                    return .refused(why)
                case let other: return other
                }
            }
            return .asked
        } catch { handle(error); return nil }
    }
    /// One client_id per Add until the relay took it or refused it (ORCH-3698): a tap again after a lost reply is the same
    /// text (the relay answers it as a duplicate), not a second "Add X".
    @ObservationIgnored private var teamAddClientIds: [String: String] = [:]
    func teamAddClientId(workspace: String, ticket: String, add: String) -> String {
        let key = Self.teamKey(workspace, ticket) + "|" + add
        if let id = teamAddClientIds[key] { return id }
        let id = UUID().uuidString.lowercased(); teamAddClientIds[key] = id; return id
    }
    /// The ticket's workspace's note on the person's Add text (ORCH-2814), newest first.
    func teamNote(replyingTo id: String, from workspace: String) -> String? {
        // the note, not the "Got it" ack every phone text gets with the same reply_to
        if let old = messages.first(where: { $0.message.replyTo == id && $0.message.from == workspace && $0.message.body.update?.kind == "note" }) {
            return old.message.body.text
        }
        // since 2 December it comes on the feed (ORCH-6785)
        return v2.notes.values.filter { $0.replyTo == id && $0.from == workspace && $0.updateKind == "note" }
            .max { $0.createdAt < $1.createdAt }.map { GroupLines.text(summary: $0.summary, details: $0.details) }
    }

    /// Asks the workspace to leave Mobile mode; the banner goes once its next heartbeat says so.
    func turnOffMobileMode(_ workspaceId: String) async {
        do { try await client.turnOffMobileMode(workspace: workspaceId); message = nil } catch { handle(error) }
    }
    /// Drops the workspace from this phone (its conversations disappear from the list).
    func removeWorkspace(_ workspaceId: String) async {
        do {
            try await client.removeWorkspace(workspaceId)
            workspaces.removeAll { $0.id == workspaceId }
            messages.removeAll { $0.workspaceId == workspaceId }; updates.removeAll { $0.workspace == workspaceId }
            questions.removeAll { $0.message.from == workspaceId }; questionLog = questionLog.filter { $0.value.message.from != workspaceId }
            ticketPins.removeAll { $0.workspace == workspaceId }
            hiddenHere.forget(workspaceId)
            ticketFilter.workspaces.removeAll { $0 == workspaceId }
            for i in outbox.items where i.workspace == workspaceId { outbox.discard(i.clientId) }
            for held in HeldAccept.all.values where held.workspace == workspaceId { takeBackAccept(held.id) }
            path = []; message = nil
        } catch { handle(error) }
    }
    /// An `orch://pair?...` link opened while already paired: adds its workspaces to this phone. Returns the added workspaces.
    @discardableResult
    func redeemInvitation(_ text: String) async -> [WorkspaceRef] {
        guard let link = try? PairingLink(text) else { message = RelayError.badLink.localizedDescription; return [] }
        // Never forward a code to a server it was not made for.
        guard isForPairedServer(link) else { message = IncomingInvite.otherServer; return [] }
        guard redeeming.insert(link.code).inserted else { return [] }
        defer { redeeming.remove(link.code) }
        do {
            let r = try await client.redeem(code: link.code)
            await refresh()
            return r.workspaces
        } catch {
            if case RelayError.api(let status, _, _) = error, status == 410 { message = InviteWording.expired }
            else if case RelayError.api(let status, _, _) = error, status == 404 { message = InviteWording.notValid }
            else { handle(error) }
            return []
        }
    }

    // Voice

    /// Settings-aware transcriber: relay first (`swiss_german` -> de-CH), then this phone.
    func voiceTranscriber() -> VoiceTranscriber {
        let c = client
        // The scripted recorder (UI tests, mock) writes bytes that are not audio: asking this phone's speech recognition would only
        // raise the system permission alert or download speech assets, and the memo bubble waits for the transcript.
        if voiceMode == .scripted {
            return VoiceTranscriber(relay: { audio, lang in try await c.transcribe(audio: audio, language: lang) },
                                    onDevice: { _, _ in throw RelayError.network("scripted audio") })
        }
        return VoiceTranscriber(relay: { audio, lang in try await c.transcribe(audio: audio, language: lang) })
    }
    func makeVoiceRecorder() -> VoiceRecorder { VoiceRecorder(mode: voiceMode == .live ? .live : .scripted) }
    /// Voice in a chat (ORCH-3434): the bubble shows at once and the words fill in. The memo is queued with
    /// `writing: true` (kept on the phone, not sent), written down in the back, then sent. A relaunch in between writes
    /// it down again (`writeDownWaitingVoices`).
    @discardableResult
    func sendVoiceAtOnce(_ segment: VoiceSegment, replyTo: String?, to target: SendTarget) async throws -> OutboxItem {
        let placeholder = DraftVoice(url: segment.url, duration: segment.duration, transcript: "", lang: settings.swissGerman ? "de-CH" : "en",
                                     langSource: .setting, writing: true)
        let item = try outbox.enqueue(MessageDraft(voice: placeholder, replyTo: replyTo), to: target)
        _ = await outbox.waitUntilSaved(item.clientId)
        Task { [weak self] in await self?.writeDown(item.clientId) }
        return item
    }
    /// Voice memos being written down right now (so a second call does not start the same one twice).
    @ObservationIgnored private var writingDown: Set<String> = []
    /// Writes down one queued memo from its copy in the outbox, fills its words in and sends it.
    func writeDown(_ clientId: String) async {
        guard !writingDown.contains(clientId), let item = outbox.item(clientId: clientId), item.isWritingDown, let v = item.voice else { return }
        writingDown.insert(clientId); defer { writingDown.remove(clientId) }
        let url = outbox.fileURL(item, v.file)
        let t = await voiceTranscriber().transcribe(file: url, swissGerman: settings.swissGerman, corrected: nil)
        guard outbox.fillTranscript(clientId, transcript: t.text, lang: t.lang, langSource: t.langSource) else { return }   // discarded meanwhile
        await flushOutbox()
    }
    /// After a relaunch: memos that were still being written down are written down again.
    func writeDownWaitingVoices() async {
        for id in outbox.items.filter({ $0.isWritingDown && !writingDown.contains($0.clientId) }).map(\.clientId) { await writeDown(id) }
    }

    /// Record -> transcribe -> a draft ready for `send`. `corrected` = the language picked in the long-press menu.
    func voiceDraft(for segment: VoiceSegment, corrected: String? = nil) async -> DraftVoice {
        let t = await voiceTranscriber().transcribe(file: segment.url, swissGerman: settings.swissGerman, corrected: corrected)
        return DraftVoice(url: segment.url, duration: segment.duration, transcript: t.text, lang: t.lang, langSource: t.langSource)
    }

    // Read aloud

    /// The clip for a workspace text with a play button, nil when it has none.
    func speechClip(_ item: ConvItem, workspaceName: String) -> SpeechClip? {
        guard item.incoming, item.canPlay else { return nil }
        let lang = item.speak?.lang ?? "en"
        return SpeechClip(messageId: item.id, text: item.text, summary: item.speak?.summary, lang: lang, title: workspaceName)
    }
    /// Play one text; the next unheard playable texts of the same conversation follow (auto-next).
    func play(_ item: ConvItem, in id: ConversationID) {
        let name = workspace(id.workspace)?.displayName ?? "orch"
        let items = conversationItems(id)
        guard let clip = speechClip(item, workspaceName: name) else { return }
        let after = items.drop { $0.id != item.id }.dropFirst().filter { !speech.isListened($0.id) }.compactMap { speechClip($0, workspaceName: name) }
        speech.play(clip, then: Array(after))
    }

    /// New chat: the first text has no ticket; the workspace's "Got it" creates one. Opens that ticket chat, else the workspace chat.
    func startTopic(workspaceId: String, text: String) async {
        switch await sendChat(to: workspaceId, text: text) {
        case .sent(let id):
            var tries = 0
            while ack(for: id) == nil, tries < 4 { try? await Task.sleep(for: .milliseconds(700)); await refreshUpdates(); tries += 1 }
            if let t = ack(for: id)?.ticket { path = [.ticket(workspace: workspaceId, ticket: t)] } else { path = [.workspace(workspaceId)] }
        case .queued: path = [.workspace(workspaceId)]
        case .failed: break
        }
    }

    func transcribe(_ audio: Data) async throws -> String {
        do { return try await client.transcribe(audio: audio, language: nil).text }
        catch RelayError.unauthorized { handle(RelayError.unauthorized); throw RelayError.unauthorized }
    }

    /// Image bytes of a ticket attachment, from the relay with the paired credentials; kept in memory and on disk between
    /// starts (ORCH-3535), so a picture already seen is not downloaded again.
    /// Disk reads and writes run off the main thread and the bytes kept in memory have a limit (ORCH-4235).
    func blob(_ id: String) async -> Data? {
        if let d = blobCache.get(id) { return d }
        let dir = blobDirectory
        if let d = await Task.detached(priority: .userInitiated, operation: { BlobDiskCache.read(id, in: dir) }).value {
            keepBlob(d, id); return d
        }
        guard credentials != nil || useMock, let d = try? await client.blob(id: id) else { return nil }
        keepBlob(d, id)
        Task.detached(priority: .utility) { BlobDiskCache.write(d, id: id, in: dir) }
        return d
    }
    private func keepBlob(_ d: Data, _ id: String) { blobCache.put(d, id) }
    private var blobDirectory: URL { BlobDiskCache.directory(besideOutbox: outboxDirectory) }
    /// Raw picture and file bytes seen lately: at most `blobCacheBytes`, emptied on a memory warning (the decoded
    /// thumbnails have their own bounded cache).
    @ObservationIgnored let blobCache = BlobBytes(limit: 32 * 1024 * 1024)
    @ObservationIgnored private var memoryWarning: NSObjectProtocol?

    func registerPush(token: String) async {
        try? await client.registerPush(apnsToken: token, sandbox: PushPermission.sandbox)
    }

    /// Push tap on a question: the right chat, scrolled to the question.
    /// `workspace` is the one the push names. When the phone does not show the question (the workspace is not accepted
    /// yet, ORCH-6332), its page opens: the Accept card there says why.
    func openQuestion(messageId: String, workspace: String? = nil) {
        focusedQuestion = messageId; tab = .chats
        routeQuestion(messageId, orWorkspace: workspace)
        let opened = path
        Task {
            await refresh()
            guard path == opened else { return }   // the person moved on meanwhile
            routeQuestion(messageId, orWorkspace: workspace)
        }
    }

    private func routeQuestion(_ id: String, orWorkspace workspace: String?) {
        if let q = questionLog[id] { return route(to: q) }
        if !routeFeedItem(id), let workspace, workspaces.contains(where: { $0.id == workspace }) { path = [.workspace(workspace)] }
    }

    /// ORCH-3183: a push about an item of the one feed (a request or a message to the person) opens the chat that shows
    /// it (V2Place), so a tap never lands on an empty chat. false = the phone does not have the item (yet).
    @discardableResult
    func routeFeedItem(_ id: String) -> Bool {
        let known = Set(workspaces.map(\.id))
        guard let place = v2.requests[id].map({ V2Place.conversation($0.message, workspaces: known) })
                ?? v2.notes[id].map({ V2Place.conversation($0, workspaces: known) }) else { return false }
        path = Self.route(place)
        return true
    }

    static func route(_ place: ConversationID) -> [ChatRoute] {
        switch place {
        case .general(let ws): [.workspace(ws), .general(ws)]
        case .topic(let ws, let t): [.workspace(ws), .ticket(workspace: ws, ticket: t)]
        case .starting(let ws, let id): [.workspace(ws), .starting(workspace: ws, id: id)]
        }
    }
    private func route(to q: Question) {
        let ws = q.message.from
        if q.isMakeTicket {
            path = [.workspace(ws), .general(ws)]
            return
        }
        path = q.message.ticket.map { [.workspace(ws), .ticket(workspace: ws, ticket: $0)] } ?? [.workspace(ws)]
    }

    /// Text push tap: that workspace's chat (the topic when the push names one). A message of the one feed opens the
    /// chat it is shown in (ORCH-3183), once the phone has it.
    func openMessages(workspaceId: String, ticket: String? = nil, textId: String? = nil) {
        focusedQuestion = nil; tab = .chats
        if textId.map({ routeFeedItem($0) }) != true {
            path = ticket.map { [.workspace(workspaceId), .ticket(workspace: workspaceId, ticket: $0)] } ?? [.workspace(workspaceId)]
        }
        let opened = path
        Task {
            await refresh()
            if let textId, path == opened { routeFeedItem(textId) }
        }
    }

    /// Sign out: this phone forgets its pairing at once. When the relay could not be told (no network, relay down), the old sign-in is kept
    /// as a pending sign-out and sent again when the app is next active (ORCH-3695): the token must not stay valid and
    /// pushes must stop, also after an offline sign-out.
    func signOut() async {
        let old = credentials
        do { try await client.signOut() }
        catch { if let old, PendingSignOut.shouldRetry(error) { pendingSignOut.save(old) } }
        credentialStore.delete(); PhoneKey.delete(); trust.clear(); if !useMock { TrustStore.savePhoneId(nil) }
        reset()
    }

    /// Where a sign-out the relay has not heard yet waits (keychain; memory on the mock relay).
    let pendingSignOut: PendingSignOut.Store
    @ObservationIgnored private var finishingSignOut = false
    /// Sends a waiting sign-out again (app launch and every return to the app). Ends it when the relay took it, said the
    /// sign-in is gone already, or refused it for good; keeps it while the relay cannot be reached.
    func finishPendingSignOut() async {
        guard !finishingSignOut, let old = pendingSignOut.load() else { return }
        finishingSignOut = true; defer { finishingSignOut = false }
        let c: any RelayAPI
        if let mock { c = mock } else { c = URLSessionRelayClient(base: old.relay, credentials: old, session: session) }
        do { try await c.signOut() } catch { if PendingSignOut.shouldRetry(error) { return } }
        if pendingSignOut.load() == old { pendingSignOut.delete() }
    }

    /// What opening things left on the phone: the in-app browser's logins to dashboards, the small previews of shared
    /// pictures, and opened files (ORCH-5174).
    static func forgetOpened() {
        clearBrowser()
        try? FileManager.default.removeItem(at: inboxThumbRoot)
        OpenedFiles.removeAll()
    }

    private func reset() {
        Self.forgetOpened()
        dataGeneration &+= 1   // ORCH-4237: a refresh, pull or stream still on its way shows nothing of the old pairing
        snapshotTask?.cancel(); snapshotTask = nil; snapshotRevision = -1; restoredFromSnapshot = false
        restoring?.cancel(); restoring = nil; feedTidied = (Date(), 0)
        LocalSnapshotStore.delete(at: snapshotURL)
        defaults.removeObject(forKey: "pairedPhoneId")
        for t in undoTimers.values { t.cancel() }
        undoTimers = [:]; pendingAnswers = [:]; pendingAnswerAt = [:]; chosenAnswers = [:]; moves = [:]; moveTimers.values.forEach { $0.cancel() }; moveTimers = [:]; sendingAnswers = []; reconcileTask?.cancel(); reconcileTask = nil; summaryMemo = [:]
        outbox.wipe(); drafts.wipe(); contacts = [:]; contactsUnsaved = false; NotificationCenter.default.post(name: .orchTextMemoEmpty, object: nil)
        speech.reset(); settingsLine = SettingsLine(); messagesNext = nil; messagesWholeTo = nil; readToTheStart = false; olderFailed = false; ticketPages = [:]; ticketOnly = []; relayLacksTicketPages = false
        FreezeReports.clear()
        SharedDropStore.shared()?.removeAll(); ShareUploadPass.save(nil)   // shared drops of this pairing never go up under the next one (ORCH-4003)
        liveFlushTask?.cancel(); liveFlushTask = nil; livePending = []; feedPulling = false
        v2 = V2Fold(); v2Cursor = nil; v2Missing = false; feedState = nil; feedCursor = nil; feedReread = false; v2CapsTold = false; v2Pending = [:]; v2Accepted = [:]; v2Failed = [:]; v2ChosenTimers.values.forEach { $0.cancel() }; v2ChosenTimers = [:]; v2Chosen = [:]; v2OwnWords = [:]; ownReviews = [:]; v2ClientIds = [:]; v2Choices = [:]; v2ReadSent = [:]; v2ReadApplied = [:]
        UserDefaults.standard.removeObject(forKey: "v2ReadSent"); UserDefaults.standard.removeObject(forKey: "v2ClientIds")
        keptCommands = []; KeptCommands.wipe(besideOutbox: outboxDirectory); HeldAnswer.all = [:]
        HeldAccept.all = [:]; acceptTimers.values.forEach { $0.cancel() }; acceptTimers = [:]; walkFrom = nil
        UserDefaults.standard.removeObject(forKey: "chatOutbox")
        ticketPins = []; hiddenHere = HiddenWorkspaces(); needsRead = NeedsRead(); ticketFilter = TicketFilter(); readAllTimer?.cancel(); readAllTimer = nil; readAllUndo = nil; readAllWaiting = [:]
        reads.clear(); blobCache.empty(); BlobDiskCache.delete(blobDirectory); verifiedCardFiles = [:]
        archive = ArchiveStore(); UserDefaults.standard.removeObject(forKey: ArchiveStore.defaultsKey)
        UserDefaults.standard.removeObject(forKey: HiddenQuestions.defaultsKey); NotificationCenter.default.post(name: .orchPhoneReset, object: nil)
        held = [:]; notValid = [:]; needsUpdate = [:]; verdicts.clear(); credentials = nil; invite = nil; inviteState = .none; incomingInvite = nil; inviteNeedsReplacement = false; workspaces = []; spaceChats = []; UserDefaults.standard.removeObject(forKey: "spaceChats"); questions = []; questionLog = [:]; path = []; messages = []; updates = []; answers = [:]; answerSentAt = [:]; answeredElsewhere = []; answeredElsewhereAt = [:]; takenBackRefused = []; hasLoaded = false
        pairedWorkspaces = []; lastUpdated = nil; message = nil; transportDown = false; tab = .chats; phase = .onboarding
        forgetWaiting()
    }

    /// What waited or was asked under the old pairing: Inbox actions in their undo window (they were still sent when it
    /// ended, and showed again over the next pairing's Inbox), "asked a moment ago" (the next pairing did not ask a
    /// ticket for its page, a workspace for its Inbox, or let an Add be tried), a tap's Try again, which ticket was
    /// open last, and the person's own names for the workspaces.
    private func forgetWaiting() {
        for t in inboxTimers.values { t.cancel() }
        inboxTimers = [:]; inboxPending = []; inboxLoadAsked = [:]
        ticketLoads = [:]; fileFetches = []; ticketLoadAsked = [:]; ticketLoadCut = [:]; teamAsked = [:]; teamAddClientIds = [:]; tapProblem = nil; ticketFind = nil
        UserDefaults.standard.removeObject(forKey: Self.shareLastOpenKey)
        UserDefaults.standard.removeObject(forKey: NewTopicRules.lastWorkspaceKey)
        WorkspaceAlias.clear()
    }

    /// A plain line under the list for a failed v2 send (ORCH-2600), announced like every other error.
    func showProblem(_ text: String) { message = text; errorTick += 1; announcement = text }
    func showAnnouncement(_ text: String) { noticeTick += 1; announcement = text }
    func setSettings(_ st: PhoneSettings) { settingsLine.read(st) }

    private func handle(_ error: Error) {
        if Self.isOffline(error) { transportDown = true }
        if case RelayError.unauthorized = error {
            if credentials == nil && phase == .onboarding { return }   // already signed out by an earlier 401: keep its message
            let lost = SignOutWording.notSent(outbox.items)   // the reset wipes them: say so instead of losing them silently
            credentialStore.delete(); PhoneKey.delete(); trust.clear(); if !useMock { TrustStore.savePhoneId(nil) }; reset()
            message = SignOutWording.revoked(notSent: lost)
        }
        else if Self.isNoConnection(error) { message = "Can't reach the server. Check your connection, then try again." }
        else if error is RelayError { message = error.localizedDescription }
        else { message = "Something went wrong. Try again in a moment." }
        errorTick += 1; announcement = message
    }

    #if DEBUG
    /// Picture hook (PushWordsUITests, ORCH-5809): the Simulator starts no notification extension for a test push, so
    /// the app runs the extension's own check (PushCheck) on the payload and shows the result as a notification.
    private static func showPush(_ raw: String) {
        guard let info = (try? JSONSerialization.jsonObject(with: Data(raw.utf8))) as? [String: Any],
              let alert = (info["aps"] as? [String: Any])?["alert"] as? [String: String] else { return }
        let store = TrustStore.appKeychain
        let shown = PushCheck.decide(info, title: alert["title"] ?? "", body: alert["body"] ?? "", me: TrustStore.phoneId(),
                                     accepted: store.accepted(), names: store.names(),
                                     nowMs: Int64(Date().timeIntervalSince1970 * 1000))
        let content = UNMutableNotificationContent()
        content.title = shown.title
        content.body = shown.body
        Task {
            // Shown once the test has left the app: a banner over the open app would be gone before the picture.
            for await _ in NotificationCenter.default.notifications(named: UIApplication.didEnterBackgroundNotification)
                .map({ _ in () }) {
                let trigger = UNTimeIntervalNotificationTrigger(timeInterval: 2, repeats: false)
                try? await UNUserNotificationCenter.current().add(
                    UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: trigger))
                break
            }
        }
    }
    #endif

    /// Test and screenshot hook: `-seedPaired YES` skips onboarding against the mock.
    func seedIfRequested() async {
        let d = UserDefaults.standard
        path = []   // a cold start always lands on the Chats list; only a push or `-open` below opens something
        if d.bool(forKey: "resetState") { credentialStore.delete(); PhoneKey.delete(); trust.clear(); if !useMock { TrustStore.savePhoneId(nil) }; reset() }
        #if DEBUG
        // Signed-push check in the Simulator (scripts/signed-push-check.sh, ORCH-1296): the notification extension reads
        // the accepted key and the phone id from the shared keychain, also when the app runs on the mock relay.
        if let t = d.string(forKey: "seedPushTrust"), let i = t.firstIndex(of: ":") {
            TrustStore.appKeychain.accept(String(t[..<i]), key: String(t[t.index(after: i)...]), name: "Pilatus Workspace")
            TrustStore.savePhoneId(d.string(forKey: "seedPushPhone"))
        }
        if let raw = ProcessInfo.processInfo.environment["ORCH_SHOW_PUSH"] { Self.showPush(raw) }
        #endif
        if d.bool(forKey: "seedPaired"), credentials == nil, useMock {
            openSampleInvite(); await connect(phoneName: "Severin's iPhone"); await finishSetup(allowNotifications: false)
        }
        if d.bool(forKey: "seedInvite"), phase == .onboarding { openSampleInvite() }
        if d.bool(forKey: "seedNotify"), phase == .onboarding, useMock { openSampleInvite(); await connect(phoneName: "Severin's iPhone") }
        if let t = d.string(forKey: "startTab"), phase == .ready {
            tab = t == "settings" ? .settings : .chats
        }
        if phase == .ready, let id = d.string(forKey: "openQuestion") { openQuestion(messageId: id) }  // stands in for a push tap in the Simulator
        if phase == .ready, let ws = d.string(forKey: "openTextPush") { openMessages(workspaceId: ws) }  // stands in for a text push tap
        if phase == .ready { await refresh() }
        if phase == .ready, let ws = d.string(forKey: "openChat") {   // chat screens in the Simulator: -openChat ws_… [-openTicket t_…]
            path = [.workspace(ws)]
            if let t = d.string(forKey: "openTicket") { path.append(.ticket(workspace: ws, ticket: t)) }
            if d.bool(forKey: "openInfo") { path.append(.info(workspace: ws, ticket: d.string(forKey: "openTicket"))) }
        }
        if d.bool(forKey: "openNewChat"), phase == .ready { path = [.newChat] }
        #if DEBUG
        // `-open general:<ws>` | `topic:<ws>:<ticket>` | `workspace:<ws>` | `settings:chats` | `archived` (ignored until the archive exists)
        if phase == .ready, let target = d.string(forKey: "open") {
            let p = target.split(separator: ":", omittingEmptySubsequences: false).map(String.init)
            switch p.first {
            case "general" where p.count == 2: path = [.workspace(p[1]), .general(p[1])]
            case "topic" where p.count == 3: path = [.workspace(p[1]), .ticket(workspace: p[1], ticket: p[2])]
            case "group" where p.count == 3: path = [.group(host: p[1], id: p[2])]   // `group:<host>:<id>`: UI tests skip the list swipes
            case "workspace" where p.count == 2: path = [.workspace(p[1])]
            case "settings": tab = .settings
            default: break
            }
        }
        #endif
        #if DEBUG
        if phase == .ready, d.bool(forKey: "demoAnswerPush") { await AnswerDemo.post(to: self) }
        #endif
        if phase == .ready { if !useMock { await PushPermission.registerIfAuthorized() } }
    }
}

#if canImport(UIKit)
/// The iOS background task that keeps the process alive until the snapshot and the outbox index have been written.
@MainActor final class BackgroundTaskHolder {
    var id = UIBackgroundTaskIdentifier.invalid
    func end() { if id != .invalid { UIApplication.shared.endBackgroundTask(id); id = .invalid } }
}
#endif

/// Raw picture and file bytes kept in memory (ORCH-4235): at most `limit` bytes (the least used go first), emptied on a
/// memory warning. Before, every picture seen stayed in memory until the app was killed.
final class BlobBytes: @unchecked Sendable {
    private let cache = NSCache<NSString, NSData>()
    var limit: Int { cache.totalCostLimit }
    init(limit: Int) { cache.totalCostLimit = limit }
    func get(_ id: String) -> Data? { cache.object(forKey: id as NSString) as Data? }
    func put(_ d: Data, _ id: String) { cache.setObject(d as NSData, forKey: id as NSString, cost: d.count) }
    func empty() { cache.removeAllObjects() }
}
