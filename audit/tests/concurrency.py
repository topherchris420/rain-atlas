"""Prove transactional retries and competing human reviews against isolated real connections."""

import os
import secrets
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

import django
import httpx
import psycopg
from django.core.management import call_command
from django.db import connections
from psycopg import sql

from atlas_audit import config


@contextmanager
def storage(root):
    for key in list(os.environ):
        if key.startswith(config.ENV):
            del os.environ[key]
    os.environ["DJANGO_SETTINGS_MODULE"] = "atlas_audit.settings"
    config.initialize_keys(root)
    os.environ["ATLAS_AUDIT_HOME"] = str(root)
    if not os.getenv("ATLAS_TEST_PGPORT"):
        try:
            yield
        finally:
            connections.close_all()
        return
    password = os.environ["ATLAS_TEST_PGPASSWORD"]
    port = os.environ["ATLAS_TEST_PGPORT"]
    config.store_secret(root / "postgres.password", password.encode())
    name = "atlas_qa_" + secrets.token_hex(8)
    os.environ.update(
        ATLAS_AUDIT_PGHOST="127.0.0.1",
        ATLAS_AUDIT_PGPORT=port,
        ATLAS_AUDIT_PGUSER="postgres",
        ATLAS_AUDIT_PGDATABASE=name,
        ATLAS_AUDIT_PGSSLMODE="disable",
    )
    with psycopg.connect(
        host="127.0.0.1",
        port=int(port),
        user="postgres",
        dbname="postgres",
        password=password,
        sslmode="disable",
        autocommit=True,
    ) as pg:
        pg.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            yield
        finally:
            connections.close_all()
            pg.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


def race(n, fn):
    line = Barrier(n, timeout=20)

    def call(i):
        try:
            line.wait()
            return fn(i)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=n) as workers:
        return list(workers.map(call, range(n)))


def exercise():
    from django.conf import settings
    from django.contrib.auth import get_user_model

    from atlas_audit import access, client, operations, proofs, reviews
    from atlas_audit.engine.review import actions
    from atlas_audit.models import Event, Run
    from atlas_audit.wsgi import application

    call_command("migrate", interactive=False, verbosity=0)
    account = get_user_model().objects.create_user
    owner = account("ops", is_staff=True)
    workspace = access.create_workspace(owner, "project", "Test")
    reviewers = [account("review1"), account("review2")]
    for user in reviewers:
        access.set_member(workspace.id, owner, user.username, "reviewer")
    _, token = access.issue(workspace.pk, owner, "ci", "submit", 2)
    key, old, ok = actions.examples()
    suite = reviews.register(workspace.pk, owner, name="test", reference=key.decode(), baseline=old.decode())
    common = dict(artifact=proofs.sha256_bytes(b"artifact"), suite_pin=suite.event.digest)
    body = {**common, "model": "qa", "suite_id": str(suite.id), "answers_csv": ok.decode()}
    transport = httpx.WSGITransport(app=application)

    def post(name):
        headers = {"Authorization": "Bearer " + token, "Idempotency-Key": name}
        with httpx.Client(transport=transport, base_url=settings.ORIGIN) as http:
            response = http.post("/api/v1/runs", json={**body, "build": name}, headers=headers)
            if response.status_code not in (200, 201):
                raise AssertionError((response.status_code, response.text[:140]))
            return response.status_code, proofs.unseal(response.json()["receipt"], settings.PUBLIC_KEY)[
                "resource"
            ]

    matching = race(8, lambda _: post("one"))
    assert sorted(x[0] for x in matching) == [200] * 7 + [201]
    assert len({x[1] for x in matching}) == 1
    different = race(8, lambda i: post("distinct-" + str(i)))
    assert all(x[0] == 201 for x in different)
    assert len({x[1] for x in different}) == 8
    assert Run.objects.count() == 9
    run = Run.objects.get(build="one")

    def decide(i):
        try:
            reviews.decide(
                workspace.pk,
                reviewers[i],
                run.id,
                run_pin=run.event.digest,
                action="approve",
                reason="accepted",
                ticket=f"CHG-{i}",
            )
        except access.Conflict:
            return "closed"
        return "approved"

    assert sorted(race(2, decide)) == ["approved", "closed"]
    sdk = client.Client(settings.ORIGIN, token, settings.PUBLIC_KEY, transport=transport)

    def gate(_):
        return sdk.gate(**common, build="one", run_id=run.id)["body"]["allowed"]

    assert all(race(5, gate))
    reviews.decide(
        workspace.pk,
        owner,
        run.pk,
        run_pin=run.event.digest,
        action="revoke",
        reason="withdrawn",
        ticket="T3",
    )
    assert not any(race(5, gate))
    result = operations.inspect_workspace(workspace.pk)
    assert result["vault_records"] == 10
    assert sum(Event.objects.values_list("units", flat=True)) == 108
    print(
        "Concurrent HTTP retries, unique submissions, review race, gate revocation, metering and full replay passed."
    )


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Run without optimizations so assertions remain enabled.")
    with TemporaryDirectory() as temporary, storage(Path(temporary) / "keys"):
        django.setup()
        exercise()
