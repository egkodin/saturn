"""Create the deterministic CI admin account through the public API."""

from __future__ import annotations

import http.cookiejar
import json
import os
import urllib.error
import urllib.request


base_url = os.environ.get("PLAYWRIGHT_BASE_URL", "http://localhost").rstrip("/")
username = os.environ["E2E_ADMIN_USERNAME"]
password = os.environ["E2E_ADMIN_PASSWORD"]
email = os.environ.get("E2E_ADMIN_EMAIL", "e2e-admin@example.com")
cookies = http.cookiejar.CookieJar()
client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookies))

client.open(f"{base_url}/api/auth/csrf", timeout=10).read()
csrf = next(cookie.value for cookie in cookies if cookie.name == "saturn_csrf")
request = urllib.request.Request(
    f"{base_url}/api/auth/register",
    data=json.dumps(
        {
            "username": username,
            "email": email,
            "password": password,
            "display_name": "E2E Admin",
        }
    ).encode(),
    headers={
        "Content-Type": "application/json",
        "Origin": base_url,
        "X-CSRF-Token": csrf,
    },
    method="POST",
)
try:
    with client.open(request, timeout=10) as response:
        if response.status != 201:
            raise SystemExit(f"Admin registration returned HTTP {response.status}")
except urllib.error.HTTPError as exc:
    if exc.code != 409:
        raise

print(f"E2E account @{username} is ready")
