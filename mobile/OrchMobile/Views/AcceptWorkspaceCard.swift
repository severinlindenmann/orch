import SwiftUI

/// Accept a workspace once (ORCH-1204, design ORCH-1027 section 5): on top of its chat while its key is not accepted
/// yet or changed, with the fingerprint to compare and one Accept button. Messages wait (never acted on) until then.
/// A red row says when messages were not shown because they were changed on the way; a plain row says when only
/// "Accepted workspaces only" held them back (no envelope, an older orch): nothing was changed there (ORCH-5621).
struct AcceptWorkspaceCard: View {
    @Environment(AppModel.self) private var model
    var workspaceId: String

    private var name: String {
        model.workspaces.first { $0.id == workspaceId }.map { WorkspaceAlias.name(for: $0) } ?? "This workspace"
    }

    /// The red row's words: messages that were refused (a wrong or changed envelope).
    static func changedLine(_ count: Int, name: String) -> String {
        count == 1 ? "1 message from \(name) was not shown: it was changed on the way."
                   : "\(count) messages from \(name) were not shown: they were changed on the way."
    }

    /// The plain row's words: messages only the switch held back (contracts/msgsig.md: "needs an orch update").
    static func needsUpdateLine(_ count: Int, name: String) -> String {
        count == 1 ? "1 message from \(name) was not shown: \(name) needs an orch update."
                   : "\(count) messages from \(name) were not shown: \(name) needs an orch update."
    }

    var body: some View {
        let state = model.senderState(workspaceId)
        let waiting = model.held[workspaceId]?.count ?? 0
        let refused = model.notValid[workspaceId]?.count ?? 0
        let heldBack = model.needsUpdate[workspaceId]?.count ?? 0
        let fingerprint = (state == .notAcceptedYet || state == .changed) ? model.fingerprint(of: workspaceId) : nil
        // Nothing to show adds no view at all: an empty stack is still an empty List row with its insets (gap above General).
        if fingerprint != nil || refused > 0 || heldBack > 0 {
        VStack(spacing: 8) {
            if let fingerprint {
                VStack(alignment: .leading, spacing: 10) {
                    Text(state == .changed ? "\(name) has a new fingerprint" : "Accept \(name)?").themeFont(17)
                    Text(fingerprint).themeFont(15, design: .monospaced).foregroundStyle(Theme.text)
                        .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("accept-fingerprint")
                    Text("Check that it matches the fingerprint \(name) shows on its own Settings page.")
                        .themeFont(13).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    if waiting > 0 {
                        Text(waiting == 1 ? "1 message waits until you accept." : "\(waiting) messages wait until you accept.")
                            .themeFont(13).foregroundStyle(Theme.muted)
                    }
                    Button("Accept") { model.acceptWorkspace(workspaceId, shownFingerprint: fingerprint) }
                        .buttonStyle(WideButtonStyle(color: Theme.brand)).accessibilityIdentifier("accept-workspace")
                }.orchCard().accessibilityElement(children: .contain).accessibilityIdentifier("accept-card-\(workspaceId)")
            }
            if refused > 0 {
                HStack(alignment: .top, spacing: 10) {
                    Circle().fill(Theme.danger).frame(width: 7, height: 7).padding(.top, 6).accessibilityHidden(true)
                    Text(Self.changedLine(refused, name: name))
                        .themeFont(13).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }.padding(.horizontal, 12).padding(.vertical, 10).frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                    .background {
                        RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).fill(Theme.surface)
                        RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).fill(Theme.danger.opacity(0.18))
                    }
                    .accessibilityElement(children: .combine).accessibilityIdentifier("not-valid-\(workspaceId)")
            }
            if heldBack > 0 {
                HStack(alignment: .top, spacing: 10) {
                    Circle().fill(Theme.muted).frame(width: 7, height: 7).padding(.top, 6).accessibilityHidden(true)
                    Text(Self.needsUpdateLine(heldBack, name: name))
                        .themeFont(13).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }.padding(.horizontal, 12).padding(.vertical, 10).frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                    .background(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).fill(Theme.surface))
                    .accessibilityElement(children: .combine).accessibilityIdentifier("needs-update-\(workspaceId)")
            }
        }
        }
    }
}
