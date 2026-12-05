# Contributing

Start short-lived feature branches from `dev`. Open a PR against `dev` and describe the observable behavior and your verification. Promote `dev` to `main` through a separate PR. See [branch gates and delivery](docs/branches.md).

Run `make gates` and the affected package checks. Local setup and commands are in [development](docs/development.md). Put cross-module behavior in [specs](docs/specs/), durable alternatives in [decisions](docs/decisions/) and durable failure lessons in [postmortems](docs/postmortems/).
