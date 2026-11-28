# Dependency and source security review (local candidate)

Reviewed with `npm audit --json`, `npm ls`, `uv pip list`, and `uvx --from pip-audit pip-audit --path .venv/lib/python3.12/site-packages` on 2026-11-27. The Python audit reported **no known vulnerabilities** in this local uv environment; it is a point-in-time database check, not a guarantee about future releases.

## Twelve npm audit findings

Expo SDK is 56.0.24. npm currently proposes `expo@52.0.49` as the automatic fix for these chains, which would downgrade the SDK and native dependencies. That is not a compatible patch for this release candidate. Do not run `npm audit fix --force`; recheck Expo's supported SDK 56 patches and retest native audio/Apple auth before changing the lockfile.

| Package in audit | Installed | Severity | Path and scope | Decision |
| --- | --- | --- | --- | --- |
| `@expo/cli` | 56.1.27 | High | Expo CLI used in development, Metro, export and prebuild; collects several findings below. | Build-chain exposure; no compatible npm-proposed fix. |
| `@expo/config` | 56.0.15 | Moderate | Expo config/build path via `glob`. | Build-chain exposure; monitor Expo patch. |
| `@expo/config-plugins` | 56.0.17 | Moderate | Native config/prebuild via `glob`. | Build-chain exposure; monitor Expo patch. |
| `@expo/fingerprint` | 0.19.10 | Moderate | Build fingerprinting via `glob`/`minimatch`. | Build-chain exposure; monitor compatible patch. |
| `@expo/inline-modules` | 0.0.16 | Moderate | CLI native module handling via config plugins. | Build-chain exposure; monitor Expo patch. |
| `@expo/local-build-cache-provider` | 56.0.12 | Moderate | Local build cache/config. | Build-chain exposure; monitor Expo patch. |
| `@expo/metro-config` | 56.0.20 | Moderate | Metro bundler config via `glob`. | Build-chain exposure; monitor Expo patch. |
| `@expo/prebuild-config` | 56.0.24 | Moderate | Native prebuild config via config plugins. | Build-chain exposure; monitor Expo patch. |
| `expo` | 56.0.24 | High | Parent package, high score inherited from CLI/config chains. Expo runtime is also in app, but the reported paths are primarily tooling. | Do not downgrade SDK; recheck at release. |
| `glob` | 13.0.7 | Moderate | CLI/config/fingerprint/Metro; cancellation bypass or traversal. | Build-time filesystem input exposure; only build trusted source. |
| `minimatch` | 10.2.6 | Moderate | `glob` and fingerprint; crafted pattern denial of service. Other installed versions are not the cited range. | Build-time pattern exposure; no untested major override. |
| `zod` | 3.25.76 under CLI | High | CLI validation can exhaust memory on oversized constrained collections. The separate ESLint `zod@4.6.7` is outside the cited range. | Build-time input exposure; monitor CLI patch. |

These are twelve **package rows**, not twelve independent exploitable runtime flaws. This assessment assumes the distributed iOS binary does not bundle Expo CLI/prebuild tooling; confirm from the production IPA dependency and privacy-manifest inspection. Do not use untrusted Expo config/plugins in the build. Re-run audit before TestFlight and document any changed findings.

## Other review points

- `recognize` and `delete-account` use JWT verification and server-only keys. The deletion RPC is service-role-only. The new RLS guard, insert trigger and Auth FK prevent stale deleted accounts from recreating history, including an insert racing with deletion. Confirm these on a staging database; no live SQL has been run.
- No AudD, Apple private key, Supabase service-role key, or raw audio is in the Python wheel/sdist or mobile source. Python package artifacts contain only `shalinx/`, metadata, README and `pyproject.toml`.
- iPhone session/pending history uses SecureStore, Linux uses Secret Service or a private fallback file, while Linux SQLite history is unencrypted. Remote history and quota metadata are account-linked before deletion. Public policy must disclose these limits.
- Source-level `PrivacyInfo.xcprivacy` files were observed in React Native dependencies. The generated **production app** and every SDK must still be inspected for Apple's privacy manifests and required-reason API declarations. Development export alone does not verify the final binary.
- Auth signup availability, bot/rate-limit settings, hosted logs/backups and Storage ownership are administrator checks. The deletion endpoint bounds JSON bodies to 8 KiB and uses short Apple network timeouts. The existing recognition endpoint retains its audio-size and quota checks; no client-supplied privileged keys are accepted.
