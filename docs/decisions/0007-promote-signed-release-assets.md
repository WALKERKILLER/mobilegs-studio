# Promote the tested Android, console and service assets together

## Status

Accepted

Class: process

## Context and Problem Statement

MobileGS distributes an Android client alongside a web console and two Python services. Rebuilding on a different runner can change the binary that device testing covered. Android requires a compatible signing identity for in-place updates.

## Decision Drivers

Keep the tested APK installable over earlier candidates, bind every release to its source commit and let the maintainer try packages before exposing them publicly.

## Considered Options

- Sign a release candidate once and promote its exact assets after the source reaches `main`.
- Build and sign again for each channel.
- Distribute the debug APK from the PR delivery bundle.

## Decision Outcome

The [release policy](../release-policy.md) uses a persistent Android certificate and draft RCs. Public prereleases keep the draft assets. Stable releases copy the tested files after source and integrity checks. CI demo artifacts retain the purpose defined in [0006](0006-fast-and-slow-ci.md).

## Pros and Cons of the Options

Reusing the candidate preserves device-test evidence and the installed package identity. It requires a separate GitHub release record for the stable tag. A rebuild can change bytes after testing. Debug keys simplify development but vary across runners and do not provide a recoverable distribution identity.

## Links

- [YourTJ-Hub candidate preparation](https://github.com/YourTongji/YourTJ-Hub/blob/194b23a0bede4accfeaa0b92892737f6e7c9da1d/.github/workflows/release-rc.yml) and [promotion of original artifacts](https://github.com/YourTongji/YourTJ-Hub/blob/194b23a0bede4accfeaa0b92892737f6e7c9da1d/.github/workflows/release-publish.yml)
- [Android app signing and update identity](https://developer.android.com/studio/publish/app-signing)
