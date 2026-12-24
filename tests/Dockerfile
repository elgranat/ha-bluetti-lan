# Test image only: the Home Assistant image plus the matching test package of the Home Assistant project.
FROM ghcr.io/home-assistant/home-assistant:2026.12.3
RUN pip install --no-cache-dir --no-input --disable-pip-version-check pytest-homeassistant==2026.12.3
WORKDIR /work
ENTRYPOINT []
