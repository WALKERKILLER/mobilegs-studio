# Mobile reconstruction

Artifact-Version: 1
Status: Implemented

## Intent

A course participant captures a static object with a phone, reconstructs it on an administrator-selected compute node and explores the resulting scene on the phone. The participant's project brief authorizes the mobile client, separate server, compute connection and administration panel.

## Contract

The client owns capture and viewing. The API owns input media, scene names, state, retry and published assets. An authenticated administrator configures worker origins. A worker accepts a bounded input archive and produces trained Gaussians. Interrupted work must remain distinguishable from a published result. Only complete sets of assets become visible.

## Plan

Implement local governance, authenticated boundaries, a persistent queue, real photogrammetry and training, then connect both clients and test a public capture.

## Verification

Verify denied access, upload limits, competing submissions, restart, retry, dispatch, download, camera controls and offline viewing. Exercise SfM and training with multiple overlapping views.

## Evidence

[HTTP and Worker lifecycle tests](../../tests/test_reconstruction.py), [mobile widget tests](../../mobile/test/widget_test.dart) and [reconstruction measurements](../research.md).
