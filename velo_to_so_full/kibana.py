# Copyright 2026 Roman Nester
# SPDX-License-Identifier: Apache-2.0
"""Kibana's detection rules over its HTTP API, for rule_sync.py.

Security Onion puts its own login in front of Kibana. It has a login for
programs too, so no SSH tunnel or open port 5601 is needed: log in there, then
send the session token along with Kibana's own login. A Kibana that answers
directly (e.g. through a tunnel) works as well."""
import base64
import http.client
import ipaddress
import json
import ssl
import urllib.error
import urllib.parse
import urllib.request

TIMEOUT = 20  # seconds for one request
PAGE = 100    # rules per request
SO_LOGIN = "/auth/self-service/login"


class KibanaError(Exception):
    """A message for the user; never holds the password or the session token."""


class KibanaUnreachable(KibanaError):
    """No answer. After a write it isn't known whether Kibana did it."""


def kibana_url(values: dict) -> str:
    """The kibana_url setting, or Security Onion's Kibana on the Elasticsearch host."""
    if values.get("kibana_url"):
        return values["kibana_url"].rstrip("/")
    host = urllib.parse.urlsplit(values.get("es_url") or "").hostname
    if not host:
        raise KibanaError("no Kibana address: set kibana_url (--kibana-url)")
    return f"https://[{host}]/kibana" if ":" in host else f"https://{host}/kibana"


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the login to another address."""

    def redirect_request(self, *args, **kwargs):
        return None


class Kibana:
    """Use as a context manager: logs in on entry, logs out on exit."""

    def __init__(self, url: str, user: str, password: str, verify_certs: bool = True):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise KibanaError("the Kibana address must look like https://host/kibana")
        if parts.username or parts.password:
            raise KibanaError("don't put a user or password in the Kibana address")
        if parts.scheme == "http" and not _is_loopback(parts.hostname):
            raise KibanaError(f"{url} isn't encrypted: the password would be readable on the network. Use https://")
        self.url = url.rstrip("/")
        self._origin = f"{parts.scheme}://{parts.netloc}"
        self._user, self._password = user, password
        self._session = None  # Security Onion's session token
        tls = ssl.create_default_context()
        if not verify_certs:
            tls.check_hostname = False
            tls.verify_mode = ssl.CERT_NONE
        self._opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=tls))

    def __enter__(self):
        self.login()
        return self

    def __exit__(self, *exc_info):
        self.close()

    def _send(self, method: str, url: str, body=None, headers=None):
        """(status, headers, parsed JSON or {}) of one request."""
        request = urllib.request.Request(url, method=method, headers={"Accept": "application/json", **(headers or {})})
        if body is not None:
            request.data = json.dumps(body).encode()
            request.add_header("Content-Type", "application/json")
        try:
            try:
                response = self._opener.open(request, timeout=TIMEOUT)
            except urllib.error.HTTPError as exc:
                response = exc  # an answer too, with its status and body
            with response:
                status, answer_headers, raw = response.status, response.headers, response.read()
        except (OSError, http.client.HTTPException) as exc:
            reason = getattr(exc, "reason", None) or exc
            raise KibanaUnreachable(f"cannot connect to {self._origin}: {reason}") from None
        try:
            data = json.loads(raw)
        except ValueError:
            data = {}
        return status, answer_headers, data if isinstance(data, dict) else {}

    def login(self) -> None:
        status, headers, _ = self._send("GET", f"{self.url}/api/status")
        if status == 200:
            return  # no Security Onion in front
        if SO_LOGIN not in (headers.get("Location") or ""):
            raise KibanaError(f"{self.url} doesn't look like Kibana (status {status})")
        status, _, flow = self._send("GET", f"{self._origin}{SO_LOGIN}/api")
        if status != 200 or not flow.get("id"):
            raise KibanaError(f"Security Onion's login didn't start (status {status})")
        query = urllib.parse.urlencode({"flow": flow["id"]})
        status, _, answer = self._send("POST", f"{self._origin}{SO_LOGIN}?{query}", {
            "method": "password", "identifier": self._user, "password": self._password})
        if status == 429:
            raise KibanaError("Security Onion refused the login: too many attempts, wait a minute")
        if status in (400, 401):
            raise KibanaError("Security Onion rejected the user or password")
        if status != 200 or not answer.get("session_token"):
            raise KibanaError(f"Security Onion's login failed (status {status})")
        self._session = answer["session_token"]

    def close(self) -> None:
        """Log out. A failure is ignored: the session expires by itself."""
        token, self._session = self._session, None
        if token:
            try:
                self._send("DELETE", f"{self._origin}/auth/self-service/logout/api", {"session_token": token})
            except KibanaError:
                pass

    def _api(self, method: str, path: str, body=None, missing_ok=False) -> dict:
        login = base64.b64encode(f"{self._user}:{self._password}".encode()).decode()
        headers = {"Authorization": f"Basic {login}", "kbn-xsrf": "true"}
        if self._session:
            headers["X-Session-Token"] = self._session
        status, _, data = self._send(method, self.url + path, body, headers)
        if status == 200:
            return data
        if missing_ok and status in (403, 404):
            return {}
        if 300 <= status < 400:
            raise KibanaError("Security Onion didn't accept the session (an account with a second factor "
                              "isn't supported)")
        if status == 401:
            raise KibanaError("Kibana rejected the user or password")
        if status == 403:
            raise KibanaError(f"user {self._user} has no rights for detection rules in Kibana")
        error = KibanaUnreachable if status in (502, 503, 504) else KibanaError  # a proxy that got no answer
        raise error(f"Kibana answered {status}: {data.get('message') or 'no message'}")

    def find_rules(self) -> list:
        """Every rule a person made, as Kibana's dicts; Elastic's prebuilt ones are left out."""
        rules, page = {}, 1
        while True:
            query = urllib.parse.urlencode({"page": page, "per_page": PAGE,
                                            "filter": "alert.attributes.params.immutable: false"})
            found = self._api("GET", f"/api/detection_engine/rules/_find?{query}")
            batch = found.get("data") or []
            rules.update((rule["id"], rule) for rule in batch)
            if not batch or page * PAGE >= found.get("total", 0):
                return list(rules.values())
            page += 1

    def data_view(self, view_id: str) -> tuple:
        """(index patterns, whether it has runtime fields) of a data view; no patterns if it can't be read."""
        path = f"/api/data_views/data_view/{urllib.parse.quote(view_id, safe='')}"
        view = self._api("GET", path, missing_ok=True).get("data_view") or {}
        patterns = [part.strip() for part in (view.get("title") or "").split(",")]
        return [part for part in patterns if part], bool(view.get("runtimeFieldMap"))

    def create_rule(self, rule: dict) -> dict:
        return self._api("POST", "/api/detection_engine/rules", rule)

    def change_rule(self, rule: dict) -> dict:
        """Change the fields given; Kibana keeps the others, e.g. alert actions and exceptions."""
        return self._api("PATCH", "/api/detection_engine/rules", rule)
