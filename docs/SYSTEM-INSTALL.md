# System/service installation

Passrail has no daemon. Install it under the OS identity that will run the workers that need access to the rail.

## Exact-release installer

From a clean Git checkout at the exact release commit:

```bash
sudo ./scripts/install.sh /opt/passrail
```

The installer:

- archives only committed `src/passrail` code from the exact Git revision;
- creates an immutable release directory;
- hashes and verifies every installed file;
- refuses unexpected existing files;
- atomically switches the `current` symlink only after validation.

It does **not** initialize or migrate the runtime database.

## Runtime database

Choose the runtime owner deliberately.

Example for a dedicated worker account named `worker`:

```bash
sudo install -d -o worker -g worker -m 0700 /var/lib/passrail
sudo -u worker env PASSRAIL_DB=/var/lib/passrail/passrail.sqlite3 \
  /opt/passrail/bin/passrail init
```

Then configure each intended worker process with:

```text
PASSRAIL_DB=/var/lib/passrail/passrail.sqlite3
```

Do not grant unrelated users read access to the directory/database.

## Health

```bash
sudo -u worker env PASSRAIL_DB=/var/lib/passrail/passrail.sqlite3 \
  /opt/passrail/bin/passrail health
```

## Updating

1. Back up the runtime DB.
2. Stop/quiet writers if required by your change policy.
3. check out the exact new release.
4. run `scripts/install.sh /opt/passrail`.
5. run health/tests against the intended DB before resuming workers.

The prior immutable release remains under `/opt/passrail/releases/`.

## Share your experience

Did installation and the health check work for your environment? [Leave a comment in Discussions](https://github.com/TheSpyglassofOdysseus/passrail/discussions/1). Please omit credentials, private data and sensitive infrastructure details.
