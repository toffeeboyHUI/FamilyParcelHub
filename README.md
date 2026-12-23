# Family Parcel Hub | 全家快递

Self-hosted family parcel dashboard with multi-platform query adapters, pickup-code management, parcel history, an optional private browser worker, mobile feed and Android client.

Current source: backend **0.2.41**, browser worker **0.1.31**.

## Layout

- app/ - FastAPI backend, web UI and provider adapters.
- browser-worker/ - separate browser service for supported account workflows.
- android-client/ - Android source, resources and build script.
- tests/ - backend synthetic regression tests.
- scripts/ - portable UI asset and frontend verification tools.

## Run a local instance

Install Docker and Docker Compose. Copy .env.example to .env and configure the intended network and access settings. Create data, data/browser-control and data/browser-profiles directories with ownership writable by the deployment UID 1000. The app uses port 18766; the browser worker stays on its private Compose network.

Run `docker compose up -d --build` and open the dashboard on the host at port 18766. Complete household setup and account authorization on your device. Account availability depends on the platforms and login state.

## Development

Install requirements.txt in a Python virtual environment and run `python -m pytest tests` (ensure pytest is installed). The browser-worker includes Node test fixtures. Android builds use the locally installed JDK and Android SDK; pass the SDK, JDK, output and signing paths and your desired version to android-client/build.ps1. Set the Android bootstrap address in MainActivity.java to your own deployment before building for your household.

This public source snapshot includes generic configuration and synthetic tests. Production parcel data, private deployment details, account sessions, personal contact information, signing material, live-device instrumentation and local output files are excluded.

Read THIRD_PARTY_NOTICES.md for applicable third-party license terms. No project-wide open-source license is assigned by this snapshot.
