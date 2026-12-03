# Public project repository index

This index links curated public guides and source repositories for the project portfolio. It is a map, not a copy of the private project evidence. Device reports, personal chat logs, credentials, keys, local network identifiers, firmware/ROM images, and large third-party source archives stay outside the public repositories.

Routine publication and improvement follow [the shared project publishing policy](docs/PROJECT-PUBLISHING-POLICY.md).

| Project | Public repository | State | Scope |
|---|---|---|---|
| Persona / Independent AI | https://github.com/75tgfmsfdg-art/Persona-Independent-AI | Source published | Local-first assistant source, setup, and security notes. |
| Persona Galaxy companion | https://github.com/75tgfmsfdg-art/Persona-Galaxy-Companion | App source published | Android client source; requires owner-configured Persona endpoint and signing. |
| Galaxy S7 research | https://github.com/75tgfmsfdg-art/Galaxy-S7-SM-G930V-Research | In progress | Compatibility research; no verified ROM/flash route. |
| Redmi Note 14 recovery | https://github.com/75tgfmsfdg-art/Redmi-Note-14-Recovery-Research | In progress | Safe recovery decision workflow; no confirmed end-to-end repair. |
| OpenWrt R6080 | https://github.com/75tgfmsfdg-art/OpenWRT-RouterR6080 | Existing repo updated | Router documentation and generic remote administration guidance. |
| Home lab hardware | https://github.com/75tgfmsfdg-art/Home-Lab-Hardware-Expansion | Guide published | Linksys audit, Bluetooth, and encrypted storage workflows. |
| Windows maintenance | https://github.com/75tgfmsfdg-art/ARMADILLO-Windows-Maintenance | Read-only tools published | Portable inventory and integrity-check tools. |
| AARDVARK node | https://github.com/75tgfmsfdg-art/AARDVARK-Assistant-Node | Planning guide | Cross-platform second-PC node setup; target audit remains private. |
| MacBook T2 recovery | https://github.com/75tgfmsfdg-art/MacBook-T2-Recovery-Guide | Paused | macOS-hosted signature validation and createinstallmedia process. |
| iPhone app development | https://github.com/75tgfmsfdg-art/iPhone-Owner-Controlled-Development | Parked | Owner-controlled PWA/native app options; no personal data. |
| Trickle Income Creator | https://github.com/75tgfmsfdg-art/Trickle-Income-Creator | Parked | Intake and responsible product evaluation only. |
| ProtonVPN WireGuard downloader | https://github.com/75tgfmsfdg-art/ProtonVPN-WireGuard-configuration | Existing repo; not copied | Review before reuse: public archive includes WireGuard private-key fields and automation; confirm whether keys are shared downloadable profiles or account-bound credentials. |
| macOS ISO/DMG builder | https://github.com/75tgfmsfdg-art/macos-iso-and-dmg-builder.sonoma | Existing repo; not copied | Separate existing build workflow; review its current support and license before use. |

## Reproduction rules

1. Start from the repository README and TODO.
2. Follow platform-specific official docs and confirm current support before commands.
3. Keep all secrets and raw device reports local; use placeholders in examples.
4. Validate package provenance and exact hardware/software compatibility.
5. Make a local backup and document a rollback route before device or firmware writes.
6. Do not run downloaded scripts or let a model response issue arbitrary shell/ADB/Fastboot commands.
7. Treat completion claims as project-specific: the two phone recovery research projects, MacBook workflow, and AARDVARK deployment are not end-to-end verified.

Original project documentation is MIT licensed where stated in each repository. Existing repositories retain their own licenses and content; their inclusion in this index is not an endorsement.
