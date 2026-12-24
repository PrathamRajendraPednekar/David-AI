"""Manual check that the configured Gemini key works. Makes one real API call."""
from Backend.Config import get_settings


def main():
    settings = get_settings()
    if not settings.gemini_api_key:
        raise SystemExit("GEMINI_API_KEY is not set. Add it to your .env file.")
    from google import genai

    client = genai.Client(api_key=settings.gemini_api_key)
    response = client.models.generate_content(
        model=settings.gemini_model, contents="Reply with one short greeting.")
    print(response.text)


if __name__ == "__main__":
    main()
