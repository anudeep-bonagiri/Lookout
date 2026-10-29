from app.watchers import register

# The fake-invoice scam: the invoice or renewal notice is real-looking, and the
# trap is the phone number to "cancel" it. The caller then asks for a refund
# transfer or remote access.
register(
    {
        "id": "callback-desk",
        "name_en": "Callback desk",
        "name_es": "Mesa de devolución de llamada",
        "signal": "threat_or_reward",
        "phrases": (
            "did not authorize",
            "didn't authorize",
            "did not make this purchase",
            "to cancel, call",
            "to cancel call",
            "call to cancel",
            "call us to cancel",
            "charge is final",
            "renewed for",
            "auto-renewal",
            "no autorizó",
            "no autorizo",
            "para cancelar llame",
            "para cancelar, llame",
        ),
        "sentence_en": "It says you were charged and gives a number to cancel. Fake invoices work this way.",
        "sentence_es": "Dice que le cobraron y da un número para cancelar. Así funcionan las facturas falsas.",
    }
)
