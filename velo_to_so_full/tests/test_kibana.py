import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import kibana
from kibana import Kibana, KibanaError, KibanaUnreachable, kibana_url

GOOD = "Basic " + base64.b64encode(b"u@x:secret-pw").decode()


class Server(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.calls = []
        self.security_onion = True
        self.login_status = 200
        self.api_status = 200
        self.views = {}
        self.rules = [{"id": str(n), "rule_id": f"r{n}", "name": f"rule {n}"} for n in range(3)]

    @property
    def origin(self):
        return f"http://127.0.0.1:{self.server_port}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, status, data, **headers):
        body = json.dumps(data).encode()
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        server = self.server
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
        server.calls.append((self.command, self.path, body, dict(self.headers)))
        if self.path.startswith("/auth/self-service/login/api"):
            return self.answer(200, {"id": "flow1"})
        if self.path.startswith("/auth/self-service/login"):
            return self.answer(server.login_status, {"session_token": "secret-token"})
        if self.path.startswith("/auth/self-service/logout"):
            return self.answer(200, {})
        if server.security_onion and self.headers.get("X-Session-Token") != "secret-token":
            return self.answer(302, {}, Location="/auth/self-service/login/browser")
        if self.path == "/kibana/api/status":
            return self.answer(200, {})
        if self.headers.get("Authorization") != GOOD:
            return self.answer(401, {})
        if server.api_status != 200:
            return self.answer(server.api_status, {"message": "boom"}, Location="http://elsewhere.invalid/")
        if "/api/data_views/data_view/" in self.path:
            view = server.views.get(self.path.rsplit("/", 1)[1])
            return self.answer(200, {"data_view": view}) if view else self.answer(404, {"message": "not found"})
        if self.command in ("POST", "PATCH"):
            return self.answer(200, {"id": "new", **body})
        page = int(self.path.split("page=")[1].split("&")[0])
        start = (page - 1) * kibana.PAGE
        self.answer(200, {"total": len(server.rules), "data": server.rules[start:start + kibana.PAGE]})

    do_GET = do_POST = do_PATCH = do_DELETE = handle_any


@pytest.fixture
def server():
    server = Server()
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    yield server
    server.shutdown()
    thread.join()
    server.server_close()


def connect(server, password="secret-pw"):
    return Kibana(f"{server.origin}/kibana", "u@x", password)


def paths(server):
    return [f"{method} {path.split('?')[0]}" for method, path, _, _ in server.calls]


def test_logs_in_through_security_onion_and_out_again(server):
    with connect(server) as client:
        assert [rule["name"] for rule in client.find_rules()] == ["rule 0", "rule 1", "rule 2"]
    assert paths(server) == [
        "GET /kibana/api/status", "GET /auth/self-service/login/api", "POST /auth/self-service/login",
        "GET /kibana/api/detection_engine/rules/_find", "DELETE /auth/self-service/logout/api"]
    assert "Authorization" not in server.calls[0][3]  # the first request goes out without the login


def test_a_kibana_without_security_onion_needs_no_session(server):
    server.security_onion = False
    with connect(server) as client:
        assert len(client.find_rules()) == 3
    assert not any("/auth/" in path for path in paths(server))


def test_reads_a_data_view(server):
    server.views = {"a%2Fb": {"title": "logs-a*, logs-b*", "runtimeFieldMap": {}},
                    "r": {"title": "logs-*", "runtimeFieldMap": {"x": {"type": "keyword"}}}}
    with connect(server) as client:
        assert client.data_view("a/b") == (["logs-a*", "logs-b*"], False)
        assert client.data_view("r") == (["logs-*"], True)
        assert client.data_view("gone") == ([], False)


def test_reads_every_page(server, monkeypatch):
    monkeypatch.setattr(kibana, "PAGE", 2)
    with connect(server) as client:
        assert len(client.find_rules()) == 3
    assert paths(server).count("GET /kibana/api/detection_engine/rules/_find") == 2


@pytest.mark.parametrize("status, message", [
    (400, "rejected the user or password"), (429, "too many attempts"), (500, "login failed")])
def test_a_failed_login_is_not_repeated(server, status, message):
    server.login_status = status
    with pytest.raises(KibanaError, match=message) as info:
        connect(server).login()
    assert paths(server).count("POST /auth/self-service/login") == 1
    assert "secret" not in str(info.value)


@pytest.mark.parametrize("status, message", [
    (302, "second factor"), (403, "no rights"), (500, "Kibana answered 500: boom")])
def test_api_errors_are_explained_and_still_log_out(server, status, message):
    server.api_status = status
    with pytest.raises(KibanaError, match=message) as info:
        with connect(server) as client:
            client.find_rules()
    assert paths(server)[-1] == "DELETE /auth/self-service/logout/api"
    assert "secret" not in str(info.value)


def test_kibana_can_reject_what_security_onion_accepted(server):
    with pytest.raises(KibanaError, match="Kibana rejected"):
        with connect(server, "other-pw") as client:
            client.find_rules()


def test_a_server_that_is_down(server):
    client = Kibana("http://127.0.0.1:1/kibana", "u", "secret-pw")
    with pytest.raises(KibanaError, match="cannot connect to http://127.0.0.1:1"):
        client.login()


def test_something_that_is_not_kibana(server):
    with pytest.raises(KibanaError, match="doesn't look like Kibana"):
        server.security_onion = False
        Kibana(f"{server.origin}/other", "u", "p").login()


@pytest.mark.parametrize("url, message", [
    ("http://so.example/kibana", "isn't encrypted"), ("so.example", "must look like"),
    ("https://u:pw@so.example/kibana", "don't put a user")])
def test_unsafe_addresses_are_refused(url, message):
    with pytest.raises(KibanaError, match=message):
        Kibana(url, "u", "p")


def test_the_address_defaults_to_the_elasticsearch_host():
    assert kibana_url({"kibana_url": None, "es_url": "https://so.example:9200"}) == "https://so.example/kibana"
    assert kibana_url({"kibana_url": "http://127.0.0.1:5601/", "es_url": "https://x"}) == "http://127.0.0.1:5601"
    with pytest.raises(KibanaError, match="kibana_url"):
        kibana_url({"kibana_url": None, "es_url": None})


@pytest.mark.parametrize("status, unknown", [(400, False), (409, False), (504, True)])
def test_a_refused_write_differs_from_one_without_an_answer(server, status, unknown):
    server.api_status = status
    with connect(server) as client:
        with pytest.raises(KibanaError) as info:
            client.create_rule({})
    assert isinstance(info.value, KibanaUnreachable) is unknown


def test_creates_and_changes_a_rule(server):
    with connect(server) as client:
        assert client.create_rule({"rule_id": "a", "name": "A"})["id"] == "new"
        assert client.change_rule({"rule_id": "a", "name": "B"})["name"] == "B"
    writes = [(method, path, body) for method, path, body, _ in server.calls if "/detection_engine/" in path]
    assert writes == [("POST", "/kibana/api/detection_engine/rules", {"rule_id": "a", "name": "A"}),
                      ("PATCH", "/kibana/api/detection_engine/rules", {"rule_id": "a", "name": "B"})]
