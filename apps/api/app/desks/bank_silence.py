from app.watchers import register

# Scammers tell people to keep their own bank out of it, because the bank
# would recognize the story.
register(
    {
        "id": "bank-silence-desk",
        "name_en": "Keep-the-bank-out desk",
        "name_es": "Mesa de no avisar al banco",
        "signal": "secrecy",
        "phrases": (
            "do not contact your bank",
            "don't contact your bank",
            "do not call your bank",
            "don't call your bank",
            "do not go to your bank",
            "don't tell the bank",
            "do not tell the bank",
            "bank is involved",
            "no llame a su banco",
            "no contacte a su banco",
            "no le diga al banco",
        ),
        "sentence_en": "It tells you to keep your own bank out of it. Your bank is who would stop a scam.",
        "sentence_es": "Le dice que no avise a su banco. Su banco es quien detendría una estafa.",
    }
)
