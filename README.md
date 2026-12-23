# server-alert

Get a Discord message when your website goes down, a service stops, or the disk fills up, and another when it's fixed.

One Python file. No dependencies (standard library only), no bot account, no agent to install. Runs every 5 minutes from a systemd timer.

- 🔴 **Down**: one alert when a problem starts
- 🔴 **Still down**: a reminder every 6 hours (configurable) while it lasts
- 🟢 **Back up**: one message when it's fixed, with how long it lasted

It checks:
- **Websites**: each URL must return HTTP 200. It retries once after 10 seconds, so a restart or a brief blip doesn't alert.
- **Services**: each systemd unit must be `active`.
- **Disk**: alerts when `/` is over a percentage you choose (default 90%).

## Quick start

On a Linux server with systemd and Python 3.9+:

```bash
curl -O https://raw.githubusercontent.com/CyberDiary2/server-alert/main/server-alert.py
sudo python3 server-alert.py --setup
```

The setup asks for:
1. Your Discord webhook URL (Server Settings → Integrations → Webhooks → New Webhook → Copy Webhook URL). The input is hidden.
2. The websites to check. Each one is tested as you type it.
3. The services to keep running. It suggests common ones it finds running.
4. The disk limit and how often to remind you.

Then it sends a test message and offers to install itself:
- creates a `server-alert` system user, so checks don't run as root
- copies the script to `/usr/local/bin/server-alert.py`
- writes `/etc/server-alert.env` with mode `640 root:server-alert`
- installs and starts `server-alert.timer`

Run `sudo server-alert.py --setup` again any time to change what it watches. Enter keeps each current answer.

## Commands

```bash
sudo systemctl start server-alert            # run a check now
journalctl -u server-alert -n 20             # see recent results
sudo -u server-alert server-alert.py --test  # send a test message
systemctl list-timers server-alert.timer     # when the next check runs
```

## Settings

`/etc/server-alert.env` (or the file named by the `ALERT_CONFIG` environment variable):

| Setting | Example | Meaning |
|---|---|---|
| `DISCORD_WEBHOOK_URL` | `https://discord.com/api/webhooks/…` | Where alerts go. **Keep it secret**: anyone with it can post to your channel. |
| `CHECK_URLS` | `https://example.com https://example.com/login` | Websites that must return 200 |
| `CHECK_SERVICES` | `nginx ssh` | systemd units that must be running |
| `DISK_LIMIT` | `90` | Alert above this % full |
| `REMIND_HOURS` | `6` | Repeat while a problem lasts |
| `STATE_FILE` | `/var/lib/server-alert/state.json` | Where it remembers what's broken |

## Manual install

If you'd rather not use `--setup`:

```bash
sudo useradd --system --no-create-home --shell /usr/sbin/nologin server-alert
sudo install -m 755 server-alert.py /usr/local/bin/
sudo install -m 640 -o root -g server-alert server-alert.env.example /etc/server-alert.env
sudo nano /etc/server-alert.env
sudo cp server-alert.service server-alert.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now server-alert.timer
```

## Who watches the watcher?

![Two servers watching each other](docs/who-watches.png)

If the whole server goes down (power, network or the host), the script goes down with it and nothing is sent. Run it on a second machine as well, with the first server's websites in `CHECK_URLS`. Two servers can watch each other, or use a Raspberry Pi at home.

## Adding a check

Write a function that returns a list of `(name, problem)` pairs, empty when everything is fine, and add it to the `current = ...` line in `main()`. The name identifies the problem between runs, so make it stable.

## License

MIT
