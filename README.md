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

## Android and 2.0 boundaries

The Android integrity job verifies the published [v1.0.25 APK](https://github.com/feranwq/easylink-releases/releases/tag/v1.0.25) against its pinned SHA-256, APK signature, package/version, launcher, and x86_64 native ABI. It deliberately does not run a device. `bash qa/android_release_smoke.sh startup` is a separately gated installation/launcher check for a GitHub-hosted runner with pre-provisioned KVM, emulator and Android 35 AOSP x86_64 image. The workflow does not enable this option or accept SDK licenses. Startup is not a Google Play or 2.0 result. Actual Android-to-service E2E needs an authorized, immutable test APK and device test that performs a real app operation against the isolated service. Ordinary and Google Play builds require separate clean emulators. Do not upload an unpublished APK, app bundle, signing file, screenshot, or client logs to public Actions. Keep private 2.0 branch, simulator/device artifacts, and product debugging in the private repositories unless their owner specifically designates these inputs as public.

## Safety boundaries

- Use standard GitHub-hosted runners, never the owner's personal machine or a runner with release credentials.
- Only run explicitly pinned, public software and generated fixtures. No production connections, third-party credentials, Actions secrets, or personal clipboard data.
- Do not add publishing or deployment permissions, release triggers, external notifications, or public artifact uploads to QA.

