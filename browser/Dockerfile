# JobDots agent browser: Chromium on a virtual screen, driven by the experts over the DevTools
# protocol and shown to you through noVNC for live view and takeover. See browser/start.sh.
FROM debian:bookworm-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e
RUN apt-get update && apt-get install -y --no-install-recommends \
        chromium xvfb x11vnc novnc websockify socat iptables util-linux procps \
        fonts-noto-core fonts-noto-color-emoji fonts-noto-cjk ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 jd
COPY policy.json /etc/chromium/policies/managed/jobdots.json
COPY start.sh /usr/local/bin/start-browser
# Strip Windows line endings in case the file was checked out with them.
RUN sed -i 's/\r$//' /usr/local/bin/start-browser && chmod 0755 /usr/local/bin/start-browser \
    && ln -sf /usr/share/novnc/vnc.html /usr/share/novnc/index.html
EXPOSE 6080 9223
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/9222"]
ENTRYPOINT ["/usr/local/bin/start-browser"]
