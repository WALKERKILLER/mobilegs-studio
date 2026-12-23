# Bound scene uploads with an operator-set limit

## Status

Proposed

Class: architecture

## Context and Problem Statement

Every scene upload was capped at 512 MiB by a constant in `shared/protocol.py`. Captures for denser, more detailed scenes need longer or higher-bit-rate video and more photos, and the cap stops them first. The same constant also bounds how much the API and Worker write to disk and how far an input archive may unpack, so it cannot simply be removed.

## Decision Drivers

Let an operator accept larger captures without a code change. Keep one authenticated client from filling the API or Worker disk, and keep the zip-bomb bound on unpacking. Keep the API and a Worker from disagreeing silently about what one scene may send. Upload size does not set reconstruction detail: views are reduced to a 1,600 px long edge, training is capped by `MGS_MAX_RESOLUTION` and `MGS_MAX_SPLATS`, and the view budget is at most 120.

## Considered Options

- Read the limit from `MGS_MAX_UPLOAD_BYTES` in each process, default 4 GiB, and require a positive integer.
- Remove the limit.
- Raise the constant to a larger fixed value.

## Decision Outcome

`shared/protocol.py` reads `MGS_MAX_UPLOAD_BYTES` once at start-up; an empty value means 4 GiB and anything other than a positive integer stops the process. The API and Worker apply it as before: per file and in total on upload, to the forwarded archive, and to the unpacked archive size. `/capture-limits` reports it together with the 10-minute video limit, so the phone stops a recording at whichever comes first and the admin console checks a selection against it. A Worker reports its limit as `max_bytes` in `/v1/health`. Before dispatch the API compares the archive with that value, treating a Worker without the field as accepting 512 MiB, and fails the scene with a message naming the variable instead of sending an archive the Worker would refuse. Console provisioning passes the API's limit to `bootstrap-worker.sh --max-upload-bytes`. The phone gives each file 15 minutes plus the time it needs at 512 KiB/s.

This changes the recording length that [0013](0013-kiri-style-video-capture.md) derived from 512 MiB: with the 4 GiB default, the 10-minute video limit ends a 1080p recording rather than the size limit.

## Pros and Cons of the Options

An operator-set bound keeps both protections and needs one variable on the API and each manually started Worker; a mismatch is reported before upload work is lost on the node. Removing the limit would let any client token exhaust disk on the API and the GPU node, and would remove the only bound on how far an archive unpacks. A larger fixed constant would still need a release for every change and would impose the same large default on small deployments.

## Links

[Mobile reconstruction spec](../specs/0001-mobile-reconstruction.md) · [Draft: configurable upload limit](../specs/draft-configurable-upload-limit.md) · [Guided video capture](0013-kiri-style-video-capture.md) · [Independent compute workers](0004-independent-compute-workers.md)
