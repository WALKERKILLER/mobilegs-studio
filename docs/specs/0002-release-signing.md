# GitHub Actions release signing and publication

Artifact-Version: 1
Status: Implemented

## Intent

A maintainer can sign a phone build once and promote the tested binaries. Maintainers select the channel explicitly.

## Contract

A read-only job on `dev` prepares four independently installable APKs (arm64-v8a, armeabi-v7a, x86_64 and universal), console and services for one commit. A manual draft operation signs all four APKs in the branch-restricted `mobile-release` environment, checks the pinned certificate and freezes all six payloads with their checksums. A maintainer may publish that draft as a prerelease. A stable release requires a published RC whose commit has reached `main` and whose packaged sources match `main`. Stable promotion copies the original files. A conflicting tag, unexpected asset, incomplete upload or different signing identity blocks publication. PR jobs have no signing inputs.

## Plan

The [dispatch workflow](../../.github/workflows/release.yml) separates the read-only builder, the environment-scoped signing job and the release writer. The [release checks](../../scripts/release.py) also run locally for maintainers.

## Verification

Build on a clean checkout, verify package identity and version, check the native libraries in each APK against its filename, compare every APK certificate to the pin, install on Android and install a higher version over it. Download the draft and match its bytes. Exercise a mismatched tag, signer, checksum and stable candidate before enabling privileged jobs.

## Evidence

The [release tests](../../tests/test_release.py) cover ABI contents, version ordering, hash conflicts, immutable tags, interrupted uploads and promotion eligibility. The [dispatch workflow](../../.github/workflows/release.yml) verifies the signing identity on every APK before upload.
