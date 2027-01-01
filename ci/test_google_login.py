import asyncio
from base64 import urlsafe_b64encode
from hashlib import sha256
import json
import os
import secrets
import time
from urllib.parse import parse_qs, urlsplit

from cryptography.fernet import InvalidToken
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from google.auth import crypt, jwt
import httpx
import pytest
import requests
from starlette.datastructures import QueryParams

import desk
import gateway
import google_login as google


def test_google_config_and_expiry(monkeypatch):
    for key in ("CLIENT_ID", "CLIENT_SECRET", "OWNER_EMAIL"):
        monkeypatch.delenv("WORKSPACE_GOOGLE_" + key, raising=False)
    assert not google.GoogleLogin("https://desk.example.org").client
    monkeypatch.setenv("WORKSPACE_GOOGLE_CLIENT_ID", "example.apps.googleusercontent.com")
    with pytest.raises(ValueError):
        google.GoogleLogin("https://desk.example.org")
    monkeypatch.setenv("WORKSPACE_GOOGLE_CLIENT_SECRET", secrets.token_urlsafe())
    monkeypatch.setenv("WORKSPACE_GOOGLE_OWNER_EMAIL", "owner@gmail.com")
    login = google.GoogleLogin("https://desk.example.org")
    name, proof, url = login.begin()
    state = parse_qs(urlsplit(url).query)["state"][0]
    others = [login.begin() for _ in range(300)]
    assert login.consume({name: proof}, QueryParams(state=state, code="first"))[1] == "first"
    for other, token, _ in others:
        login.consume({other: token}, QueryParams(state=other.removeprefix(google.COOKIE), code="another"))
    with pytest.raises(PermissionError):
        login.consume({name: proof}, QueryParams(state=state, code="replay"))
    name, proof, url = login.begin()
    state = parse_qs(urlsplit(url).query)["state"][0]
    deadline = time.time() + google.LIFETIME + 1
    monkeypatch.setattr(time, "time", lambda: deadline)
    with pytest.raises(InvalidToken):
        login.consume({name: proof}, QueryParams(state=state, code="expired"))


def test_google_owner_login(tmp_path, monkeypatch):
    origin = "https://desk.example.org"
    client = "example.apps.googleusercontent.com"
    key = secrets.token_urlsafe(32)
    monkeypatch.setenv("WORKSPACE_ORIGIN", origin)
    monkeypatch.setenv("WORKSPACE_OWNER_HASH", sha256(key.encode()).hexdigest())
    monkeypatch.setenv("WORKSPACE_DATA", str(tmp_path))
    monkeypatch.setenv("WORKSPACE_GOOGLE_CLIENT_ID", client)
    monkeypatch.setenv("WORKSPACE_GOOGLE_CLIENT_SECRET", secrets.token_urlsafe())
    monkeypatch.setenv("WORKSPACE_GOOGLE_OWNER_EMAIL", "owner@gmail.com")
    monkeypatch.delenv("RAILWAY_PROJECT_ID", raising=False)
    monkeypatch.setattr(desk, "LOCAL", tmp_path)
    monkeypatch.setattr(desk.runner, "DATA", tmp_path)
    private = rsa.generate_private_key(65537, 2048)
    signer = crypt.RSASigner(private, "test")
    public = private.public_key().public_bytes(serialization.Encoding.PEM,
                                                serialization.PublicFormat.SubjectPublicKeyInfo)
    claims, exchanges = {}, []

    def provider(session, method, url, **kwargs):
        assert kwargs["timeout"] == 8 and not kwargs["allow_redirects"]
        res = requests.Response()
        res.status_code = 200
        if method.upper() == "POST":
            assert url == "https://oauth2.googleapis.com/token"
            exchanges.append(kwargs["data"])
            body = {"id_token": jwt.encode(signer, claims).decode()}
        else:
            assert url == "https://www.googleapis.com/oauth2/v1/certs"
            body = {"test": public.decode()}
        res._content = json.dumps(body).encode()
        return res

    monkeypatch.setattr(requests.Session, "request", provider)

    async def run():
        transport = httpx.ASGITransport(app=gateway.create())
        headers = {"x-forwarded-proto": "https", "origin": origin, "x-desk": "1"}
        async with httpx.AsyncClient(transport=transport, base_url=origin, headers=headers) as user:
            assert 'id="google" type="button"' in (await user.get("/")).text
            assert (await user.post("/api/login", json={"key": key})).is_success
            assert (await user.post("/api/logout", json={})).is_success
            for override in ({"email": "other@gmail.com"}, {"email_verified": False}, {"email_verified": "true"}, {"nonce": "wrong"},
                             {"aud": "other"}, {"iss": "other"}, {"azp": "other"}, {"exp": 1}, {}):
                start = await user.post("/api/login", json={"method": "google"})
                assert "SameSite=lax" in start.headers["set-cookie"]
                target = urlsplit(start.json()["url"])
                assert target.netloc == "accounts.google.com" and target.scheme == "https"
                query = parse_qs(target.query)
                assert query["scope"] == ["openid email"] and query["code_challenge_method"] == ["S256"]
                assert query["redirect_uri"] == [origin + google.CALLBACK]
                claims.clear()
                now = int(time.time())
                claims.update(iss="https://accounts.google.com", sub="123", aud=client, nonce=query["nonce"][0],
                              iat=now, exp=now + 300, email="owner@gmail.com", email_verified=True)
                claims.update(override)
                params = {"code": "once", "state": query["state"][0]}
                name = google.COOKIE + params["state"]
                browser = user.cookies[name]
                user.cookies.clear()
                assert (await user.get(google.CALLBACK, params=params)).status_code == 403
                user.cookies.set(name, browser, domain="desk.example.org")
                second = await user.post("/api/login", json={"method": "google"})
                assert second.is_success and len(user.cookies) == 2
                assert (await user.get(google.CALLBACK, params=dict(params, state="wrong"))).status_code == 403
                result = await user.get(google.CALLBACK, params=params)
                assert len(exchanges) == 1
                data = exchanges.pop()
                assert data["code"] == "once" and data["redirect_uri"] == origin + google.CALLBACK
                digest = sha256(data["code_verifier"].encode()).digest()
                assert query["code_challenge"] == [urlsafe_b64encode(digest).decode().rstrip("=")]
                assert result.status_code == (403 if override else 200)
                assert (gateway.COOKIE in user.cookies) == (not override)
                user.cookies.set(name, browser, domain="desk.example.org")
                assert (await user.get(google.CALLBACK, params=params)).status_code == 403
                assert not exchanges
            assert (await user.post("/api/jobs", json={"action": "list"})).is_success
            await user.post("/api/logout", json={})
            release = asyncio.Event()
            original = gateway.run_in_threadpool

            async def slow_google(func, *args):
                if getattr(func, "__self__", None).__class__ is google.GoogleLogin:
                    await release.wait()
                    raise PermissionError
                return await original(func, *args)

            monkeypatch.setattr(gateway, "run_in_threadpool", slow_google)
            pending = []
            for _ in range(4):
                start = await user.post("/api/login", json={"method": "google"})
                state = parse_qs(urlsplit(start.json()["url"]).query)["state"][0]
                pending.append(asyncio.create_task(user.get(google.CALLBACK, params={"code": "slow", "state": state})))
            try:
                assert (await asyncio.wait_for(pending[-1], 1)).status_code == 503
                assert (await user.get("/health")).is_success
            finally:
                release.set()
                await asyncio.gather(*pending, return_exceptions=True)

    previous = os.umask(0o077)
    try:
        asyncio.run(run())
    finally:
        os.umask(previous)
