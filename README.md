# easylink-qa
Public QA plans and test evidence for EasyLink

This independent repository checks **published EasyLink test inputs** on GitHub-hosted runners. It is not a release pipeline. It does not check out any private repository, deploy anything, or create releases.

## Run the public service smoke

In GitHub, open **Actions → EasyLink public QA → Run workflow**. The manual workflow has two independent Ubuntu 24.04 jobs: published service smoke, and published Android APK integrity.

For a disposable local Docker environment on Linux/amd64:

```bash
python3 -B -m unittest discover -s tests -v
bash qa/service_smoke.sh
```

The probe runs beside the published [standalone 2026.12.11 service image](https://hub.docker.com/r/wqferan/easylink-server/tags?name=selfhost-2026.12.11), pinned to its verified registry digest. Docker places both processes on an isolated loopback with no host ports. The job exercises the actual HTTP service: locally generated accounts and API keys, refusal of unauthenticated and Basic-only client access, independent UTF-8 clipboards, file transfer with a checksum, refusal of a cross-account download, and data persistence across a container restart. The job creates a fresh volume and removes it when finished. It reports fixed status messages, not raw service bodies, credentials, or container logs.

The self-tests check the probe against a simulated HTTP service; they are not evidence that the released image passed. The service lane does not run the 2.0 source branch, real push delivery or client UI, or the production Compose/Nginx TLS topology.

## Public client E2E workflows

These workflows use **published v1.0.25 clients**, not private development builds. A change to the relevant job or probe on `qa/public-client-e2e` starts that job. The separate manual **EasyLink public QA** workflow above still runs a service smoke and an APK integrity check only. To inspect evidence, open **Actions**, select the desired workflow and commit, then check that its client steps actually ran. A queued job, successful checksum, successful launch or harness unit test alone is not an E2E pass.

### Published macOS desktop E2E QA

The Mac jobs select the native [Apple Silicon and Intel disk images](https://github.com/feranwq/easylink-releases/releases/tag/v1.0.25) by runner architecture, verify each download's pinned digest, code signature and Gatekeeper assessment, then launch the actual app in a temporary profile on a GitHub-hosted Mac. No UI automation permissions, debug-control endpoint, account on the live service or personal clipboard are needed.

- The server is the published .NET binary from the same three verified application layers of the pinned image. Its x64 assemblies run under the pinned **macOS x64** ASP.NET runtime with the matching SQLite native package. Apple Silicon requires translation already provisioned on the runner. No Linux native libraries, runtime patching or license acceptance. This is not a Docker runtime test on macOS.
- The app and service run with outbound IP connections restricted to the loopback service. Two synthetic accounts get different keys. The test provisions the app settings directly, not through a login UI.
- A new UTF-8 value sent to the service must appear in the native pasteboard via `pbpaste`. A different fresh marker written **only** through `pbcopy` must appear in a separate authenticated service GET. The control account must remain unchanged after each direction.

### Published Android E2E QA

A new AOSP 35 x86_64 emulator runs the public [Android release APK](https://github.com/feranwq/easylink-releases/releases/tag/v1.0.25) after digest and APK signature verification. The emulator and server are in separate loopback-only Linux networks connected by a private socket. Installation requires KVM and a runner with the required SDK license already provisioned; the job supplies no license responses.

1. Configure the app through its visible account form. Copy a random text fixture in a stock Android editor and remove the fixture from the submitted form. Tap **Upload Clipboard** and verify the independent server response.
2. Seed a different UTF-8 value remotely. Tap **Download Clipboard** and require the exact text in the app preview.
3. Put an unrelated synthetic file in the emulator's Downloads. Share a read-only MediaStore URI to the app's public Android share target. Check the file name, size and SHA-256 through the service, a 404 for the other account, and the other account's original text.

Each client job owns **its own** isolated service. They do not prove direct Mac-to-Android transfer, a real-device or Google Play install, a 1.x upgrade/rollback, desktop hotkeys or tray behavior, Windows/iOS support, or 2.0 acceptance. Do not release, merge, or promote any product based on these jobs alone.

## Safety boundaries

- Use standard GitHub-hosted runners, never the owner's personal machine or a runner with release credentials.
- Only run explicitly pinned, public software and generated fixtures. No production connections, third-party credentials, Actions secrets, or personal clipboard data.
- Do not add publishing or deployment permissions, release triggers, external notifications, or public artifact uploads to QA.

