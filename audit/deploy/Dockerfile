# The build command prepares a minimal, hash-checked wheelhouse for this architecture.
FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONSAFEPATH=1 HOME=/var/lib/atlas \
    ATLAS_AUDIT_HOME=/var/lib/atlas PIP_DISABLE_PIP_VERSION_CHECK=1
RUN --mount=type=bind,source=wheelhouse,target=/wheels \
    python -m pip install --no-cache-dir --no-index --find-links=/wheels --require-hashes -r /wheels/locked.txt \
    && python -m pip check \
    && groupadd -g 10001 atlas \
    && useradd --no-create-home --home-dir /var/lib/atlas --uid 10001 --gid 10001 --shell /usr/sbin/nologin atlas \
    && install -d -m 0700 -o atlas -g atlas /var/lib/atlas /var/lib/atlas-installer
COPY --chmod=0555 bootstrap.py recovery.py /opt/atlas/
USER 10001:10001
WORKDIR /opt/atlas
ENTRYPOINT ["atlas-audit"]
CMD ["serve","--container"]
