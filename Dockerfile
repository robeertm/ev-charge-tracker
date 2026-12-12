# EV Charge Tracker — container image.
#
# The app is a self-hosted Flask application that serves plain HTTP on
# port 7654 by default (its canonical port across start.sh, the systemd
# unit and config.py). TLS is handled by the deployment's reverse proxy,
# so we run it in HTTP mode here. app.py's __main__ calls create_app()
# and app.run(host=APP_HOST, port=APP_PORT) — both overridable via env.

# Python 3.12, NOT 3.11 — deliberately. The optional Kia/Hyundai connector
# (hyundai-kia-connect-api) needs >=4.26.3 for the headless CCI password
# sign-in, and every SDK release from 4.23.1 onward declares
# Requires-Python >=3.12. Raspberry Pi OS bookworm ships Python 3.11, so a
# NATIVE install there can never install the password-login SDK — the app's
# runtime guard (_python_supports_cci in connector_hyundai_kia.py, driven by
# sys.version_info) then routes Kia/Hyundai users to the manual browser token
# flow. Running the app in THIS container instead gives those users a 3.12
# interpreter, so the guard lifts automatically and the direct password
# sign-in becomes installable from the Fahrzeug-API page. Keep this at >=3.12.
FROM python:3.12-slim

# Fresh base layer: the OS packages of the base image are upgraded on every
# build whose BASE_REFRESH value changes. The value comes from the build
# (CI date / week stamp), never fixed here; "none" keeps the cached layer.
ARG BASE_REFRESH=none
RUN echo "base refresh: ${BASE_REFRESH}" \
 && apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get -y --no-install-recommends upgrade \
 && apt-get clean && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    APP_HOST=0.0.0.0 \
    APP_PORT=7654

WORKDIR /app

# Install dependencies first for better layer caching.
#
# Both lists are baked in: the core runtime AND every vehicle-API
# connector. A container install therefore talks to all supported brands
# the moment it starts — no "package needed" tile, no install button.
#
# Baking them in is not a convenience, it is the only place they survive.
# A connector pip-installed from the running app lands in the container's
# writable layer, which `docker compose pull` throws away on the next
# update: the user would lose their car connection every time they
# updated. In the image layer, a newer image simply brings newer
# connectors along.
#
# One layer, not two: the two lists must be resolved TOGETHER. Installed
# separately, pip would satisfy requirements.txt first and then let the
# connectors quietly move a shared dependency (requests) underneath it.
COPY requirements.txt requirements-vehicles.txt ./
#
# One exception: the MG connector (saic-ismart-client-ng) caps pycryptodome
# below 4.0 while the Kia/Hyundai SDK (>=4.41) needs 4.x. Both only use the
# unchanged `Crypto` namespace, so the MG connector is installed last without
# its own pin on that one package; its other dependencies join the first
# resolution so nothing else moves afterwards.
#
# Every name below carries an upper bound, like both requirement files —
# scripts/check_dependency_bounds.py fails the tests when one does not.
RUN grep -v '^saic-ismart-client-ng' requirements-vehicles.txt > /tmp/rv.txt \
 && pip install --no-cache-dir --upgrade "pip>=25.3,<27" \
 && pip install --no-cache-dir -r requirements.txt -r /tmp/rv.txt \
        "dacite>=1.8,<2" "httpx>=0.27,<0.29" "tenacity>=8,<10" \
 && grep '^saic-ismart-client-ng' requirements-vehicles.txt | sed 's/#.*//' > /tmp/mg.txt \
 && pip install --no-cache-dir --no-deps -r /tmp/mg.txt \
 && rm /tmp/rv.txt /tmp/mg.txt

# App source.
COPY . .

# Licence and third-party notices travel with the image (see
# scripts/drittlizenzen.py, which writes THIRD-PARTY-NOTICES.md).
RUN mkdir -p /usr/share/doc/ev-charge-tracker \
    && cp LICENSE THIRD-PARTY-NOTICES.md /usr/share/doc/ev-charge-tracker/

# SQLite DB and caches live under data/ (see config.py). Declare it as a
# volume so charge history survives container replacement.
RUN mkdir -p data
VOLUME ["/app/data"]

EXPOSE 7654

# Liveness probe, built into the image so it works however the container is
# started (plain `docker run`, Compose, Portainer, a NAS GUI) and not only when
# the bundled docker-compose.yml is used. /api/health needs no login and
# answers before the setup wizard has run, so a fresh install reports healthy.
# Python's urllib is used because the slim base image has neither curl nor
# wget. The port follows APP_PORT, so a changed port does not turn the
# container permanently unhealthy. Values match docker-compose.yml.
# /api/health reads the database for real and answers 503 when it cannot
# (after one heal, see services/db_guard.py); urlopen raises on any non-2xx
# answer, so the probe exits non-zero and five failures in a row (about
# 2.5 minutes) mark the container unhealthy. Docker itself does not restart
# an unhealthy container — that takes a watcher outside the container.
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=5 \
    CMD ["python", "-c", "import os,sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('APP_PORT', '7654'), timeout=5).status == 200 else 1)"]

CMD ["python", "app.py"]
