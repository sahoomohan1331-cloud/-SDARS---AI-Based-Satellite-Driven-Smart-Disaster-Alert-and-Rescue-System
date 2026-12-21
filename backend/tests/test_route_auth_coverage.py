"""Introspection guard: every mutating HTTP route must declare auth or an explicit allowlist entry."""

from api.server import app

_AUTH_DEPS = {"require_operator", "require_admin"}

# Explicitly reviewed non-operator/admin mutating endpoints.
# Adding any new POST/PUT/DELETE/PATCH route without auth will fail this test.
_ALLOWLIST = {
    # Auth bootstrap
    ("POST", "/login"),
    ("POST", "/verify"),
    # Public read-only compute endpoints using POST for JSON payloads
    ("POST", "/api/predict"),
    ("POST", "/api/command/impact"),
    ("POST", "/api/evacuation/plan"),
    ("POST", "/api/routes/analyze"),
    ("POST", "/api/routes/find"),
    # Public citizen crowd-report intake
    ("POST", "/api/crowd/report"),
    # Synthetic demo endpoints gated behind DEMO_MODE=true (HTTP 501 otherwise)
    ("POST", "/api/satellite/imagery"),
    ("POST", "/api/satellite/ndvi"),
    ("POST", "/api/satellite/thermal"),
    ("POST", "/api/satellite/timeseries"),
    ("POST", "/api/satellite/compare"),
}


def _iter_routes(routes):
    for route in routes:
        if getattr(route, "methods", None):
            yield route
        orig = getattr(route, "original_router", None)
        if orig is not None:
            yield from _iter_routes(getattr(orig, "routes", ()))


def _collect_dep_names(dependant, out=None):
    if out is None:
        out = set()
    call = getattr(dependant, "call", None)
    if call is not None:
        out.add(getattr(call, "__name__", repr(call)))
    for sub in getattr(dependant, "dependencies", ()) or ():
        _collect_dep_names(sub, out)
    return out


def test_every_mutating_route_has_auth_or_explicit_allowlist():
    unprotected = []
    for route in _iter_routes(app.routes):
        mutating_methods = sorted(
            m for m in (route.methods or set()) if m in {"POST", "PUT", "DELETE", "PATCH"}
        )
        if not mutating_methods:
            continue
        dep_names = _collect_dep_names(getattr(route, "dependant", None))
        has_auth = bool(dep_names & _AUTH_DEPS)
        for method in mutating_methods:
            if not has_auth and (method, route.path) not in _ALLOWLIST:
                unprotected.append(f"{method} {route.path} (deps={sorted(dep_names)})")

    assert unprotected == [], (
        "Mutating route(s) missing require_operator/require_admin and not allowlisted: "
        + ", ".join(unprotected)
    )
