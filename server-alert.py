#!/usr/bin/env python3
"""server-alert: post to Discord when a website, service or disk has a problem,
and again when it's fixed. Python standard library only, nothing to install.

Settings live in /etc/server-alert.env (or the file named by ALERT_CONFIG):
  DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
  CHECK_URLS=https://example.com https://example.com/login
  CHECK_SERVICES=nginx ssh            (systemd units that must be running)
  DISK_LIMIT=90                       (alert above this % full)
  REMIND_HOURS=6                      (repeat while a problem lasts)

Easiest start:  sudo python3 server-alert.py --setup
  asks what to watch, writes the settings, and installs a timer that runs every 5 minutes.
Other commands:
  server-alert.py           run the checks once (this is what the timer does)
  server-alert.py --test    send a test message
"""
import json, os, shutil, socket, subprocess, sys, time, urllib.request
from pathlib import Path


CONFIG = Path(os.environ.get('ALERT_CONFIG', '/etc/server-alert.env'))


def load_config(path):
    cfg = {}
    if not path.exists():
        return cfg
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            key, value = line.split('=', 1)
            cfg[key.strip()] = value.strip().strip('"\'')
    return cfg


CFG = load_config(CONFIG)
WEBHOOK = CFG.get('DISCORD_WEBHOOK_URL', '')
STATE = Path(CFG.get('STATE_FILE', '/var/lib/server-alert/state.json'))
HOST = socket.gethostname()
RED, GREEN, BLUE = 0xE74C3C, 0x2ECC71, 0x3498DB


# ---- Checks: each returns a list of (name, problem) pairs; empty means all fine ----

def check_urls():
    problems = []
    for url in CFG.get('CHECK_URLS', '').split():
        error = None
        for attempt in range(2):                      # retry once, so a blip doesn't alert
            try:
                req = urllib.request.Request(url, headers={'User-Agent': 'server-alert'})
                with urllib.request.urlopen(req, timeout=15) as r:
                    error = None if r.status == 200 else f'returned HTTP {r.status}'
            except Exception as e:
                error = str(e)
            if not error:
                break
            time.sleep(10)
        if error:
            problems.append((url, f'{url} is down: {error}'))
    return problems


def check_services():
    problems = []
    for unit in CFG.get('CHECK_SERVICES', '').split():
        state = subprocess.run(['systemctl', 'is-active', unit],
                               capture_output=True, text=True).stdout.strip()
        if state != 'active':
            problems.append((f'service {unit}', f'{unit} is {state or "missing"}'))
    return problems


def check_disk():
    total, used, free = shutil.disk_usage('/')
    percent = used * 100 / total
    if percent > float(CFG.get('DISK_LIMIT', 90)):
        return [('disk', f'Disk is {percent:.0f}% full ({free // 2**30} GB free)')]
    return []


# ---- Discord ----

def discord(title, text, color):
    payload = {
        'username': f'{HOST} alerts',
        'allowed_mentions': {'parse': []},           # never ping @everyone by accident
        'embeds': [{'title': title, 'description': text[:4000], 'color': color,
                    'footer': {'text': HOST},
                    'timestamp': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}],
    }
    req = urllib.request.Request(WEBHOOK, data=json.dumps(payload).encode(),
                                 headers={'Content-Type': 'application/json',
                                          'User-Agent': 'server-alert (python, 1.0)'})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return 200 <= r.status < 300
    except Exception as e:
        print('Discord post failed:', e, file=sys.stderr)
        return False


def minutes_since(ts):
    mins = round((time.time() - ts) / 60)
    if mins < 60:
        return f'{mins} min'
    return f'{mins // 60} h {mins % 60} min'


# ---- Main: compare with last run, so each problem alerts once (plus reminders) ----

def main():
    if '--setup' in sys.argv:
        return setup()
    if not WEBHOOK:
        print(f'No settings in {CONFIG}. Run: sudo python3 {sys.argv[0]} --setup', file=sys.stderr)
        return 1
    if '--test' in sys.argv:
        ok = discord('Test alert', f'server-alert on **{HOST}** can post here.', BLUE)
        print('sent' if ok else 'FAILED')
        return 0 if ok else 1

    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    now = time.time()
    remind = float(CFG.get('REMIND_HOURS', 6)) * 3600

    current = dict(check_urls() + check_services() + check_disk())

    for name, problem in current.items():
        seen = state.get(name)
        if not seen:                                          # new problem
            if discord('🔴 Down', problem, RED):
                state[name] = {'since': now, 'alerted': now}
        elif now - seen['alerted'] >= remind:                 # still broken
            if discord('🔴 Still down', f'{problem}\nDown for {minutes_since(seen["since"])}.', RED):
                seen['alerted'] = now

    for name in list(state):
        if name not in current:                               # it recovered
            if discord('🟢 Back up', f'{name} is OK again after {minutes_since(state[name]["since"])}.', GREEN):
                del state[name]

    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state))
    print('problems:', ', '.join(current) if current else 'none')
    return 0


# ---- Interactive setup: sudo python3 server-alert.py --setup ----

WEBHOOK_PREFIXES = ('https://discord.com/api/webhooks/', 'https://discordapp.com/api/webhooks/')
COMMON_SERVICES = ('nginx', 'apache2', 'httpd', 'caddy', 'ssh', 'sshd', 'docker', 'mariadb',
                   'mysql', 'postgresql', 'redis-server', 'redis', 'fail2ban', 'php-fpm')

SERVICE_FILE = """[Unit]
Description=Check websites, services and disk; alert on Discord
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=server-alert
ExecStart=/usr/local/bin/server-alert.py
StateDirectory=server-alert
"""

TIMER_FILE = """[Unit]
Description=Run server-alert every 5 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min

[Install]
WantedBy=timers.target
"""


def ask(question, default=''):
    answer = input(f'{question} [{default}]: ' if default else f'{question}: ').strip()
    return answer or default


def yes(question, default=True):
    answer = ask(question + (' (Y/n)' if default else ' (y/N)')).lower()
    return default if not answer else answer.startswith('y')


def running_services():
    out = subprocess.run(['systemctl', 'list-units', '--type=service', '--state=running',
                          '--no-legend', '--plain'], capture_output=True, text=True).stdout
    running = {line.split()[0].removesuffix('.service') for line in out.splitlines() if line.strip()}
    return [name for name in COMMON_SERVICES if name in running]


def url_works(url):
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'server-alert'})
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status == 200, f'HTTP {r.status}'
    except Exception as e:
        return False, str(e)


def setup():
    global WEBHOOK
    import getpass
    old = load_config(CONFIG)
    print(f'server-alert setup. Settings will be saved to {CONFIG}. Press Enter to keep the value in [brackets].\n')

    # 1. Discord webhook (typed hidden, so it's safe on screen)
    print('Discord: Server Settings > Integrations > Webhooks > New Webhook > Copy Webhook URL')
    while True:
        hook = getpass.getpass('Webhook URL (hidden; Enter keeps the current one): ').strip() or old.get('DISCORD_WEBHOOK_URL', '')
        if hook.startswith(WEBHOOK_PREFIXES):
            break
        print('  That is not a Discord webhook URL. It starts with https://discord.com/api/webhooks/')

    # 2. Websites
    print('\nWebsites to check. One per line; a blank line finishes.')
    urls = old.get('CHECK_URLS', '').split()
    if urls and yes(f'Keep the current list ({", ".join(urls)})?'):
        pass
    else:
        urls = []
        while (url := input('  Website: ').strip()):
            if '://' not in url:
                url = 'https://' + url
            ok, detail = url_works(url)
            print(f'    {"OK" if ok else "NOT OK right now"}: {url} ({detail})')
            if ok or yes('    Watch it anyway?'):
                urls.append(url)

    # 3. Services
    found = running_services()
    print('\nServices to keep running (systemd names, separated by spaces).')
    if found:
        print('  Running now on this machine:', ' '.join(found))
    services = ask('  Services', old.get('CHECK_SERVICES') or ' '.join(found)).split()

    # 4. Disk and reminders
    disk = ask('\nAlert when the disk is more than this % full', old.get('DISK_LIMIT', '90'))
    remind = ask('Remind me every how many hours while a problem lasts', old.get('REMIND_HOURS', '6'))

    # 5. Save. The file holds the webhook URL, so only root and the alert user can read it.
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text('# server-alert settings. Keep private: the webhook URL lets anyone post to your channel.\n'
                      f'DISCORD_WEBHOOK_URL={hook}\nCHECK_URLS={" ".join(urls)}\n'
                      f'CHECK_SERVICES={" ".join(services)}\nDISK_LIMIT={disk}\nREMIND_HOURS={remind}\n')
    os.chmod(CONFIG, 0o600)
    print(f'\nSaved {CONFIG}')

    WEBHOOK = hook
    if yes('Send a test message to Discord now?'):
        print('  ' + ('Sent. Check your channel.' if discord('Test alert', f'server-alert on **{HOST}** is set up.', BLUE)
                      else 'FAILED. Check the webhook URL.'))

    # 6. Install the timer (needs root)
    if os.geteuid() != 0:
        print(f'\nNot running as root, so no timer was installed. Run checks by hand with:\n'
              f'  ALERT_CONFIG={CONFIG} python3 {sys.argv[0]}')
        return 0
    if not yes('\nInstall it to run every 5 minutes (systemd timer)?'):
        return 0
    if subprocess.run(['id', 'server-alert'], capture_output=True).returncode != 0:
        subprocess.run(['useradd', '--system', '--no-create-home', '--shell', '/usr/sbin/nologin',
                        'server-alert'], check=True)
    target = Path('/usr/local/bin/server-alert.py')
    if Path(__file__).resolve() != target:
        shutil.copy(__file__, target)
    target.chmod(0o755)
    shutil.chown(CONFIG, 'root', 'server-alert')
    os.chmod(CONFIG, 0o640)
    Path('/etc/systemd/system/server-alert.service').write_text(SERVICE_FILE)
    Path('/etc/systemd/system/server-alert.timer').write_text(TIMER_FILE)
    subprocess.run(['systemctl', 'daemon-reload'], check=True)
    subprocess.run(['systemctl', 'enable', '--now', 'server-alert.timer'], check=True)
    print('\nInstalled. It checks every 5 minutes.\n'
          '  Run a check now:   sudo systemctl start server-alert\n'
          '  See the results:   journalctl -u server-alert -n 20\n'
          '  Change settings:   sudo server-alert.py --setup')
    return 0


if __name__ == '__main__':
    sys.exit(main())
