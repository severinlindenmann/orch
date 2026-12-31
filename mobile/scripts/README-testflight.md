# TestFlight upload (orch mobile)

Scripts: `testflight.sh` (archive + upload + wait + group + notes), `testflight_asc.py` (App Store Connect part),
`tf-next-build.py` (next build number `YYMMDD.HHMMSS` as dotted integers (leading zeros dropped), always above the latest in ASC).

## Prerequisites
- Xcode, `xcodegen`, `uv`.
- An App Store Connect API key `.p8`. It lives outside the repo (default `~/.appstoreconnect/private_keys/AuthKey_<KEYID>.p8`).
  Never commit or paste the key. The key id, issuer id, app id and team id are not secret; the defaults in the scripts
  are the orch ones and can be overridden by env: `ASC_KEY_PATH`, `ASC_KEY_ID`, `ASC_ISSUER_ID`, `ASC_APP_ID`,
  `ASC_TEAM_ID`, `ASC_BETA_GROUP` (default `Owner`).
- Python deps (`pyjwt`, `cryptography`) come from `uv run`, nothing to install. `testflight.sh` and the CI job take the
  fixed versions in `testflight-requirements.txt` (ORCH-5168).

## Steps
1. Write the "What to test" text to a file, e.g. `notes.txt` (plain text, a few lines).
2. Run `mobile/scripts/testflight.sh <git-sha> notes.txt`.
   - The sha must exist in the repo at `ORCH_REPO` (default `~/orch-dev/orch`, not necessarily the clone you run from).
   - It checks out `<git-sha>` in a separate detached worktree (`TF_WORKTREE`, default `<repo>/../.worktrees/tf`), picks the
     next build number, archives the `OrchMobile` scheme and exports with `destination: upload` (this uploads to ASC).
   - Set `TF_HEAVY` to a wrapper (for example a job limiter) if the machine needs one.
3. `testflight_asc.py` then waits (one deadline, `ASC_WAIT_SECONDS`, default 30 min) until the build is `VALID` and its
   beta detail is past `PROCESSING`, adds it to the beta group `Owner` (a 404/409 right after `VALID` means Apple is not
   done yet and is retried, ORCH-3624) and sets "What to test". It exits non-zero with the next step if the build turns
   `FAILED`/`INVALID`/`MISSING_EXPORT_COMPLIANCE` or is not ready in time.
4. The build appears in TestFlight for the group; testers get it after Apple's automatic processing.
5. Run the feel check (`feel-check.txt`) on the TestFlight build. The script adds it to "What to test", so it is on the
   phone next to the build. A step that feels wrong: share the smoothness report and put it on a ticket.

Logs of the archive and export are in the work dir printed at the start (`archive.log`, `export.log`).

When Apple has no profile for a part of the app (the app, `OrchNotify`, `OrchShare`), the run stops and names
the App ID. Check it at developer.apple.com > Identifiers: it exists and its capabilities are set up (App Groups:
`group.io.severin.orch` is ticked). Connecting a group needs a person's Apple login.

Re-running only the ASC part (build already uploaded):
`uv run --with pyjwt --with cryptography python mobile/scripts/testflight_asc.py <build-number> notes.txt`

## On CI (the default; ORCH-2951)
Phone builds run on GitHub's Mac, not on the helpers' Mac: `.github/workflows/testflight.yml` runs `testflight.sh` there.
- By hand: `gh workflow run testflight.yml --ref develop -f what_to_test="New: ..."` (empty text: branch and commit).
- On a release tag: push `mobile-v<version>` (e.g. `mobile-v0.3.0`); the tag's commit is built and uploaded.
- The job runs in the environment `testflight`, which holds the secrets `ASC_KEY_P8` (the whole `.p8` file),
  `ASC_KEY_ID`, `ASC_ISSUER_ID`, `ASC_TEAM_ID` (values from the Proton Pass item "orch ASC API key AuthKey_<key id>.p8").
  A missing secret stops the run with its name. See "The key on GitHub" below.
- Xcode gets its Apple build identity through the API key (`-allowProvisioningUpdates`) on the fresh Mac, so the key needs the Admin role in App Store Connect.
- A red run keeps `archive.log` and `export.log` as the artifact `testflight-logs`.

## CI dev certs (ORCH-4121)
Each CI run starts on a fresh Mac with no build identity, so the archive makes Xcode create a new
"Apple Development: Created via API" dev cert. The job notes those dev certs before the build (`tf_certs.py
snapshot`) and at the end revokes the one that is new and in that Mac's keychain (`revoke-new`). They only serve the
CI archive; the upload gets Apple's cloud distribution identity at export.

Every tool that signs with an API key of the team gets the same name, also another workspace's (ORCH-6900), so the
name alone never decides. The serials in `KEEP` in `tf_certs.py` are never revoked. If a run warns that it could not
revoke, or archive.log says the account reached its maximum number of certificates, list the CI-made dev certs, then
revoke only those you know are ours, by serial. The run's log says which it made and could not revoke ("revoking
failed for"); one it calls "left alone" is not ours. A certificate expires one year after it was made:

    uv run --with pyjwt --with cryptography python mobile/scripts/tf_certs.py prune
    uv run --with pyjwt --with cryptography python mobile/scripts/tf_certs.py prune <serial> <serial>

## The key on GitHub (ORCH-5168)
A hand start and a tag take `testflight.yml` from the chosen branch or the tagged commit, so a secret of the whole
repository can be read by a changed copy of the file on any branch. The key therefore lives in the environment
`testflight`, and GitHub gives it only to the refs that environment allows. Set up once, with the admin login
(`R=repos/severinlindenmann/orch`):

1. The environment, open to `develop`, `main` and `mobile-v*` tags only:

       gh api -X PUT $R/environments/testflight --input - <<'J'
       {"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}
       J
       gh api -X POST $R/environments/testflight/deployment-branch-policies -f name=develop -f type=branch
       gh api -X POST $R/environments/testflight/deployment-branch-policies -f name=main -f type=branch
       gh api -X POST $R/environments/testflight/deployment-branch-policies -f name='mobile-v*' -f type=tag

2. The four secrets in the environment: `gh secret set ASC_KEY_P8 --env testflight < AuthKey_<key id>.p8`, and
   `gh secret set <NAME> --env testflight` for `ASC_KEY_ID`, `ASC_ISSUER_ID`, `ASC_TEAM_ID`.
3. Remove the four from the repository secrets (`gh secret delete <NAME>`). While they stay there, any branch still
   reads them: a branch copy of the file only has to drop its `environment:` line.
4. A tag rule (Settings > Rules > Rulesets, target tags `mobile-v*`, restrict creations, updates and deletions, only
   the owner may bypass). Without it anyone who can push puts a `mobile-v` tag on a branch commit and gets the key.

Check: `gh api $R/environments/testflight/deployment-branch-policies` lists the three names, `gh secret list` shows no
`ASC_*`, and `gh workflow run testflight.yml --ref <another branch>` ends at once with "not allowed to deploy".
