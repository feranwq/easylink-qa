# EasyLink iOS simulator E2E handoff

**Status: blocked on a simulator build.** No iOS test ran in this public repository. The App Store and TestFlight builds target physical iOS devices; they are not inputs to `simctl install`. See [Apple's Simulator and device build guidance](https://developer.apple.com/documentation/xcode/running-your-app-on-simulated-or-physical-devices).

## Artifact contract

The app owner should build `EasyLink.app` for **iOS Simulator** from an agreed source revision and, if using an existing native UI suite, keep the simulator test runner and matching `.xctestrun` together with it. Use `build-for-testing` for that path. Package the products with their bundle layout intact. Record the source revision, Xcode version, runtime, bundle ID, artifact SHA-256, and the relevant simulator architecture. The Mach-O platform must be **iOS Simulator**, not just `arm64`; check it with `xcrun vtool -show-build` before installation. No device profiles, distribution certificates, production keys or real records are needed for the simulator build.

Do not give a public job private-repository credentials or an unreleased app. Until an input is explicitly cleared for a public runner, use a private Mac job with a pinned copy of the public test harness. Public QA can link to or summarize approved, sanitized evidence separately. Do not copy the build, test results archive or diagnostics into this repository.

## Minimum real run

1. Start the published service bound to loopback and provision two synthetic accounts with distinct fixtures. Confirm the simulator can reach that service without a public port. Use an ephemeral iPhone simulator; add an iPad lane once the core case passes.
2. Install and launch the actual simulator bundle with `simctl`. Configure the first temporary account and test actual UI or supported app entry points. If prebuilt UI tests are supplied, invoke the matched `.xctestrun` with `xcodebuild test-without-building` on the chosen simulator.
3. Seed random UTF-8 text at the service, download it from the app, and assert exact preview text. Write a different random value through the client, then independently GET the value from the service. Assert the second account's fixture stays unchanged. Keep app results separate from runner setup, service probes and tool self-tests.
4. Report only the run link (if accessible to intended readers), source and test revisions, simulator model/runtime, and pass/fail counts. Do not print keys, raw logs, or test archives. Missing or incompatible input means **blocked**, never a passed end-to-end test.
