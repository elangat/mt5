from fastapi.testclient import TestClient

from app.main import app


def test_root_reports_api_health_and_docs_links():
    response = TestClient(app).get("/")

    assert response.status_code == 200
    assert response.json() == {
        "service": "Meta Trader Ghost",
        "status": "ok",
        "health": "/api/health",
        "docs": "/docs",
    }


def test_favicon_has_no_not_found_response():
    response = TestClient(app).get("/favicon.ico")

    assert response.status_code == 204


def test_market_websocket_stream_sends_quote():
    with TestClient(app).websocket_connect("/ws") as websocket:
        quote = websocket.receive_json()

    assert quote["symbol"] == "XAUUSD"
    assert quote["provider"] == "DEMONSTRATION"
