# Split CI into a fast verification gate and a slow delivery gate

## Status

Accepted

Class: process

## Context and Problem Statement

One workflow verified every component, built the Android APK for any PR into `main` and packaged the demo bundle after a `main` push. Its required check could only wait for the slowest selected job, and an Android native or converter dependency change merged into `dev` was not built until the next promotion. Branch rules need stable check names that every PR reports, while most PRs only touch Dart, TypeScript or Python sources.

## Decision Drivers

PR feedback should take minutes and depend only on the modules a change touches. Breakage that only a release build reveals must still block the PR that introduces it. Required checks must always report, so path filters on a workflow trigger cannot gate a required check. Routing rules stay in one tested script.

## Considered Options

- Two workflows: a fast path-routed verification gate and a slow delivery gate that builds only for promotions, `main` pushes and packaging-boundary changes.
- Keep one workflow and add more path conditions inside it.
- Build deliverables on a nightly schedule instead of per PR.

## Decision Outcome

[ci.yml](../../.github/workflows/ci.yml) reports `integration-gate` from governance gates, unit tests, type checks and builds that need no release toolchain. [delivery.yml](../../.github/workflows/delivery.yml) reports `delivery-gate`, building the APK, converter install, console and services bundle when [ci-scope.py](../../scripts/ci-scope.py) selects delivery. Both checks are required on `dev` and `main` by [integration.json](../../.github/rulesets/integration.json); [promotion.json](../../.github/rulesets/promotion.json) limits `main` to merge commits.

## Pros and Cons of the Options

Two workflows let PRs see fast results first and keep artifact retention and Java setup out of the verification path; the cost is a second required check and a few seconds of routing on every PR. A single workflow keeps one check but couples its duration to the APK build whenever any condition selects it. A nightly build is cheapest per PR but lets a broken native build land on `dev` and assigns the failure to nobody.

## Links

- [Branches, gates and delivery](../branches.md)
- [GitHub Docs: Troubleshooting required status checks](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks) — skipped workflows from path filtering leave required checks pending.
