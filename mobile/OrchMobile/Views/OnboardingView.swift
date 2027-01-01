import SwiftUI
import UIKit

struct OnboardingView: View {
    @Environment(AppModel.self) private var model
    @State private var finishing = false
    @State private var address = ""

    @Environment(\.dynamicTypeSize) private var dynamicType  // re-evaluate fonts when text size changes (no view-identity reset)
    var body: some View {
        let _ = dynamicType
        GeometryReader { geometry in
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    OrbitMark().frame(width: 42, height: 42)
                    if model.phase == .notifyStep {
                        ScreenHeading(title: "You're connected.", subtitle: model.pairedWorkspaces.count == 1 ? "1 workspace is ready." : "\(model.pairedWorkspaces.count) workspaces are ready.")
                            .padding(.top, 28)
                        notificationStep
                    } else {
                        ScreenHeading(title: "Let's get connected.", subtitle: "Sign in with your relay account.").padding(.top, 28)
                        signInStep
                    }
                    ModelMessage()
                }.padding(.horizontal, 25).padding(.vertical, 24)
                    .frame(minHeight: geometry.size.height, alignment: .center)
            }
        }
    }

    private var signInStep: some View {
        VStack(spacing: 10) {
            Text("Relay address").themeFont(15, .semibold).frame(maxWidth: .infinity, alignment: .leading).accessibilityHidden(true)
            TextField("relay.example.com", text: $address)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .keyboardType(.URL).textContentType(.URL).submitLabel(.go).onSubmit { signIn() }.padding(14).frame(minHeight: 48)
                .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).stroke(Theme.borderStrong))
                .accessibilityLabel("Relay address").accessibilityIdentifier("signin-address")
            Button("Sign in") { signIn() }.buttonStyle(PrimaryButtonStyle()).accessibilityIdentifier("signin-button")
                .disabled(model.signingIn || address.trimmingCharacters(in: .whitespaces).isEmpty)
            if model.signingIn { ProgressView() }
            Text("No account yet? Ask your relay admin to add you.").themeFont(13).foregroundStyle(Theme.muted)
                .frame(maxWidth: .infinity, alignment: .leading).padding(.top, 4)
            #if DEBUG
            if model.mock != nil {
                Button { address = AppModel.demoAddress; signIn() } label: { Text("Try a demo").frame(maxWidth: .infinity, minHeight: 44).contentShape(Rectangle()) }
                    .buttonStyle(WideButtonStyle(color: Theme.muted)).themeFont(15)
                    .accessibilityIdentifier("try-demo")
            }
            #endif
        }
    }

    private func signIn() {
        Task { await model.signIn(address: address, phoneName: UIDevice.current.name) }
    }

    private var notificationStep: some View {
        VStack(spacing: 18) {
            VStack(alignment: .leading, spacing: 12) {
                Image(systemName: "bell").foregroundStyle(Theme.brand)
                Text("Get told when something needs you").themeFont(17, .semibold)
                Text("Questions and finished work, straight to your phone.")
                    .themeFont(13).foregroundStyle(Theme.muted)

            }.orchCard()
            Button("Allow notifications") { finish(true) }.buttonStyle(PrimaryButtonStyle())
            Button { finish(false) } label: { Text("Not now") }.buttonStyle(WideButtonStyle(color: Theme.muted)).themeFont(15)
            if finishing { ProgressView() }
        }.disabled(finishing)
    }

    private func finish(_ allowed: Bool) {
        finishing = true
        Task { await model.finishSetup(allowNotifications: allowed); finishing = false }
    }
}
