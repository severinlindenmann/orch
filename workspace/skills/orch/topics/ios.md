# iOS builds

**iOS builds**

When `orch config get workspace.ios_builds` says `ci`, never start an iOS Simulator or an Xcode build
(`xcodebuild`, `xcrun simctl boot`, the Simulator app) on this computer, also not through a script: it overloads
the computer the other helpers work on. Push your branch and let the project's CI workflow build and test the
app, then read its result; for how a screen looks, read the code and the screenshots that exist. orch refuses such
a command and names the workflow. Only the person changes the setting.
