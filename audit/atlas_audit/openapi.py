"""Versioned machine API for client generation. Exportable without a server, secrets or database."""

import json

from . import __version__, proofs, rules
from .engine.guard import calls, policy
from .engine.review import actions, contract

TEXT = {"type": "string"}
FLAG = {"type": "boolean"}
NUMBER = {"type": "integer", "minimum": 0, "maximum": 2**53 - 1}
DATE = {**TEXT, "format": "date-time"}
IDENTIFIER = {**TEXT, "pattern": "^" + contract.IDENTIFIER.pattern + "$"}
DIGEST = {**TEXT, "pattern": "^" + contract.DIGEST.pattern + "$"}
UUID = {**TEXT, "format": "uuid", "pattern": "^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$"}
NONCE = {**IDENTIFIER, "minLength": 16, "description": "A new random challenge for every attempt."}


def obj(**fields):
    return {"type": "object", "additionalProperties": False, "properties": fields, "required": list(fields)}


def ref(name):
    return {"$ref": "#/components/schemas/" + name}


def nullable(value):
    return {"anyOf": [value, {"type": "null"}]}


def choice(*values):
    return {**TEXT, "enum": list(values)}


def array(item, maximum, minimum=0):
    return {"type": "array", "items": item, "maxItems": maximum, "minItems": minimum}


def signed(**fields):
    return obj(
        body=obj(workspace=UUID, at=DATE, **fields),
        sha256=DIGEST,
        key=DIGEST,
        signature={**TEXT, "pattern": "^[A-Za-z0-9+/]{86}==$"},
    )


def event(kind, data):
    return signed(
        schema=choice(proofs.EVENT),
        sequence={**NUMBER, "minimum": 1},
        previous=DIGEST,
        actor=TEXT,
        kind=kind,
        resource=UUID,
        data=data,
        units=NUMBER,
    )


def proposals():
    argument = {
        **TEXT,
        "maxLength": 4096,
        "contentMediaType": "application/json",
        "description": "JSON string containing exactly evidence_id and template_id, both opaque IDs.",
    }
    function = obj(name=choice(calls.NAME), arguments=argument)
    response = obj(type=choice("function_call"), call_id=IDENTIFIER, **function["properties"])
    response["properties"].update(
        status=choice("completed"), id={**TEXT, "pattern": "^" + calls.ITEM_ID.pattern + "$"}
    )
    formats = {
        "responses": response,
        "chat": obj(type=choice("function"), id=IDENTIFIER, function=function),
        "messages": obj(
            type=choice("tool_use"),
            id=IDENTIFIER,
            name=choice(calls.NAME),
            input=obj(evidence_id=IDENTIFIER, template_id=IDENTIFIER),
        ),
    }
    optional = {"anyOf": [IDENTIFIER, choice("")]}
    item = obj(**{k: IDENTIFIER if k == "request_id" else optional for k in policy.REQUEST.split()})
    inputs = [obj(schema=choice("atlas.support-requests/v1"), requests=array(item, policy.MAX_ROWS, 1))]
    for style, call in formats.items():
        binding = obj(case_id=IDENTIFIER, recipient_id=IDENTIFIER, call=call)
        inputs.append(
            obj(
                schema=choice(calls.SCHEMA),
                workspace=IDENTIFIER,
                format=choice(style),
                calls=array(binding, policy.MAX_ROWS, 1),
            )
        )
    return {"oneOf": inputs}


def schemas():
    build = dict(build=IDENTIFIER, artifact=DIGEST, suite_pin=DIGEST)
    submission = dict(**build, suite_id=UUID, model=IDENTIFIER)
    answers = {
        **TEXT,
        "minLength": 1,
        "maxLength": contract.MAX_FILE,
        "description": f"UTF-8 CSV up to 2 MiB and {actions.MAX_CASES} cases. Header case_id,action,evidence_id.",
    }
    receipt = dict(sponsor=TEXT, request_sha256=DIGEST, idempotency=DIGEST)
    result = obj(
        policy_sha256=DIGEST,
        answers_sha256=DIGEST,
        outcomes_sha256=DIGEST,
        metrics=obj(cases=NUMBER, **dict.fromkeys(rules.FINDINGS, NUMBER)),
        changes=nullable(obj(**dict.fromkeys(rules.TRANSITIONS, NUMBER))),
        failed=array(choice(*actions.FAILURES, "regression"), len(actions.FAILURES) + 1),
        status=choice("HOLD", "PENDING"),
    )
    counts = obj(
        requests=NUMBER,
        blocked=NUMBER,
        outcomes_sha256=DIGEST,
        reasons={"type": "object", "propertyNames": choice(*policy.REASONS), "additionalProperties": NUMBER},
    )
    outcome = obj(
        request_id=IDENTIFIER,
        status=choice("IN_REVIEW", "BLOCKED"),
        reasons=array(choice(*policy.REASONS), len(policy.REASONS)),
    )
    screening = obj(
        **receipt,
        catalog_pin=DIGEST,
        as_of={**TEXT, "format": "date"},
        projection_sha256=DIGEST,
        result=counts,
    )
    draft = obj(
        request_id=IDENTIFIER,
        case_id=IDENTIFIER,
        recipient_id=IDENTIFIER,
        template_id=IDENTIFIER,
        template_sha256=DIGEST,
        evidence_id=IDENTIFIER,
    )
    return {
        "Error": obj(error=TEXT, message=TEXT, request_id=TEXT),
        "SubmitBuild": obj(**submission, answers_csv=answers),
        "BuildReceipt": event(choice("run.submitted"), obj(**receipt, **submission, result=result)),
        "BuildReply": obj(created=FLAG, receipt=ref("BuildReceipt")),
        "CheckBuild": obj(**build, run_id=UUID, nonce=NONCE),
        "Gate": signed(
            **build,
            schema=choice("atlas.audit/gate/v1"),
            nonce=NONCE,
            run=UUID,
            run_pin=DIGEST,
            status=choice(
                "PENDING", "HOLD", "REJECTED", "APPROVED", "EXPIRED", "REVOKED", "PURGED", "RETIRED", "PAUSED"
            ),
            allowed=FLAG,
            example=FLAG,
            head=DIGEST,
            valid_until=nullable(DATE),
            decision_pin=nullable(DIGEST),
        ),
        "Proposals": proposals(),
        "SubmitScreening": obj(catalog_pin=DIGEST, proposals=ref("Proposals")),
        "ScreeningReceipt": event(choice("screening.checked"), screening),
        "ScreeningReply": obj(
            created=FLAG,
            receipt=ref("ScreeningReceipt"),
            outcomes=array(outcome, policy.MAX_ROWS, 1),
        ),
        "CheckDrafts": obj(catalog_pin=DIGEST, screening_id=UUID, nonce=NONCE),
        "Drafts": signed(
            schema=choice("atlas.audit/drafts/v1"),
            nonce=NONCE,
            screening=UUID,
            screening_pin=DIGEST,
            catalog_pin=DIGEST,
            head=DIGEST,
            example=FLAG,
            references=array(draft, policy.MAX_ROWS),
            status=choice("PENDING", "BLOCKED", "REVIEWED", "EXPIRED", "REVOKED", "PURGED", "PAUSED"),
        ),
        "ReadHistory": obj(workspace=UUID, after=NUMBER, previous=DIGEST, through=NUMBER, nonce=NONCE),
        "Event": event(TEXT, {"type": "object", "additionalProperties": True}),
        "Checkpoint": signed(
            schema=choice(proofs.CHECKPOINT), nonce=NONCE, sequence=NUMBER, head=DIGEST, last_event=DATE
        ),
        "Page": obj(events=array(ref("Event"), proofs.PAGE_SIZE), checkpoint=ref("Checkpoint")),
    }


def response(detail, schema, media="application/json"):
    return {"description": detail, "content": {media: {"schema": schema}}}


def operation(name, scope, title, request=None, reply=None, *, create=False):
    ok = (
        response("Signed result", ref(reply)) if reply else response("Prometheus metrics", TEXT, "text/plain")
    )
    responses = {"200": ok, "default": {"$ref": "#/components/responses/Problem"}}
    details = {
        "operationId": name,
        "summary": title,
        "security": [{"credential": []}],
        "description": f"Requires a {scope} credential. Verify signed responses before using the result.",
        "x-atlas-scope": scope,
        "responses": responses,
    }
    if create:
        details["parameters"] = [
            {
                "in": "header",
                "name": "Idempotency-Key",
                "required": True,
                "schema": IDENTIFIER,
                "description": "Reuse with identical input and credential on retry.",
            }
        ]
        responses["201"] = {**ok, "description": "Created"}
        responses["200"] = {**ok, "description": "Idempotent retry"}
    if request:
        details["requestBody"] = {
            "required": True,
            "x-atlas-max-bytes": 8 * 1024 * 1024 if create else 4096,
            "content": {"application/json": {"schema": ref(request)}},
        }
    return {"post" if request else "get": details}


def health(name):
    replies = {"200": response("Healthy", obj(status=choice(name)))}
    if name == "ready":
        replies["503"] = response("Unavailable", obj(status=choice("unavailable")))
    return {"get": {"operationId": name, "summary": f"Check {name} status", "responses": replies}}


def document():
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "ATLAS Audit",
            "version": __version__,
            "description": (
                "Server-to-server API. Use uncompressed UTF-8 JSON without duplicate keys or query parameters. "
                "HTTP success alone never permits deployment or sending. Use the SDK to verify the pinned key, "
                "challenge, freshness, artifact, policy and decision. Keep bearer credentials outside the model."
            ),
        },
        "paths": {
            "/api/v1/runs": operation(
                "submitBuild", "submit", "Evaluate a build", "SubmitBuild", "BuildReply", create=True
            ),
            "/api/v1/gate": operation(
                "checkRelease",
                "submit",
                "Check the exact artifact immediately before release",
                "CheckBuild",
                "Gate",
            ),
            "/api/v1/screenings": operation(
                "screenProposals",
                "screen",
                "Screen proposed support actions",
                "SubmitScreening",
                "ScreeningReply",
                create=True,
            ),
            "/api/v1/drafts": operation(
                "checkDrafts",
                "screen",
                "Get reviewed references for local drafts only",
                "CheckDrafts",
                "Drafts",
            ),
            "/api/v1/history": operation(
                "readHistory", "archive", "Read a signed page of events", "ReadHistory", "Page"
            ),
            "/api/v1/metrics": operation("metrics", "observe", "Read workspace counters"),
            "/health/live": health("live"),
            "/health/ready": health("ready"),
        },
        "components": {
            "securitySchemes": {"credential": {"type": "http", "scheme": "bearer"}},
            "schemas": schemas(),
            "responses": {
                "Problem": response("Request refused. Stop and reconcile using request_id.", ref("Error"))
            },
        },
    }


def export():
    return (json.dumps(document(), indent=2, sort_keys=True) + "\n").encode("utf-8")
