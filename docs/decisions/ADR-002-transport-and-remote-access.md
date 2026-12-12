# ADR-002: Audio transport and remote access

Status: Accepted (12 Dec 2026, Toby chose Option B). Proposed 11 Dec 2026.

## Context

- The host is reached remotely only through a Cloudflare tunnel. Tunnel public hostnames carry HTTP(S) and WebSockets but **not UDP** (Cloudflare Tunnel protocols page: https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/routing-to-tunnel/protocols/; WebSocket support: Cloudflare Tunnel FAQ). WebRTC media needs UDP or TURN.
- Tailscale is **not installed** on the host (no binary, no `tailscaled` service, no interface; checked 11 Dec 2026) or on Toby's laptop (no CLI, no app, no 100.x address).
- Pipecat 1.18.0 documents SmallWebRTC as production-ready, and WebSocket transports as "best suited for prototyping and controlled network environments" (docs.pipecat.ai transport pages).
- iPhone Safari needs a secure context (HTTPS) for `getUserMedia`, and a user gesture to start audio (WebKit blog 7763 and 7734). Capture stops or is unreliable when the screen locks or Safari is backgrounded (WebKit bug 226620; needs a device test).
- aiortc (under SmallWebRTC) has no UDP port-range option, so in Docker it needs `network_mode: host` (inference from aioice 0.15.1 source).

## Options

| Option | How | For | Against |
|---|---|---|---|
| A. Tailscale | Tailscale on the host and the iPhone; `tailscale serve` for HTTPS on `*.ts.net`; WebRTC over the tailnet | Lowest expected latency on a direct path; private by default; no public listener; HTTPS solved | New host install (needs Toby's sudo; host install outside Docker breaks rule 7, unless run as a container); the iPhone app must be on; one VPN at a time on iOS; iOS Safari WebRTC over a tailnet is unverified (anecdotal reports only) |
| B. TURN + tunnel | Page and signalling over the existing tunnel; media relayed by Cloudflare Realtime TURN (first 1,000 GB a month free, then $0.05/GB) | Works on any network; no host install; keeps the existing entry point | Media leaves the house via Cloudflare; credential minting needed; extra relay hop; still needs host networking for aiortc |
| C. WebSocket audio over the tunnel | Pipecat WebSocket transport, PCM or Opus frames over WSS | No new infrastructure; simplest network story | TCP head-of-line blocking; no jitter buffer; custom browser audio path; Pipecat calls it prototyping-grade; echo cancellation unverified when not using WebRTC |

## Decision

**Option B: TURN plus the existing tunnel.** Toby chose this on 12 Dec 2026, preferring no app on the iPhone. The original proposal was Tailscale, subject to a spike.

- **Phase 1 develops on the LAN with SmallWebRTC** (host networking, no ICE servers). HTTPS for the laptop browser comes from localhost or an SSH port-forward. For iPhone testing, the page loads over HTTPS through the gateway's tunnel hostname, and media can still flow directly over the LAN.
- **Remote access:** the page and signalling go over the existing Cloudflare tunnel, and media is relayed by Cloudflare Realtime TURN. The gateway mints short-lived TURN credentials per session.
- **Access control:** the page is reachable from the internet, so it sits behind Cloudflare Access (proposed, Toby to confirm) as well as the gateway's own authentication.
- Option C stays as a degraded mode. Option A remains possible if the relay proves too slow.

## Consequences

- Toby must add the gateway's public hostname to the Cloudflare tunnel himself. That changes the tunnel's configuration, which is outside what Claude may touch.
- Toby needs a Cloudflare Realtime TURN key. The gateway keeps the key secret on the host and never sends it to the browser, only short-lived credentials.
- Media leaves the house through Cloudflare's relay when off the LAN. This costs one extra hop; Phase 1 measures what that does to latency.
- The gateway container will run with `network_mode: host` for aiortc. It must then bind its HTTP server to loopback or the tailnet address only (spec 13).
- The transport stays behind Pipecat's transport abstraction, so switching between A, B and C is configuration plus a client transport package, not a rewrite.
- Not measured yet: real latency of any option. Phase 1 records transport type in the configuration snapshot.
