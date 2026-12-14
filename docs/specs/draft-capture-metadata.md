# Capture metadata for pose priors and photometric checks

Artifact-Version: 1
Status: Draft

## Intent

The phone knows each view's attitude, timestamp, exposure, focus and factory intrinsics, but the worker only receives pixels. Without them pose estimation must match every pair to close an orbit, shared intrinsics are assumed rather than checked, and a lens switch or flash goes unnoticed. Scope: guided captures from the app. Non-goals: gallery imports, ARCore poses, changing what a scene stores for viewing.

## Contract

A guided capture adds one optional `capture.json` to the upload archive: per view the file name or video timestamp, the attitude quaternion, elevation and heading relative to the start, exposure time, ISO, focus distance, flash state, physical camera id when known, and the Camera2 `LENS_INTRINSIC_CALIBRATION` and `LENS_DISTORTION` values when the device reports them. The API validates size and shape and passes the file through to the worker unchanged; archives without it behave as today. The worker may use it to choose matching pairs by viewing direction, to seed or check intrinsics, and to report photometric drift in `metrics.json`. Unknown fields are ignored; malformed files are rejected with a user-facing error before the scene is queued.

## Plan

Record metadata beside the existing keyframe logic in the app, extend archive validation in `shared/protocol.py`, then teach the worker's pose stage to build a pair list from neighbouring viewing directions plus temporal neighbours. Ship the producer and the tolerant consumer together; the field stays optional for one release.

## Verification

Unit tests for schema validation and pair selection; replay a recorded capture with and without the file and compare registered views, sparse models and pose time; an archive with a malformed file is rejected before queueing.

## Evidence

Pending until implementation.
