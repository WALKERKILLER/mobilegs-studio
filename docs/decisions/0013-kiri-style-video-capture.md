# Guide a slow video over low, level and overhead orbits

## Status

Accepted

Class: feature

## Context and Problem Statement

[0010](0010-dome-coverage-and-fixed-optics.md) guided a capture over the dome above eye level and defaulted to automatic photos. The app requested only a resolution preset. Frame rate, bit rate and shutter were left to the device. With the 1080p default, the preset also capped photos at about 1920 × 1080, because the plugin applies it to stills as well. Views from below the subject were never counted. KIRI Engine, a phone 3DGS app, instead asks for a slow video circling the subject at three heights: eye level, from above and from below. It names motion blur as the most common cause of poor splats.

## Decision Drivers

Follow a capture procedure that a shipping 3DGS app recommends to ordinary users. Reduce motion blur while the Flutter camera plugin still cannot set the shutter. Keep a recording under the server's 512 MiB upload limit for the time that four slow orbits take. Training uses at most a 1,600 px long edge, so resolution above that adds no detail.

## Considered Options

- Four orbits on the dial: low (−45° to −15°, 18 cells), eye level, high, and steep (50° to straight down, 10 cells), with no separate top cell. Video is the default mode at 1080p, requesting 60 fps and 20 Mbit/s. Video asks for a turn rate under 0.35 rad/s. A recording stops itself before it reaches the upload limit.
- KIRI's three orbits only (low, level, high). Each one would be required.
- Add the low orbit below [0010](0010-dome-coverage-and-fixed-optics.md)'s dome and keep the top cell, for five layers.
- Default to 4K at 60 fps and 40 Mbit/s.
- Keep photos as the default and leave the camera settings unchanged.

## Decision Outcome

[scan.dart](../../mobile/lib/scan.dart) defines the four orbits `low`, `eyeLevel`, `high` and `steep`. A view counts from −45° up to straight down. Readiness keeps [0010](0010-dome-coverage-and-fixed-optics.md)'s rule: 20 views, 80 % of the eye-level orbit with no gap wider than two cells, and half of the high orbit. Once ready, the hint asks for the steep orbit and then the low orbit, until half of each is covered. The 2-D similarity texture tracker (`follow`) and fixed-optics setup (flash off, 1× zoom, video stabilization off) from [0010](0010-dome-coverage-and-fixed-optics.md) remain unchanged.

[capture.dart](../../mobile/lib/capture.dart) opens in video mode. It sets `fps: 60` and a bit rate per preset: 40, 20 and 10 Mbit/s for 4K, 1080p and 720p. On Android (`camera_android_camerax 0.7.6+4`), the plugin singleton retains the last non-null target FPS range across re-initializations, so a device that fails to open or record at 60 fps reopens at `30` fps on Android (and at the device default rate on other platforms). Video mode uses `videoTurnLimit` (0.35 rad/s) as its steadiness limit, and photo mode keeps 0.6 rad/s.

The new-scene page passes the server's `max_bytes` into the capture page (defaulting to 512 MiB before limits arrive). A recording then stops at 90 % of the time that limit allows at the preset's bit rate: 193 s at 1080p for 512 MiB. The clock shows elapsed time against that limit, and the last 15 s are announced.

## Pros and Cons of the Options

The dial keeps the steep orbit because a steep view still sees the top of the subject. Folding straight down into that orbit drops a one-cell ring that heading noise near the pole made unreliable. The low orbit is advised rather than required: subjects standing on a table or the floor cannot be seen from below. Requiring all three of KIRI's orbits would leave such captures permanently short of the bar. Five layers would keep a top cell whose heading is undefined.

A frame cannot expose for longer than its frame period, so 60 fps bounds each exposure at 1/60 s. That is the only lever over motion blur that the plugin offers until a native Camera2 path sets the exposure time directly. On Android, `camera_android_camerax 0.7.6+4` applies `fps` via `Camera2Interop` (`CONTROL_AE_TARGET_FPS_RANGE`) rather than CameraX's nearest-rate selector, so devices that reject a 60 fps range fall back explicitly to 30 fps.

1080p at 20 Mbit/s already exceeds the 1,600 px the worker trains on and leaves about three minutes for four slow orbits. Most Android devices also support 1080p at 60 fps, and the image-analysis stream stays at the same size as the preset. 4K at 40 Mbit/s would reach the upload limit after about 95 s. Raising its bit rate would shorten that further. 4K remains selectable on the capture page. Keeping photos as the default would leave them capped at the preset resolution with no gain in exposure control.

The 0.35 rad/s limit and the orbit bounds come from KIRI's wording ("slower than feels natural") and the equal-area layout of [0010](0010-dome-coverage-and-fixed-optics.md). Neither has been measured on a phone or against held-out views. KIRI's guide gives no numbers for speed, angles, frame rate or exposure.

## Links

[Superseded record 0010](0010-dome-coverage-and-fixed-optics.md) · [Architecture: guided capture](../architecture.md#引导拍摄) · [KIRI Engine: how to capture 3D Gaussian splats](https://www.kiriengine.app/blog/how-to-capture-3d-gaussian-splats-kiri-engine) · [KIRI Engine FAQ: capturing with 3DGS](https://www.kiriengine.app/faq/how-to-capture-with-3dgs) · [Flutter camera MediaSettings](https://pub.dev/documentation/camera_platform_interface/latest/camera_platform_interface/MediaSettings-class.html) · [CameraX video capture](https://developer.android.com/media/camera/camerax/video-capture)
