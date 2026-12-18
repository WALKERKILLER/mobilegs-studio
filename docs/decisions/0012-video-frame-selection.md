# Preserve fine detail when selecting video frames

## Status

Accepted

Class: bug-fix

## Context and Problem Statement

The Worker decodes candidate JPEGs before it selects views. Compression at that point can discard texture that the final JPEG encode cannot recover. A thumbnail small enough for fast comparisons can also hide the difference between a sharp frame and a nearby blurred frame.

## Decision Drivers

Retain detail for feature matching and training, keep temporary storage bounded, and preserve the view budget from [0008](0008-pose-and-brush-training-defaults.md). Exposure and duplicate detection need comparable measurements across images of different sizes.

## Considered Options

- Write lossless PNG candidates and encode selected views once.
- Write JPEG candidates at a fixed high quality and score sharpness at a separate resolution.
- Keep FFmpeg's default JPEG quality and use one small image for all scores.

## Decision Outcome

FFmpeg writes JPEGs with `-q:v 2`. The Worker samples up to five candidates per requested view across the clip, capped at 24 fps and the source's average frame rate when available. The selector scores sharpness on a grayscale image with its original aspect ratio and a maximum long edge of 480 px. Exposure and inter-view differences use the 96 × 72 grid.

## Pros and Cons of the Options

PNG avoids intermediate JPEG loss but requires more encoding time and temporary space for frames that the selector discards. Fixed-quality JPEG retains more detail than the default on the [chair capture](../research.md#视频候选帧画质) while still losing some texture.

The larger pool gives each time interval more chances to contain a sharp frame at the cost of extra disk space and scoring time. The frame-rate cap limits that work on short clips. Keeping a single small grid costs less but can let a small brightness change outweigh visible blur.

## Links

[Worker pipeline](../../worker/pipeline.py) · [Selection tests](../../tests/test_reconstruction.py) · [FFmpeg quality scale](https://ffmpeg.org/ffmpeg.html#Video-Options) · [FFmpeg fps filter](https://ffmpeg.org/ffmpeg-filters.html#fps)
