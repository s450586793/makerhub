"""Route authentication audit ensuring no private /api/* route lacks auth dependencies."""

from __future__ import annotations

from fastapi.routing import APIRoute

from makerhub.core.app import PUBLIC_API_PATHS, create_app
from makerhub.core.auth import AUTH_DEPENDENCY_MARKERS


def _calls(dependant):
    yield dependant.call
    for d in dependant.dependencies:
        yield from _calls(d)


def test_every_private_api_route_has_auth_dependency(test_settings):
    unprotected = []
    for route in create_app().routes:
        if not isinstance(route, APIRoute) or not route.path.startswith("/api/"):
            continue
        if route.path in PUBLIC_API_PATHS or route.path.startswith("/api/public/"):
            continue
        if not any(c in AUTH_DEPENDENCY_MARKERS for c in _calls(route.dependant)):
            unprotected.append(f"{sorted(route.methods)} {route.path}")
    assert unprotected == []
