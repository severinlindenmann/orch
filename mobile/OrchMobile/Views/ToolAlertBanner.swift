import SwiftUI

/// Tool warnings on top of a workspace (contracts/tool-alert.md, mockup 5b): one row per tool login, connection or key
/// that runs out soon or stopped working, until the workspace says it works again. The phone only tells; the person
/// renews on the computer. Plain text only.
struct ToolAlertBanner: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dynamicTypeSize) private var typeSize
    var workspaceId: String

    static func tint(_ tone: String) -> Color { tone == "warn" ? Theme.warn : Theme.danger }

    /// ORCH-3183: the relay names a workspace that still sends the phones on the old path; its chats here stay old.
    static let outdatedText = "This workspace needs an orch update. Until then its chats here are not up to date."

    var body: some View {
        if model.workspace(workspaceId)?.outdated == true {
            row(Self.outdatedText, tone: "warn", id: "workspace-outdated")
        }
        ForEach(ToolAlertRules.rows(model.messages, workspaceId: workspaceId)) { row in
            self.row(row.text, tone: row.tone, id: "tool-alert-\(row.name)")
        }
    }

    private func row(_ text: String, tone: String, id: String) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Circle().fill(Self.tint(tone)).frame(width: 7, height: 7).padding(.top, 6).accessibilityHidden(true)
            Text(text).themeFont(13).foregroundStyle(Theme.text)
                .lineLimit(typeSize.isAccessibilitySize ? nil : 4).fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
        }.padding(.horizontal, 12).padding(.vertical, 10).frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
            .background {
                RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).fill(Theme.surface)
                RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).fill(Self.tint(tone).opacity(0.18))
            }
            .accessibilityElement(children: .combine).accessibilityIdentifier(id)
    }
}
