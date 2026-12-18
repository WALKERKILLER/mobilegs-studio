# Guide capture over the whole viewing dome with fixed optics

## Status

Superseded by [0013](0013-kiri-style-video-capture.md)

Class: feature

## Context and Problem Statement

[0005](0005-sensor-guided-capture.md) mapped views onto an eye-level and a high orbit up to 65°. Above that the hint asked people to lower the phone and no keyframe was taken, readiness only looked at the eye-level orbit, and the dial read as a single horizontal circle. People therefore stopped at one orbit, and tops stayed empty. The texture tracker rejected every point whose shift differed from the median by more than 6 px, so the roll and zoom of passing over the subject read as lost registration. The camera also kept the plugin's automatic flash, its default zoom and electronic video stabilization, although SfM shares one set of intrinsics across views.

## Decision Drivers

Guidance has to lead people above the subject without blocking tall subjects whose top cannot be seen. Cells on different orbits should weigh the same area of the dome. Tracking must survive the rotation that orbiting over the top produces, without becoming more permissive on texture that really changed. Camera settings must stay within the Flutter camera plugin until a native Camera2 layer is justified.

## Considered Options

- Four bands over the dome (eye level −15–20°, high 20–50°, steep 50–75°, top above 75°) with roughly equal-area cells; readiness adds half of the high orbit; the steep orbit and top are advised; tracking fits a 2-D similarity; flash off, zoom 1×, video stabilization off.
- Keep two orbits and only change the hint above 65°.
- Require the steep orbit and top for readiness.
- Correct roll from the attitude quaternion before matching patches.
- Control white balance, optical stabilization and the physical lens through Camera2 interop now.

## Decision Outcome

Use four bands of 24, 18, 10 and 1 cells, drawn as rings that shrink towards a centre cap like a dome seen from above, with the position marker moving inward continuously as the phone rises. Keyframes count anywhere above −15°. Readiness needs 20 views, 80 % of the eye-level orbit without a gap wider than two cells and 50 % of the high orbit; afterwards the hint asks for the steep orbit and top until half of their area is covered. `follow` fits rotation, scale and shift to the matched points by least squares in two passes and rejects residuals above 6 px. On opening, the camera turns flash off, sets zoom 1× within the supported range and turns video stabilization off where the device allows it. Thresholds live in [scan.dart](../../mobile/lib/scan.dart) and the camera setup in [capture.dart](../../mobile/lib/capture.dart).

## Pros and Cons of the Options

On synthetic smooth texture rolled about the frame centre for 15 analysed frames, the previous tracker and the similarity fit keep the same share of points for roll up to 4° per frame and for a 3 px/frame pan (73 %), while at 6° per frame they keep 42 % and 60 %, at 8° per frame the previous tracker falls below the 25 % lost threshold at frame 10 (23 % at the end) and the fit keeps 65 %, and with 6° roll and 2 % zoom per frame 31 % and 58 %. On seven Nerfbusters scenes, adding views from a second height to an 80-view orbit raised PSNR on held-out frames from that height from 14.25 to 19.80 dB ([Research](../research.md#补拍另一高度的视角)), while tripling the training steps added 0.6 dB, so coverage of the dome matters more than training length. A hint-only change would still leave the readiness rule and the dial suggesting one horizontal orbit. Requiring the top would block tall objects. Roll correction from the quaternion depends on the sensor-to-image axis convention of each device, which cannot be tested without hardware, while the image fit needs no convention. Camera2 interop gives white-balance lock, optical stabilization and lens choice but adds a native camera path beside the plugin; it is deferred until device measurements show the remaining variation matters. Zoom 1× keeps the main lens on logical multi-camera phones in ordinary conditions but cannot stop a device from switching lenses on its own.

## Links

[Superseded record 0005](0005-sensor-guided-capture.md) · [Architecture: guided capture](../architecture.md#引导拍摄) · [Apple: capturing photographs for Object Capture](https://developer.apple.com/documentation/realitykit/capturing-photographs-for-realitykit-object-capture) · [Android CaptureResult intrinsics and stabilization keys](https://developer.android.com/reference/android/hardware/camera2/CaptureResult) · [Android Camera ITS: OIS moves the optical centre](https://source.android.com/docs/compatibility/cts/camera-its-tests) · [Android multi-camera API](https://developer.android.com/media/camera/camera2/multi-camera)
