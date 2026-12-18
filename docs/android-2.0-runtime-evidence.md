# Android 2.0 candidate runtime evidence

Run: [50259115898](https://github.com/feranwq/easylink-qa/actions/runs/50259115898), QA commit `89d282598edd7f233b0b2778204c68554162d11d`. Both jobs completed successfully on 2026-12-18. Each used a separate GitHub-hosted Ubuntu 24.04 runner with a clean AOSP 35 x86_64 KVM emulator.

| APK | Workflow job | Bytes | SHA-256 |
| --- | --- | ---: | --- |
| [Standard Debug](https://github.com/feranwq/easylink-releases/releases/download/v2.0.0-qa.1/EasyLink-7034f386-standard-debug.apk) | [155013051859](https://github.com/feranwq/easylink-qa/actions/runs/50259115898/job/155013051859) | 23,525,235 | `97e76d544a088d0d7d4dc4b96415ceff6c6055a13097dd570aea22c2c10556fa` |
| [Play Debug](https://github.com/feranwq/easylink-releases/releases/download/v2.0.0-qa.1/EasyLink-7034f386-play-debug.apk) | [155013052375](https://github.com/feranwq/easylink-qa/actions/runs/50259115898/job/155013052375) | 26,293,989 | `a3fc041fc6de59966e8987851ffef414ade4fa725cc5ef28abf48f9bb98a99f7` |

Each job passed 12/12 separate harness tests, APK digest/signature/package/launcher/ABI checks, actual installation and account setup, OS clipboard text upload with independent service readback, exact UTF-8 download into the app preview, and Android read-only file sharing with byte length and SHA-256 verification on the service. The control account stayed unchanged and its request for the first account's attachment got HTTP 404.

Service: published `wqferan/easylink-server` pinned at `sha256:969e4acd71c1d0c0a04a76db5eb9d8ed59b1cf1f431c6ed1a38f69373dca3d34`, isolated with no published port and two synthetic accounts. This is a **2.0 client → published 1.x-service compatibility** result, not testing a 2.0 server, Google Play distribution, a real device, 1.x installation upgrade/rollback, or release readiness. No private inputs, secrets, production endpoints, or public output artifacts were used.
