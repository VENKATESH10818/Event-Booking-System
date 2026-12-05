import uuid

API = "/api/v1"


def _unique_email():
    return f"user-{uuid.uuid4().hex[:10]}@example.com"


def _register(client, email=None, password="SuperSecret1!", role="customer", name="Test User"):
    return client.post(
        f"{API}/auth/register",
        json={
            "email": email or _unique_email(),
            "password": password,
            "full_name": name,
            "role": role,
        },
    )


def _login(client, email, password):
    return client.post(f"{API}/auth/login", json={"email": email, "password": password})


class TestRegistration:
    def test_register_customer_success(self, client):
        email = _unique_email()
        res = _register(client, email=email, role="customer")
        assert res.status_code == 201
        body = res.json()
        assert body["email"] == email
        assert body["role"] == "customer"
        # No sensitive fields exposed
        assert "hashed_password" not in body
        assert "password" not in body

    def test_register_organizer_success(self, client):
        res = _register(client, role="organizer")
        assert res.status_code == 201
        assert res.json()["role"] == "organizer"

    def test_duplicate_email_rejected(self, client):
        email = _unique_email()
        assert _register(client, email=email).status_code == 201
        res = _register(client, email=email)
        assert res.status_code == 409
        assert res.json()["error"]["code"] == "conflict"

    def test_invalid_email_rejected(self, client):
        res = _register(client, email="not-an-email")
        assert res.status_code == 422
        assert res.json()["error"]["code"] == "validation_error"

    def test_short_password_rejected(self, client):
        res = _register(client, password="short")
        assert res.status_code == 422


class TestLogin:
    def test_login_success_returns_jwt(self, client):
        email = _unique_email()
        _register(client, email=email, password="SuperSecret1!")
        res = _login(client, email, "SuperSecret1!")
        assert res.status_code == 200
        body = res.json()
        assert body["token_type"] == "bearer"
        assert body["access_token"]
        assert body["expires_in"] > 0
        assert body["user"]["email"] == email

    def test_login_wrong_password(self, client):
        email = _unique_email()
        _register(client, email=email)
        res = _login(client, email, "WrongPassword1!")
        assert res.status_code == 401
        assert res.json()["error"]["code"] == "authentication_failed"

    def test_login_unknown_user(self, client):
        res = _login(client, _unique_email(), "SuperSecret1!")
        assert res.status_code == 401

    def test_oauth2_form_login(self, client):
        email = _unique_email()
        _register(client, email=email, password="SuperSecret1!")
        res = client.post(
            f"{API}/auth/token",
            data={"username": email, "password": "SuperSecret1!"},
        )
        assert res.status_code == 200
        assert res.json()["access_token"]


class TestJwtAuth:
    def _auth_user(self, client, role="customer"):
        email = _unique_email()
        _register(client, email=email, role=role)
        token = _login(client, email, "SuperSecret1!").json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    def test_me_with_valid_token(self, client):
        headers = self._auth_user(client)
        res = client.get(f"{API}/auth/me", headers=headers)
        assert res.status_code == 200
        assert "email" in res.json()

    def test_me_without_token_rejected(self, client):
        res = client.get(f"{API}/auth/me")
        assert res.status_code == 401

    def test_me_with_invalid_token_rejected(self, client):
        res = client.get(
            f"{API}/auth/me", headers={"Authorization": "Bearer not-a-real-token"}
        )
        assert res.status_code == 401
