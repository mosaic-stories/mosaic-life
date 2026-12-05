## ADDED Requirements

### Requirement: Build and deployment runtimes match the repository pins

The repository SHALL declare the selected stable CPython and Node.js LTS versions. Local development, GitHub Actions, and deployable image builds SHALL use those versions for their corresponding work. Any approved tool-specific pin SHALL be documented and reproducible locally and in CI.

#### Scenario: A fresh checkout uses the declared versions

- **WHEN** a developer follows the project setup and starts the Compose stack
- **THEN** the local and Compose commands report the declared Python and Node versions for each applicable project

#### Scenario: CI builds the deployable artifacts

- **WHEN** GitHub Actions runs the checks and builds release images
- **THEN** the Python interpreter used by the core API and migration image matches the Python version tested in CI, and the Node version that builds the web assets matches the version tested in CI
- **AND** documentation builds use the corresponding pinned runtimes and produce a deployable static site

### Requirement: Dependency installs are reproducible on the upgraded runtimes

The development, CI, and image build paths SHALL install dependencies using their checked-in lockfiles wherever those paths build or test release artifacts.

#### Scenario: A clean build runs without cached dependencies

- **WHEN** CI and release image builds install dependencies with empty caches
- **THEN** the locked dependencies install on the selected runtimes and the existing validation, contract checks, and image builds pass without changes to the lockfiles
