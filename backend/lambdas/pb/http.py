"""HTTP helpers for API Gateway (HTTP API, payload v2).

Privacy rule: nothing here logs request bodies, headers or tokens.
"""
import json
import os

ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "")  # the extension's origin; never "*"


class HttpError(Exception):
    def __init__(self, status: int, message: str, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code  # stable machine-readable reason, for clients that act on it


def respond(status: int, body: dict) -> dict:
    headers = {
        "content-type": "application/json",
        "cache-control": "no-store",
        "x-content-type-options": "nosniff",
    }
    if ALLOWED_ORIGIN:
        headers["access-control-allow-origin"] = ALLOWED_ORIGIN
    return {
        "statusCode": status,
        "headers": headers,
        "body": json.dumps(body, default=str),
    }


def body(event: dict, max_bytes: int = 32_000) -> dict:
    raw = event.get("body") or "{}"
    if len(raw) > max_bytes:
        raise HttpError(413, "Request too large.")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise HttpError(400, "Invalid JSON.")
    if not isinstance(data, dict):
        raise HttpError(400, "Expected a JSON object.")
    return data


def user_id(event: dict) -> str:
    claims = (event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}) or {}).get("claims", {})
    sub = claims.get("sub")
    if not sub:
        raise HttpError(401, "Sign in first.")
    return sub


def user_name(event: dict) -> str:
    """Cognito username from the access token (with email sign-in it's a random id, same as sub)."""
    claims = (event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}) or {}).get("claims", {})
    name = claims.get("username") or claims.get("cognito:username") or claims.get("sub")
    if not name:
        raise HttpError(401, "Sign in first.")
    return name


def handler_wrapper(fn):
    def wrapped(event, context):
        try:
            return respond(200, fn(event, context))
        except HttpError as e:
            return respond(e.status, {"error": e.message, **({"code": e.code} if e.code else {})})
        except Exception as e:  # log the type only, never the payload
            print(f"unhandled {type(e).__name__}")
            return respond(500, {"error": "Something went wrong. Try again."})
    return wrapped
