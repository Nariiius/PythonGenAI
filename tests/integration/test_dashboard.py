def test_dashboard_is_same_origin_and_uses_memory_only_token(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "autocomplete=\"off\"" in response.text
    assert "sessionStorage" not in response.text
    assert "/static/app.js" in response.text

    script = client.get("/static/app.js")
    assert script.status_code == 200
    assert "sessionStorage" not in script.text
    assert "textContent" in script.text
    assert 'model_assisted: "Gemini"' in script.text
    assert "Deterministic fallback" in script.text
    assert "Deterministic response" in script.text

    assert "deterministic money, limits and confirmations" in response.text

    stylesheet = client.get("/static/style.css")
    assert stylesheet.status_code == 200
    assert "@media" in stylesheet.text
