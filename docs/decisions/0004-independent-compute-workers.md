# Separate compute workers from the course workspace

## Status

Accepted

Class: architecture

## Context and Problem Statement

Phones submit private captures, while the available training machine can change between sessions. A small control server also serves the operator console.

## Decision Drivers

A maintainer must be able to connect a GPU machine from the console. Uploads, job state and delivered scenes must survive a worker disconnect. Course experiments need repeatable training parameters.

## Considered Options

- A persistent API queue and independently addressed HTTP workers.
- A Redis broker with pull workers.
- Running training in the API process.

## Decision Outcome

Use a single SQLite-backed controller and per-device Worker processes. The operator registers an authenticated HTTPS origin, with loopback HTTP for development. Each attempt has a fresh UUID. Brush provides a portable training entry and Splatfacto provides the Nerfstudio research baseline.

## Pros and Cons of the Options

The HTTP design gives the console direct health and job checks and keeps the web host small. It requires the controller to reach the Worker and limits one data directory to a single scheduler. A broker eases horizontal scaling but adds a service to provision. In-process training ties GPU prerequisites and recovery to the web host.

## Links

[Architecture](../architecture.md) · [Brush](https://github.com/ArthurBrussee/brush) · [Nerfstudio Splatfacto](https://docs.nerf.studio/nerfology/methods/splat.html)
