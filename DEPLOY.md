# Deploy on a VM with docker-compose

The live app and the Twilio call-in webhook run on one host, served by the
docker-compose stack (api + web + Caddy with automatic HTTPS). Render hosting
for the hackathon is set up separately; this file covers the self-hosted path.

## 1. DNS

Point a name at the host.

    Type: A    Host: <your host name>    Answer: <VM public IP>    TTL: 600

## 2. VM (any provider with a public IP; Vultr per the original plan)

- Ubuntu 22.04+, 1 vCPU / 1 GB is enough for the demo.
- Open inbound ports 80 and 443.
- Install Docker + the compose plugin.

## 3. Bring it up on the VM

    git clone https://github.com/anudeep-bonagiri/Lookout.git
    cd Lookout
    cp .env.example .env
    # edit .env, set at minimum:
    #   DOMAIN=<your host name>
    #   PUBLIC_BASE_URL=https://<your host name>
    #   TWILIO_ACCOUNT_SID=...        (fresh key)
    #   TWILIO_AUTH_TOKEN=...         (fresh key)
    #   TWILIO_FROM_NUMBER=+14327772545
    #   LOOKOUT_API_KEY=$(openssl rand -hex 32)          (proxy-to-API key)
    #   LOOKOUT_SESSION_SECRET=$(openssl rand -hex 32)   (member and staff sessions)
    #   GEMINI_API_KEY=...           (optional, sharper replies)
    #   ELEVENLABS_API_KEY=...       (optional, nicer voice)
    sh deploy/up.sh

After changing the Caddyfile, restart Caddy (`docker compose restart caddy`):
it is bind-mounted as a single file, so it does not see an edited copy until
the container restarts.

Caddy requests a Let's Encrypt certificate automatically once the A record
resolves to this host. Give DNS a few minutes to propagate first.

## 4. Point the Twilio number at it

Number +14327772545 (PhoneNumber SID PN2f18a4c6e94d6004b710fc1f7f690715).
Set the voice webhook to the subdomain, HTTP POST:

    https://<your host name>/voice/incoming

This can be done from the Twilio Console (Phone Numbers -> the number -> Voice)
or with one authenticated API POST updating VoiceUrl / VoiceMethod.

## Notes

- The Caddyfile routes `/voice/*` and `/v1/*` to the FastAPI service and
  everything else to the Next app. Institutions call `/v1` directly with their
  own API keys. Twilio hits `/voice/incoming` and `/voice/turn` directly; those
  must reach api:8000, which this routing handles.
- Inbound call-in works on a Twilio trial account (with a trial preamble before
  the TwiML). The outbound "call me" button only reaches verified numbers until
  the account is upgraded.
- With no TIGER_DATABASE_URL set, the api uses a sqlite file on a docker volume,
  which is fine for the demo. Set TIGER_DATABASE_URL to use Tiger/Postgres.
