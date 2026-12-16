from dataclasses import replace

from fastapi.testclient import TestClient

from backend.app import (
    AppDependencies,
    app,
    create_app,
    default_dependencies,
    require_api_key,
    require_local_request,
)


class _FactStoreProbe:
    def list(self, *, session_id, limit):
        assert session_id == "isolated"
        assert limit == 1
        return []


def test_application_factory_preserves_public_routes_and_dependencies():
    dependencies = default_dependencies()
    fresh_app = create_app(dependencies)

    assert isinstance(dependencies, AppDependencies)
    assert fresh_app.state.dependencies is dependencies
    assert {route.path for route in fresh_app.routes} == {route.path for route in app.routes}
    assert "/command" in {route.path for route in fresh_app.routes}
    assert "/health" in {route.path for route in fresh_app.routes}


def test_application_factory_routes_use_injected_services():
    dependencies = replace(default_dependencies(), fact_store=_FactStoreProbe())
    fresh_app = create_app(dependencies)
    fresh_app.dependency_overrides[require_local_request] = lambda: None
    fresh_app.dependency_overrides[require_api_key] = lambda: None

    response = TestClient(fresh_app).get("/facts", params={"session_id": "isolated", "limit": 1})

    assert response.status_code == 200
    assert response.json() == {"facts": []}
