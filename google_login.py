"""Google OpenID Connect for the single personal Web owner."""
import base64
from collections import OrderedDict
from functools import partial
import hashlib
import os
import re
import secrets
import time
from urllib.parse import urlencode

from cryptography.fernet import Fernet
from google.auth.transport.requests import Request
from google.oauth2 import id_token
import requests


CALLBACK = "/auth/google/callback"
COOKIE = "__Host-workspace-google-"
LIFETIME = 300


class GoogleLogin:
    def __init__(self, origin):
        self.client = os.getenv("WORKSPACE_GOOGLE_CLIENT_ID", "")
        self.secret = os.getenv("WORKSPACE_GOOGLE_CLIENT_SECRET", "")
        self.owner = os.getenv("WORKSPACE_GOOGLE_OWNER_EMAIL", "").lower()
        self.redirect = origin + CALLBACK
        self.cipher = Fernet(Fernet.generate_key())
        self.consumed = OrderedDict()
        if any((self.client, self.secret, self.owner)) and not (
            re.fullmatch(r"[a-zA-Z0-9_-]+\.apps\.googleusercontent\.com", self.client)
            and self.secret.strip() and re.fullmatch(r"[a-z0-9.]+@gmail\.com", self.owner)
        ):
            raise ValueError("Set all three Google sign-in variables for a single Gmail owner, or omit them all.")

    def begin(self):
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        proof = self.cipher.encrypt(f"{state}.{nonce}.{verifier}".encode()).decode()
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        query = urlencode(dict(client_id=self.client, redirect_uri=self.redirect, response_type="code",
                               scope="openid email", prompt="select_account", state=state, nonce=nonce,
                               code_challenge=challenge, code_challenge_method="S256"))
        return COOKIE + state, proof, "https://accounts.google.com/o/oauth2/v2/auth?" + query

    def consume(self, cookies, query):
        states = query.getlist("state")
        if len(states) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{43}", states[0]):
            raise PermissionError
        name = COOKIE + states[0]
        if name not in cookies or states[0] in self.consumed:
            raise PermissionError
        state, nonce, verifier = self.cipher.decrypt(cookies[name].encode(), ttl=LIFETIME).decode().split(".")
        if state != states[0]:
            raise PermissionError
        codes = query.getlist("code")
        if "error" in query or len(codes) != 1 or not 0 < len(codes[0]) <= 2048:
            raise PermissionError
        now = time.time()
        while self.consumed and next(iter(self.consumed.values())) < now:
            self.consumed.popitem(last=False)
        self.consumed[state] = now + LIFETIME
        return name, codes[0], nonce, verifier

    def verify(self, code, nonce, verifier):
        with requests.Session() as session:
            result = session.post("https://oauth2.googleapis.com/token", timeout=8, allow_redirects=False,
                                  data=dict(grant_type="authorization_code", code=code, client_id=self.client,
                                            client_secret=self.secret, redirect_uri=self.redirect, code_verifier=verifier))
            if result.status_code != 200:
                raise PermissionError
            fetch = partial(Request(session), timeout=8, allow_redirects=False)
            claims = id_token.verify_oauth2_token(result.json()["id_token"], fetch, audience=self.client)
        if (claims.get("nonce") != nonce or claims.get("email_verified") is not True
                or not claims.get("sub") or claims.get("azp", self.client) != self.client
                or claims.get("email", "").lower() != self.owner):
            raise PermissionError
