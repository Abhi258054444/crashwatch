# CrashWatch

CrashWatch opens a daily Firebase Crashlytics report in your browser, for your Android and iOS apps. Claude explains each crash from your code. It runs on your own Mac, with your own accounts.

## You need

- A Mac with Python 3.9 or newer (`xcode-select --install`)
- [Claude Code](https://claude.com/claude-code), signed in
- A Google account that can see your apps in Crashlytics

## Install

```bash
curl -fsSL https://github.com/Abhi258054444/crashwatch/archive/refs/heads/main.tar.gz | tar -xzO crashwatch-main/get.sh | bash
```

This runs a script from the internet. You can [read it first](get.sh). At the end it checks your setup and shows what is still missing.

Then, on the page that opens (http://127.0.0.1:4790/):

1. Click **Set up everything**. It installs Google Cloud CLI if your Mac has none (about 80 MB to download, 470 MB on the disk, only in CrashWatch's own folder), opens the Google sign-in, makes a Google project for CrashWatch if you have none, and turns on the Firebase Crashlytics API in it.
2. Sign in to Google in the browser tab that opens. Use the account that can see your apps in Crashlytics.
3. **Add an app** opens. Choose the app's project folder, check the details and save. No project on this Mac? Click **Add an app without its code**: you get the numbers and the crash list, and can add the folder later with **Add code folder** in Setup.

If your account may not create a Google project, choose one from the list. If you have none, create a project at https://console.cloud.google.com/projectcreate, enable **Firebase Crashlytics API** in it, and paste its Project ID.

## Commands

| Command | Does |
|---|---|
| `crashwatch` | Opens the page |
| `crashwatch doctor` | Checks your setup and shows how to fix each problem |
| `crashwatch update` | Installs the newest version and keeps your saved data |
| `crashwatch uninstall` | Removes CrashWatch, and asks before it deletes your saved data. Your Google sign-in stays; `gcloud auth revoke` removes it, if you use gcloud yourself |

If your terminal does not know `crashwatch`, run the line that the install printed. Add that line to `~/.zshrc` to keep it.

## Doctor

```
Daily report
  ✅ CrashWatch is running.
  ✅ Google Cloud CLI is installed.
  ❌ Not signed in to Google.
     Fix: open http://127.0.0.1:4790/ and click Set up everything in Setup
```

The doctor changes nothing. It shows your app and branch names, but no email addresses, keys or crash data, so you can send its answer to someone who helps you.

## Daily report and status message

The report opens the first time you use your Mac each day, after 6 AM.

The Dashboard also writes an **App Crash Status** message from the last 7 days. The menu beside **Copy message** changes the period for that day. Edit it if needed and click **Copy message**. Copied crashes count as old from the next day.

## Solve crashes (optional)

**Solve** lets Claude find the cause of a crash, fix it and test the fix. It needs [yok](https://github.com/vertexcover-io/yok), a separate free tool. Install yok and its Claude plugin (its README shows both), run `yok init` in the app's project folder, then run `crashwatch doctor`.

The steps of Solve are in `crashwatch/workflows/crash-solve.yaml`, and their instructions are skills in `crashwatch/workflows/skills`. Update CrashWatch only when no Solve is running.

Open a crash and click **Solve this crash**. To solve up to 5 crashes at once, click **View crashes** in the **App Crash Status** table, tick them and click **Solve**. It then works by itself:

1. **Find the cause.** If the cause is not clear, no code is changed, and you get log lines to add.
2. **Fix it**, and **review** the fix (up to 2 rounds). A fix may only stop the crash.
3. **QA** on an emulator, with a video: first the old app, then the fixed app (up to 3 rounds). A fix that still fails is taken out. QA is skipped when the fix only adds a small null, empty or index check and the feature still works.
4. **Report.** The page shows the result and the branch. Make your build from that branch and test it.

Good to know:

- A run uses your Claude plan. One run works at a time, and **Stop** ends it.
- The branch has a name such as `crash-fix-home-fragment`. It has its own folder in `.worktrees` and **is pushed to your git host**. Your own open changes are not part of it. No pull request is made.
- A run can push only its own branch, never your main branch. A git hook in `~/.crashwatch-solve/hooks` refuses the rest. Git can be told to skip hooks. The run is told not to, but to be fully safe, also block direct pushes to your main branch at your git host. During a run the project's own git hooks do not run.
- On Android it uses the first emulator that `emulator -list-avds` shows. Without an emulator, a fix that needs QA is reported as "Fixed, not proven".
- "Fixed and proven": the crash was seen before the fix and not after it. "Fixed, QA skipped" and "Fixed, not proven": nobody saw the crash itself, so test these with care.
- Crashes from mod APKs cannot be ticked. Crashes from debug builds can, but only code that is in the main branch can be fixed.

### Is a solved crash really gone?

The **Tracking** page, at the top of every page, follows every crash that Solve fixed. Once a day it looks for the fix in your main branch, finds the first version that has it, and counts the crash in that version and all later ones. Merge the branch as you always do.

- **Merge the fix branch**: the fix was not found in your main branch yet, only on its own. A fix that was copied by hand or squashed with other changes is not found either. Press **Change version** and type the version.
- **Waiting for release**: merged, but fewer than 20 people use a version with the fix.
- **No crash so far**: not enough users to be sure. It shows how many are needed.
- **Gone**: no crash for at least 7 days, with 3 times as many users as it took to see one affected user before, and at least 300.
- **Still happening**: the crash came back in a version with the fix. The Dashboard shows this too.

A crash is followed for 90 days after the release. Test builds, such as `171.0.debug`, never count. If a build was made before the merge but released after it, CrashWatch cannot know that, so correct the version with **Change version**.

## What it reads and sends

- CrashWatch only reads. Only **Solve** changes something: it adds a branch and a folder to the app's project and pushes that branch. Firebase is never changed.
- It reads committed code from the chosen branch (for a new app, the project's own main branch), using its own copy.
- Stack traces, device details and the last 20 recorded steps with their details are sent to Claude, along with the code Claude reads. The details can include text that app users typed. User IDs, device IDs and email addresses are removed first.
- The first 15 crashes are explained automatically. Others have an **Explain this crash** button.
- Your reports and settings stay in `~/Library/Application Support/CrashWatch` on your Mac.
- Reading an iOS project folder has been tested with sample files only.
- Mod APK crashes are found by known signs. A mod that leaves no sign looks like a normal crash.

## Show it to someone for a short time

```bash
cd ~/Library/Application\ Support/CrashWatch/program && python3 -m crashwatch.share 2
```

This makes a temporary internet link, with a password, that closes after 2 hours. Control-C closes it earlier.

- The link is view only. People with the password can see the crash data, the reasons, code lines and the names of the steps before a crash. Step details, user IDs and email addresses are hidden.
- A new link can take about 5 minutes to start working. The Mac must stay awake.
- It needs Cloudflare's tool: `brew install cloudflared`. The data passes through Cloudflare.

## Problems

Run `crashwatch doctor` first. The log is `~/Library/Application Support/CrashWatch/crashwatch.log`.

To work on CrashWatch itself, download this repo and run `./install.sh`. Tests: `ls tests/test_*.py | xargs -P 4 -I{} python3 -m unittest {}`

License: [MIT](LICENSE)
