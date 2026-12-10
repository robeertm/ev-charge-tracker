# EV Charge Tracker — optional sign-in helper (v3.0.221).
#
# Shows a real browser on the vendor's sign-in page through a remote screen
# (noVNC) that the tracker embeds, so a driver can sign in and solve the
# vendor's slider puzzle themselves. Kept OUT of the main image on purpose:
# a browser adds a few hundred megabytes that most installs never need.
# Enable it with the compose profile `signin-helper` (see docker-compose.yml).
#
# Build context is the repository root:
#   docker build -f login_helper/Dockerfile -t ev-charge-tracker-signin-helper .
# Pinned to Debian 12: Playwright 1.49 installs its browser libraries only on
# distributions it knows, and the plain `slim` tag moved to Debian 13.
FROM python:3.12-slim-bookworm

# Fresh base layer (see docs: BASE_REFRESH comes from the build, "none" keeps the cache).
ARG BASE_REFRESH=none
RUN echo "base refresh: ${BASE_REFRESH}" \
 && apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get -y --no-install-recommends upgrade \
 && apt-get clean && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    HELPER_NOVNC_WEB=/opt/novnc \
    HOME=/home/helper

# Screen (Xvfb) and remote access (x11vnc) from Debian; fonts so the sign-in
# page renders Latin and CJK text. The noVNC client and websockify are NOT
# taken from Debian: those packages pull in a second Python with numpy and
# friends (about 400 MB) for what is a few hundred kilobytes of JavaScript and
# one small Python module.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        xvfb x11vnc curl ca-certificates \
        fonts-dejavu-core fonts-liberation fonts-wqy-microhei \
 && rm -rf /var/lib/apt/lists/*

# noVNC client files (with their licences), pinned release with checksum (served to the driver's
# browser through the tracker). websockify without its optional extras
# (numpy, redis, jwcrypto, requests are only used by features not used here).
ARG NOVNC_VERSION=1.5.0
ARG NOVNC_SHA256=6a73e41f98388a5348b7902f54b02d177cb73b7e5eb0a7a0dcf688cc2c79b42a
RUN curl -fsSL -o /tmp/novnc.tgz "https://github.com/novnc/noVNC/archive/refs/tags/v${NOVNC_VERSION}.tar.gz" \
 && echo "${NOVNC_SHA256}  /tmp/novnc.tgz" | sha256sum -c - \
 && mkdir -p /opt/novnc && tar xzf /tmp/novnc.tgz -C /opt/novnc --strip-components=1 \
 && rm /tmp/novnc.tgz \
 && pip install --no-cache-dir --retries 5 --timeout 60 --no-deps "websockify>=0.12,<0.14"

# Playwright with its own Chromium build (the supported pairing), plus the
# system libraries it needs. The headless-only shell is not used here — the
# browser runs headful on the virtual screen — so it is removed again.
RUN pip install --no-cache-dir --retries 5 --timeout 60 "playwright>=1.49,<1.50" \
 && playwright install --with-deps chromium \
 && rm -rf /ms-playwright/chromium_headless_shell-* /var/lib/apt/lists/*

RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin helper

WORKDIR /opt/helper
COPY services/xpeng_web.py login_helper/server.py ./
# The tracker version this helper belongs to; the tracker compares it with
# its own and offers the update when they differ.
COPY config.py /tmp/config.py
RUN sed -n "s/.*APP_VERSION = '\(.*\)'.*/\1/p" /tmp/config.py | head -1 > app_version.txt \
 && rm /tmp/config.py && test -s app_version.txt

USER helper
EXPOSE 7700 6080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:7700/health', timeout=4).status == 200 else 1)"]

CMD ["python", "/opt/helper/server.py"]
