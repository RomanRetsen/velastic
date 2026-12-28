# Security policy

VElastic handles credentials for two security tools: a Velociraptor API
client certificate and private key (`api_client.yaml`), and an Elasticsearch
user and password. Please report anything that could expose them, or let the
tool be misused against either server.

## Reporting a vulnerability

Please **don't open a public issue**. Use GitHub's private reporting instead:
the repository's **Security** tab → **Report a vulnerability**. Include what
you found, how to reproduce it, and the version (commit) you tested.

You can expect an acknowledgement within a week. This is a small project
maintained in spare time, so a fix may take longer; you'll be kept informed.

## Supported versions

Only the latest commit on `main` is supported.

## Handling secrets safely

- `api_client.yaml` holds a private key. It is gitignored: never commit it,
  paste it into issues, or attach it to bug reports. If it leaks, generate a
  new one on the Velociraptor server and revoke the old user's roles
  (`acl grant <user> '{"roles": []}'`).
- Results that hold secrets or personal data (saved passwords, private keys,
  cookies) are exported only with `allow_sensitive` on; it is off by default.
- The Elasticsearch password is never written to `velastic.yaml`. Prefer the
  `VELO_ES_PASSWORD` environment variable to `--es-password` on the command
  line, which ends up in shell history and `ps` output.
- Use a least-privilege Elasticsearch user (see [INSTALL.md](INSTALL.md) §3.2)
  rather than `elastic`.
- When sharing logs or screenshots, remove host names, IP addresses and user
  names first.
