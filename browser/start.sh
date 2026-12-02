#!/bin/sh
# Starts the agent browser. Runs as root only long enough to set the firewall, then everything
# runs as the unprivileged user jd with no capabilities.
set -eu

if [ -z "${BROWSER_VIEW_PASSWORD:-}" ]; then
  echo "BROWSER_VIEW_PASSWORD is not set. Run: cd backend && python scripts/setup_agent_browser.py" >&2
  exit 2
fi

# Outbound traffic: the public internet only. Replies to the experts' DevTools connections
# (which come in from the Compose network) are still allowed.
for net in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10 0.0.0.0/8 198.18.0.0/15 224.0.0.0/4 240.0.0.0/4; do
  iptables -A OUTPUT -d "$net" -m conntrack ! --ctstate ESTABLISHED,RELATED -j REJECT
done
if command -v ip6tables >/dev/null && ip6tables -L >/dev/null 2>&1; then
  for net in fc00::/7 fe80::/10 ::ffff:0:0/96; do
    ip6tables -A OUTPUT -d "$net" -m conntrack ! --ctstate ESTABLISHED,RELATED -j REJECT
  done
fi

export HOME=/home/jd USER=jd
as_jd() { setpriv --reuid=jd --regid=jd --init-groups --inh-caps=-all --no-new-privs "$@"; }
bg_jd() { ( exec setpriv --reuid=jd --regid=jd --init-groups --inh-caps=-all --no-new-privs "$@" ) & }

as_jd sh -c 'mkdir -p ~/.vnc && x11vnc -storepasswd "$BROWSER_VIEW_PASSWORD" ~/.vnc/passwd >/dev/null 2>&1'
unset BROWSER_VIEW_PASSWORD

bg_jd Xvfb :99 -screen 0 1280x800x24 -nolisten tcp
for i in $(seq 1 50); do [ -e /tmp/.X11-unix/X99 ] && break; sleep 0.1; done
export DISPLAY=:99
as_jd x11vnc -display :99 -forever -shared -localhost -rfbport 5900 -rfbauth /home/jd/.vnc/passwd -quiet -bg -o /tmp/x11vnc.log
bg_jd websockify --web /usr/share/novnc 0.0.0.0:6080 127.0.0.1:5900 >/tmp/websockify.log 2>&1
# Chromium only listens on loopback; socat hands the DevTools port to the Compose network.
bg_jd socat TCP-LISTEN:9223,fork,reuseaddr TCP:127.0.0.1:9222

# The container is the sandbox (non-root, no capabilities, private networks blocked), so
# Chromium's own setuid sandbox is off. The profile is temporary: no logins survive a restart.
exec setpriv --reuid=jd --regid=jd --init-groups --inh-caps=-all --no-new-privs \
  chromium --no-sandbox --no-first-run --no-default-browser-check --disable-dev-shm-usage \
    --user-data-dir=/tmp/profile --remote-debugging-port=9222 --remote-allow-origins=http://127.0.0.1 \
    --window-position=0,0 --window-size=1280,800 --start-maximized --disable-features=Translate,MediaRouter \
    --lang=en-US about:blank
