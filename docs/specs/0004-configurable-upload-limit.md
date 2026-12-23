# Configurable upload limit

Artifact-Version: 1
Status: Approved
Approved-By: maintainer (2026-12-23)

## Intent

Captures for denser, more detailed scenes exceed the fixed 512 MiB upload limit. Let an operator raise the limit, and keep it bounded so uploads cannot exhaust API or Worker disk or unpack without limit. Non-goals: changing view resolution, the splat cap or the view budget, and resumable uploads.

## Contract

`MGS_MAX_UPLOAD_BYTES` sets the largest total media size of one scene, in bytes, for the process that reads it; empty means 4 GiB, and any other value that is not a positive integer stops start-up. The API refuses a file or a total above it with `413` and a message stating the limit. `GET /capture-limits` adds `max_video_seconds` (600) beside `max_bytes`. Worker `/v1/health` adds `max_bytes`. Before dispatch the API fails a scene whose archive exceeds the Worker's `max_bytes` (512 MiB when absent) plus archive overhead, with an error naming `MGS_MAX_UPLOAD_BYTES`; nothing is sent to that node. `bootstrap-worker.sh --max-upload-bytes N` writes and exports the variable, and console provisioning passes the API's value. The phone ends a recording at the earlier of the size and video limits and allows each file 15 minutes plus 1 second per 512 KiB to upload. Clients fall back to 4 GiB and 600 s before limits arrive. Existing fields keep their meaning.

## Plan

Read the limit in `shared/protocol.py`, report it from both services, check it at dispatch, pass it through provisioning, then update the phone, the console fallback and the operator guide.

## Verification

`make test`: default, configured and invalid values; a refused upload above a configured limit leaves no temporary file; capture limits and Worker health report the limit; a node with a smaller limit fails the scene with the variable named and receives no archive; provisioning passes the limit; the bootstrap script rejects an invalid limit. `make mobile-test`: recording length stops at the video limit under the default and the upload timeout grows with file size. On a device, upload a capture larger than 512 MiB to a node configured for it.

## Evidence

Pending until implementation.
