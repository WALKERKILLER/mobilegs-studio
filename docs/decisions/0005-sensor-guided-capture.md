# Guide capture with attitude sensors and frame tracking

## Status

Superseded by [0010](0010-dome-coverage-and-fixed-optics.md)

Class: feature

## Context and Problem Statement

Reconstruction fails or blurs when a capture leaves gaps around the subject, moves too fast or loses overlap between neighbouring views. Participants need to know during capture whether the views will register and cover the subject, on the Android phones the course already uses.

## Decision Drivers

Guidance has to run on ordinary Android phones without depth sensors. The client must not add a large native dependency or a second camera session beside the Flutter camera plugin. The readiness bar must be explainable and testable without a device.

## Considered Options

- Attitude coverage from the platform rotation vector plus frame-to-frame texture tracking in Dart.
- ARCore motion tracking for camera poses and feature points.
- No live guidance; check coverage after COLMAP on the worker.

## Decision Outcome

Use the rotation vector, gyroscope and linear acceleration through the `mobilegs/attitude` platform channel, map the viewing direction onto two orbits of 24 sectors, and estimate overlap by tracking corners from the last keyframe on a downscaled luma frame. The rules live in [scan.dart](../../mobile/lib/scan.dart) with unit tests; platforms without the channel count views only.

## Pros and Cons of the Options

Sensor coverage with image tracking works on every phone with a gyroscope and keeps one camera stream. Heading drifts slowly and turning on the spot looks like orbiting, so coverage is an aid, not a pose. ARCore would give metric poses and feature points but is limited to certified devices, needs its own camera session and a native dependency. Post-hoc checks are exact but arrive after the participant has left the subject.

## Links

[Architecture: guided capture](../architecture.md#引导拍摄) · [Research basis](../research.md#引导拍摄的依据) · [Zhang et al., arXiv:2604.19216](https://arxiv.org/abs/2604.19216) · [ARCore supported devices](https://developers.google.com/ar/devices) · [Android rotation vector sensor](https://developer.android.com/develop/sensors-and-location/sensors/sensors_motion#sensors-motion-rotate)
