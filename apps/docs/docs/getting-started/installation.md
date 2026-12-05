# Installation

This guide covers setting up Mosaic Life for local development.

## Prerequisites

- Docker and Docker Compose
- nvm
- Node.js 26.14.0 (`nvm install && nvm use` from the repo root)
- Python 3.15.2 (`uv python install` from the repo root)
- uv (Python package manager)

## Quick Start

1. Clone the repository:

    ```bash
    git clone https://github.com/mosaic-stories/mosaic-life.git
    cd mosaic-life
    nvm install
    nvm use
    uv python install
    ```

2. Start all services:

    ```bash
    docker compose -f infra/compose/docker-compose.yml up -d
    ```

3. Access the application:

    - Frontend: http://localhost:5173
    - API: http://localhost:8080
    - API Docs: http://localhost:8080/docs
