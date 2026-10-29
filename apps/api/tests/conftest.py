import os

# Tests run against the code, never the developer's live keys in .env.
# Environment variables outrank the .env file in pydantic-settings, so blanking
# them here keeps every test offline (no Gemini, PayPal, Twilio, ElevenLabs).
for name in (
    "GEMINI_API_KEY",
    "ELEVENLABS_API_KEY",
    "PRESAGE_API_KEY",
    "TWILIO_ACCOUNT_SID",
    "TWILIO_AUTH_TOKEN",
    "PAYPAL_CLIENT_ID",
    "PAYPAL_CLIENT_SECRET",
    "PAYPAL_WEBHOOK_ID",
    "LOOKOUT_API_KEY",
    "LOOKOUT_SESSION_SECRET",
    "ELEVENLABS_WEBHOOK_SECRET",
):
    os.environ[name] = ""
os.environ["LOOKOUT_RATE_LIMIT"] = "off"
# Each test passes its own sqlite file; never touch the developer's database.
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
