#!/usr/bin/env python3
"""Create the limited user 'vopen' on a Wazuh indexer (the requests in USAGE.md).

Asks for the passwords; none is saved. Safe to run again: it then sets a new
password for the user.

    python3 tools/create_vopen_user.py https://<wazuh-server>:9200 /path/to/root-ca.pem
"""
import argparse
import base64
import getpass
import json
import ssl
import sys
import urllib.error
import urllib.request

parser = argparse.ArgumentParser(description="Create the limited user 'vopen' on a Wazuh indexer.")
parser.add_argument("url", help="indexer address, e.g. https://wazuh-server:9200")
parser.add_argument("ca_file", help="copy of the indexer's root-ca.pem")
args = parser.parse_args()
URL = args.url.rstrip("/")
if not URL.startswith("https://"):
    parser.error("the address must start with https://")
ROLE = {
    "cluster_permissions": ["cluster:monitor/main", "indices:data/write/bulk", "indices:admin/index_template/put"],
    "index_permissions": [{
        "index_patterns": ["logs-velociraptor.*", ".ds-logs-velociraptor.*"],
        "allowed_actions": [
            "indices:data/write/*", "indices:data/read/search*", "indices:data/read/count*", "indices:admin/get",
            "indices:admin/exists", "indices:admin/mappings/get", "indices:admin/mapping/put",
            "indices:admin/mapping/auto_put", "indices:admin/auto_create", "indices:admin/create",
            "indices:admin/data_stream/create", "indices:admin/refresh*", "indices:admin/rollover",
            "indices:monitor/stats"],
    }],
}
try:
    context = ssl.create_default_context(cafile=args.ca_file)
except OSError as problem:
    sys.exit(f"Cannot read the CA file {args.ca_file}: {problem}")


def call(method, path, user, password, body=None):
    request = urllib.request.Request(URL + path, method=method, data=json.dumps(body).encode() if body else None)
    request.add_header("Content-Type", "application/json")
    request.add_header("Authorization", "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode())
    try:
        with urllib.request.urlopen(request, context=context, timeout=20) as answer:
            return answer.status, answer.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()
    except OSError as error:
        sys.exit(f"Cannot connect to {URL}: {error}")


def check(what, status, text):
    print(f"{what}: HTTP {status}", "OK" if status < 300 else text)
    if status >= 300:
        sys.exit(1)


print(f"Server: {URL}")
admin = getpass.getpass("Password of the Wazuh user 'admin': ")
check("admin login", *call("GET", "/", "admin", admin))
new = getpass.getpass("New password for 'vopen': ")
if not new or new != getpass.getpass("The same again: "):
    sys.exit("The two passwords are empty or differ; nothing was changed.")
api = "/_plugins/_security/api"
check("role vopen_writer", *call("PUT", f"{api}/roles/vopen_writer", "admin", admin, ROLE))
check("user vopen", *call("PUT", f"{api}/internalusers/vopen", "admin", admin, {"password": new}))
check("user -> role", *call("PUT", f"{api}/rolesmapping/vopen_writer", "admin", admin, {"users": ["vopen"]}))
check("vopen login", *call("GET", "/", "vopen", new))
print("Done. vopen can log in.")
