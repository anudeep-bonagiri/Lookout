from app.watchers import register

register(
    {
        "id": "deadline-desk",
        "name_en": "Deadline desk",
        "name_es": "Mesa de plazos",
        "signal": "urgency",
        "phrases": (
            "within 24 hours",
            "within 24 hrs",
            "within 48 hours",
            "in the next hour",
            "by end of day",
            "today only",
            "expires today",
            "final notice",
            "last warning",
            "en las próximas 24 horas",
            "último aviso",
            "ultimo aviso",
        ),
        "sentence_en": "It sets a short deadline. A real company gives you time to check.",
        "sentence_es": "Pone un plazo corto. Una empresa real le da tiempo para verificar.",
    }
)
