# Installation

How to set up `query_velo.py` and `velo_to_so_full` (VElastic) from
scratch. There are three parts, plus optional extras:

1. **Velociraptor server**: expose the gRPC API and create a dedicated API user.
2. **Workstation**: install Python dependencies and the API credentials.
3. **Elasticsearch**: open Elasticsearch to the workstation and, optionally,
   create a least-privilege Elasticsearch user. For OpenSearch or Wazuh
   (`vopen`), follow §3.3 instead.
4. **First run**, then optionally the **custom artifacts and detection rules**.

The "workstation" is whatever machine runs these scripts. It can be the
Velociraptor server itself.

---

## 1. Velociraptor server

### 1.1 Reach the gRPC API from another machine

By default the API (port **8001**) listens only on localhost. Skip this step
if the scripts run on the Velociraptor server itself.

**Option A (recommended): SSH tunnel.** The API stays on localhost and
nothing changes on the server. On the workstation, keep this running:

```bash
ssh -N -L 8001:127.0.0.1:8001 <user>@<velociraptor-server>
```

`api_client.yaml` then works unchanged: its `api_connection_string`
(`127.0.0.1:8001` or `localhost:8001`) reaches the server through the tunnel.

**Option B: expose the API on the network.** Edit the server config (usually
`/etc/velociraptor/server.config.yaml`):

```yaml
API:
  hostname: <server-dns-name-or-ip>   # what clients will dial
  bind_address: 0.0.0.0               # was 127.0.0.1
  bind_port: 8001
  bind_scheme: tcp
```

Then restart the server and open the port:

```bash
sudo systemctl restart velociraptor_server
sudo ufw allow from <workstation-ip> to any port 8001 proto tcp   # or your firewall's equivalent
```

### 1.2 Create the API user (the "special user" for gRPC)

API access uses a Velociraptor user that logs in with a **client
certificate**, not a password. Run all of these steps **on the Velociraptor
server**. This is the sequence that worked on our test server.

**Step 1: create the user in the datastore.** Run it as the `velociraptor`
service account:

```bash
sudo -u velociraptor velociraptor --config /etc/velociraptor/server.config.yaml \
  user add --role=api myscript
```

It asks for a password. The API never uses that password, so you can press
Enter or type anything. It then prints "These changes may not be immediately
visible to a running server", so restart the server:

```bash
sudo systemctl restart velociraptor_server.service
```

**Step 2: generate the API client file** (its cert, key, CA and connection
string):

```bash
sudo velociraptor --config /etc/velociraptor/server.config.yaml \
  config api_client --name=myscript --role=api api_client.yaml
```

**Step 3: fix ownership.** Commands run with plain `sudo` (as root) write
user records such as `/opt/velociraptor/users/myscript.db` owned by
`root:root`. The server runs as `velociraptor`, so it can't manage those files
and the user misbehaves. Check the owner, and fix it if needed:

```bash
sudo ls -la /opt/velociraptor/users      # everything should be velociraptor:velociraptor
sudo chown -R velociraptor:velociraptor /opt/velociraptor/users
sudo systemctl restart velociraptor_server.service
```

You can avoid the problem by running Step 2 as the service account too
(`sudo -u velociraptor velociraptor ...`). If you do, write the output file
somewhere the `velociraptor` account can write to, for example `/tmp`, and
move it afterwards.

What the flags mean:

- `--name` is the username. It shows up in the GUI's user list and audit
  logs. Use the same name in `user add` and `config api_client`.
- `--role` sets the user's permissions. See the table below.
- The last argument is the output file, which holds the connection string,
  the CA cert, and the user's client cert and **private key**.
  [`api_client.example.yaml`](api_client.example.yaml) shows its layout.

| Role(s) | Enough for |
|---|---|
| `reader,api` | The export tool only. They read `hunts()` and `hunt_results()`. |
| `investigator,api` | The above, plus launching and stopping hunts with `query_velo.py` (`hunt()`, `hunt_update()`). **Recommended.** |
| `administrator` | Everything, including server-side VQL such as `execve()`. Use only if you need it. |

The `api` role is what lets the user connect over gRPC at all. Without it the
connection is rejected even when the other roles are correct.

On our test server, `myscript` was set up with `--role=api` only, and
exports worked. The user may have kept roles from an
earlier setup, so check with `acl show myscript` (below). If a query fails
with `PermissionDenied`, add `reader` or `investigator`.

To view or change an existing API user's roles later:

```bash
sudo -u velociraptor velociraptor --config /etc/velociraptor/server.config.yaml acl show myscript
sudo -u velociraptor velociraptor --config /etc/velociraptor/server.config.yaml \
  acl grant myscript '{"roles": ["investigator", "api"]}'
```

`acl grant` replaces the user's whole policy; it doesn't add to it. To cut off
a leaked credential, grant it an empty role list (`'{"roles": []}'`).

### 1.3 Check the connection string

Open the generated `api_client.yaml` and look at **only** the
`api_connection_string:` line. Don't print the whole file, because it contains
a private key. The line should be `<address-the-workstation-can-reach>:8001`.
If it shows `localhost:8001` or an internal name the workstation can't
resolve, edit that line (not needed with the SSH tunnel of §1.1).

You don't need to change anything about TLS names. The scripts set
`ssl_target_name_override: VelociraptorServer`, so the address you dial
doesn't have to match the server's certificate.

### 1.4 Copy the file to the workstation

```bash
scp <server>:api_client.yaml <repo>/api_client.yaml
chmod 600 <repo>/api_client.yaml
```

Then delete the copy left on the server. `api_client.yaml` is gitignored.
Never commit it.

> **Not the same file:** `client.config.yaml` is an *agent* config for the
> frontend on port 8000. It has no client cert or key and **cannot** be used
> for the API.

---

## 2. Workstation

Requires Python 3.10+ (developed on 3.12). Ubuntu/Debian block a system-wide
`pip install` (the "externally-managed-environment" error), so use the
repo-root virtualenv:

```bash
git clone https://github.com/<username>/velastic.git
cd velastic        # the repo root, called <repo> elsewhere in this guide
python3 -m venv .venv
source .venv/bin/activate
pip install -r velo_to_so_full/requirements.txt
```

This requirements file covers `query_velo.py` as well (`pyvelociraptor`,
`grpcio`, `elasticsearch` 8.x, `pyyaml`), the GUI (`PyQt6`, `psutil`) and the
tests (`pytest`, `pytest-qt`).

The GUI needs a desktop session. On Linux with Qt 6.5 or later it also needs
the XCB cursor library:

```bash
sudo apt install libxcb-cursor0
```

### 2.1 Verify the Velociraptor API connection

```bash
python3 tools/query_velo.py --config api_client.yaml --vql "SELECT * FROM info()"
```

If you get a JSON row back, the API connection and authentication work. To
check the user's permissions as well:

```bash
python3 tools/query_velo.py --vql "SELECT hunt_id, hunt_description, state FROM hunts()"
```

### 2.2 Run the tests (optional)

Run the suite from inside the tool's directory.

```bash
(cd velo_to_so_full && pytest -q)
```

---

## 3. Elasticsearch

The firewall and certificate steps in §3.1 are for Security Onion, the tested
setup. On another Elasticsearch, make sure the workstation can reach port 9200
and trusts its certificate, then go on with §3.2.

### 3.1 Allow the workstation to reach port 9200

Security Onion's host firewall blocks 9200 from other hosts by default. In SOC,
go to **Administration → Configuration → firewall** and add the workstation's
IP to a hostgroup that's allowed to reach Elasticsearch. Then check from the
workstation:

```bash
curl -k -u elastic 'https://<elasticsearch-host>:9200/'
```

Security Onion's Elasticsearch uses a certificate signed by SO's own CA. Until
that CA is trusted on the workstation, the export tool fails with:

```
TLS error ... CERTIFICATE_VERIFY_FAILED ... unable to get local issuer certificate
```

To fix it, either:

- **Quick fix:** add `--es-no-verify-certs` to the export command. The export
  then works, but every request prints `InsecureRequestWarning`, and the
  connection is still encrypted but no longer authenticated.
- **Proper fix:** copy the SO CA certificate to the workstation and trust it
  system-wide. The `elasticsearch` client uses the system trust store through
  `certifi`/OpenSSL, so you may also need
  `export SSL_CERT_FILE=/path/to/so-ca.crt`.

  ```bash
  sudo cp so-ca.crt /usr/local/share/ca-certificates/so-ca.crt
  sudo update-ca-certificates
  ```

**Which login to use.** On Security Onion, your SOC web login (for example `analyst@example.local`)
also works as `--es-user`. It's convenient, but it's a full analyst/admin
account. For unattended `--watch` runs, the dedicated user in §3.2 is safer.

### 3.2 Create a dedicated Elasticsearch user (optional, recommended)

The tools work with the `elastic` superuser. A least-privilege account limits
the damage if its password leaks. Create one from any host that can reach
9200:

```bash
curl -k -u elastic -X PUT 'https://<elasticsearch-host>:9200/_security/role/velo_export' \
  -H 'Content-Type: application/json' -d '{
  "cluster": ["monitor", "manage_index_templates"],
  "indices": [{
    "names": ["logs-velociraptor.*"],
    "privileges": ["create_index", "auto_configure", "create_doc", "index", "write", "read", "maintenance", "view_index_metadata"]
  }]
}'

curl -k -u elastic -X PUT 'https://<elasticsearch-host>:9200/_security/user/velo_export' \
  -H 'Content-Type: application/json' -d '{
  "password": "<strong-password>",
  "roles": ["velo_export"]
}'
```

- `logs-velociraptor.*` is where `velo_to_so_full` writes.
- `manage_index_templates` is needed because `velo_to_so_full` creates an index
  template per mapped artifact.
- `read` and `maintenance` let `velo_to_so_full` count and refresh when it
  verifies an import.
- If a `logs-velociraptor.*` data stream predates the `velociraptor.hunt_id`
  field, its next export adds the field, which needs `manage`. Run that
  export once as `elastic`, or add `manage` to the index privileges.
- For a manual `POST <data-stream>/_rollover` after changing a mapping's
  field `type`, use `elastic`, or add `manage` to the index privileges.

Then pass `--es-user velo_export`, or set `VELO_ES_USER` / `VELO_ES_PASSWORD`.

Prefer the environment variables to `--es-password '...'` on the command line.
A password typed as a flag ends up in `~/.bash_history` and in `ps` output,
and in any screenshot of the terminal:

```bash
read -rsp 'ES password: ' VELO_ES_PASSWORD && export VELO_ES_PASSWORD
```

### 3.3 For vopen: open the Wazuh indexer and create its user

Instead of §3.1 and §3.2, if you export to Wazuh. Done on Wazuh 5.0.0 with
everything on one Ubuntu server. The "Wazuh indexer" is Wazuh's OpenSearch.

**Step 1: let other machines reach port 9200.** The indexer only accepts
connections from its own server at first. On the Wazuh server:

```bash
sudo cp -p /etc/wazuh-indexer/opensearch.yml /etc/wazuh-indexer/opensearch.yml.bak
sudo grep -n 'http.host' /etc/wazuh-indexer/opensearch.yml   # should print nothing
printf '\nhttp.host: 0.0.0.0\n' | sudo tee -a /etc/wazuh-indexer/opensearch.yml
sudo systemctl restart wazuh-indexer
sudo ss -ltnp | grep -E '9200|9300'
```

- If `grep` prints a line without a `#`, edit that line instead of adding one.
- Afterwards 9200 should show `*`, and 9300 still `127.0.0.1`. Use `http.host`,
  not `network.host`, which would also open 9300, the cluster's internal port.
- If `sudo ufw status` says `active`, allow your network:
  `sudo ufw allow from <your-network>/24 to any port 9200 proto tcp`.
- Never forward port 9200 to the internet.

To undo it, copy `opensearch.yml.bak` back and restart `wazuh-indexer`.

**Step 2: copy the CA certificate to the workstation.** Print it on the Wazuh
server and save the text on the workstation as `wazuh-root-ca.pem`. Take the
`.pem` only, never `root-ca.key`:

```bash
sudo cat /etc/wazuh-indexer/ca/root-ca.pem
```

Then check from the workstation. `401` is the right answer: the server is
reached, its certificate is trusted, and it wants a login.

```bash
curl --cacert wazuh-root-ca.pem -o /dev/null -w '%{http_code}\n' https://<wazuh-server>:9200/
```

**Step 3: create the user `vopen`.** On the workstation:

```bash
python3 tools/create_vopen_user.py https://<wazuh-server>:9200 wazuh-root-ca.pem
```

It asks for the password of Wazuh's `admin` and for a new one for `vopen`
(Wazuh refuses weak ones), and ends with `vopen can log in`. The user can
export, but not delete or read anything outside `logs-velociraptor.*`.

**Step 4: settings.** In `velo_to_so_full/`, copy `vopen.example.yaml` to
`vopen.yaml` and set:

```yaml
indexer_url: https://<wazuh-server>:9200
indexer_user: vopen
indexer_ca_file: /path/to/wazuh-root-ca.pem
```

Start `python3 vopen_gui.py`, enter the password and export a hunt.

**Step 5: see the results.** In the Wazuh dashboard, open **Dashboards
Management → Index patterns** (not Index Management;
`https://<wazuh-server>/app/management/opensearch-dashboards/indexPatterns`) and
create the index pattern `logs-velociraptor.*` with `@timestamp` as its time
field. It's what Kibana calls a data view. Then pick it in Discover, top left.

---

## 4. First end-to-end run

```bash
source .venv/bin/activate

# Launch a hunt. Keep the export_ prefix, a short expiry, and pause=FALSE.
python3 tools/query_velo.py --vql "SELECT hunt(description='export_pslist_sweep', \
  artifacts='Windows.System.Pslist', expires=now() + 600, pause=FALSE) AS Hunt FROM scope()"

# Export it once it reaches STOPPED.
cd velo_to_so_full
export VELO_ES_USER=velo_export VELO_ES_PASSWORD='<password>'
python3 velastic_cli.py --config ../api_client.yaml --es-url https://<elasticsearch-host>:9200 --watch

# Or the same in the GUI (Settings holds the options; the password is never saved).
python3 velastic_gui.py
```

Options can also live in `velo_to_so_full/velastic.yaml`: copy
[`velastic.example.yaml`](velo_to_so_full/velastic.example.yaml) and fill it in. See
[velo_to_so_full/USAGE.md](velo_to_so_full/USAGE.md) for all flags and for
how mapping files work.

---

## 5. Optional: custom artifacts and detection rules

**Custom artifacts.** Some rules need artifacts that don't ship with
Velociraptor, such as the IIS log parser in
[`custom-velo-hunts/`](custom-velo-hunts/). Add each one in the Velociraptor
GUI (View Artifacts → Add an Artifact, paste the YAML). Its mapping is already
in `velo_to_so_full/mappings/elasticsearch/`, so its hunts export like any other.

**Detection rules.** The rules in [`detection-rules/`](detection-rules/) run
in Kibana's **Elastic Security** app (on Security Onion, its own Detections module
takes Sigma, Suricata and YARA only). For a confirmed rule, go to Security →
Rules → Import rules and pick its `rule.ndjson`, then adjust the index
patterns, schedule and look-back. Each rule's README lists the hunts it needs
and the settings that matter; read the
[conventions](detection-rules/README.md#conventions-for-every-rule) first.

---

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `StatusCode.UNAVAILABLE` / connection refused on 8001 | API is still bound to `127.0.0.1` (§1.1), the firewall is closed, or `api_connection_string` points at the wrong address (§1.3). |
| `PermissionDenied` / "User ... is not allowed" | The API user is missing the `api` role, or lacks the role a query needs (§1.2). Check with `acl show`. |
| API user exists but isn't recognised, or role changes don't take effect | Files in `/opt/velociraptor/users/` are owned by `root` (from running `sudo velociraptor ...` as root), or the server wasn't restarted after `user add`. Run `chown -R velociraptor:velociraptor` on that directory, then restart (§1.2 Step 3). |
| `CERTIFICATE_VERIFY_FAILED ... unable to get local issuer certificate` against :9200 | The CA that signed Elasticsearch's certificate (SO's own CA on Security Onion) isn't trusted on the workstation. Use `--es-no-verify-certs` or install the CA (§3.1). |
| TLS / certificate errors | `api_client.yaml` was generated by a different server's config. Regenerate it on the target server. |
| Loading `client.config.yaml` fails or it has no client key | Wrong file. You need the `config api_client` output (§1.2). |
| A hunt never gets exported | It's still `RUNNING` (an online client hasn't answered, or `auto_stop` is off: wait for it to expire, or use `hunt_update(hunt_id='H.xxxx', stop=TRUE)`), it was created paused, its description lacks the `export_` prefix, it has no mapping (`velo_to_so_full`), or it's already in `velastic-state.json` (as exported, or under `failed_hunts` with the reason). |
| Elasticsearch `401` / `403` | Wrong credentials, or the ES role lacks a privilege (§3.2). |
| vopen: `Connection refused` on 9200 | The Wazuh indexer only listens on its own server (§3.3 Step 1). |
| vopen: `CERTIFICATE_VERIFY_FAILED` | `indexer_ca_file` isn't this server's `root-ca.pem`, or the address isn't one its certificate covers (§3.3 Step 2). |
| `velastic already running (pid …)` | Only one VElastic process (CLI or GUI) runs at a time. Close the other one, or wait for it to finish. |
| GUI fails to start with a Qt `xcb` platform plugin error | Install `libxcb-cursor0` (§2). |
| An EQL rule validates but never matches | See the [conventions](detection-rules/README.md#conventions-for-every-rule): `@timestamp` must be the event's time, no timestamp override, a long enough look-back, and case-matching join keys. |
| `externally-managed-environment` from pip | You're installing outside the venv. Activate `.venv` first (§2). |
