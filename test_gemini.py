
# Import the Gemini SDK.
from google import genai

# Import environment variable tools.
import os
from dotenv import load_dotenv

# Load the API key from the project folder.
load_dotenv(".env", override=True)

# Read the API key.
api_key = os.getenv("GEMINI_API_KEY")

# Check whether the key exists.
if not api_key:
    raise ValueError("Gemini API key not found.")

# Connect to Gemini.
client = genai.Client(api_key=api_key)

# Send a real question to Gemini.
response = client.models.generate_content(
    model="gemini-3.5-flash-lite",
    contents="Explain RAG in two simple sentences."
)

# Print the generated answer.
print("\nGemini response:")
print(response.text)
