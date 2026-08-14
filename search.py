from google import genai

client = genai.Client(api_key="REMOVED_API_KEY")

response = client.models.generate_content(
    model="gemini-2.5-flash",
    contents="Hello, who is Elon Musk?"
)

print(response.text)
