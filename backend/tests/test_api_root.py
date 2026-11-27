from fastapi.testclient import TestClient

from app.main import app


def test_root_reports_api_health_and_docs_links():
    response = TestClient(app).get("/")

    assert response.status_code == 200
    assert response.json() == {
        "service": "Aurum Simulator",
        "status": "ok",
        "health": "/api/health",
        "docs": "/docs",
    }


def test_favicon_has_no_not_found_response():
    response = TestClient(app).get("/favicon.ico")

    assert response.status_code == 204
