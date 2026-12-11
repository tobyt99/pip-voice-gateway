# ADR-002: Audio transport and remote access

Status: Proposed (11 Dec 2026)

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

Proposed, pending Toby's choice:

- **Phase 1 develops on the LAN with SmallWebRTC** (host networking, no ICE servers). HTTPS for the laptop browser comes from localhost or an SSH port-forward. iPhone testing on the LAN needs HTTPS, so use Option B's tunnel hostname for the page (see the open question).
- **Remote access: prefer Option A (Tailscale), run as a Docker container**, so the rule 7 constraint holds, provided a Phase 1 spike confirms iPhone Safari WebRTC over the tailnet. Fall back to Option B if Tailscale on the iPhone is unwanted or the spike fails. Option C stays as a last resort and as a degraded mode.

## Consequences

- Toby must decide whether to add Tailscale (a containerised `tailscale/tailscale` with `NET_ADMIN` and `/dev/net/tun` still needs his approval, and an account).
- The gateway container will run with `network_mode: host` for aiortc. It must then bind its HTTP server to loopback or the tailnet address only (spec 13).
- The transport stays behind Pipecat's transport abstraction, so switching between A, B and C is configuration plus a client transport package, not a rewrite.
- Not measured yet: real latency of any option. Phase 1 records transport type in the configuration snapshot.
