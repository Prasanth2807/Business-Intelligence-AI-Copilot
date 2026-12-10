
# ==========================================
# 1. IMPORT REQUIRED LIBRARIES
# ==========================================

# Import JSON to process Gemini's response.
import json

# Import os to read environment variables.
import os

# Import Path to locate the project folder.
from pathlib import Path

# Import Gemini SDK.
from google import genai

# Import dotenv to load environment variables.
from dotenv import load_dotenv

# Import Psycopg to connect to Supabase PostgreSQL.
import psycopg


# ==========================================
# 2. LOAD APPLICATION CONFIGURATION
# ==========================================

# Find the folder containing this Python file.
PROJECT_FOLDER = Path(__file__).resolve().parent

# Load environment variables without overriding deployment settings.
load_dotenv(PROJECT_FOLDER / ".env", override=False)

# Read the Gemini API key.
api_key = os.getenv("GEMINI_API_KEY")

# Read the Supabase database connection string.
database_url = os.getenv("SUPABASE_DB_URL")

# Stop if the Gemini API key is missing.
if not api_key:
    raise ValueError("GEMINI_API_KEY was not found.")

# Stop if the Supabase connection string is missing.
if not database_url:
    raise ValueError("SUPABASE_DB_URL was not found.")

# Create the Gemini client.
gemini_client = genai.Client(api_key=api_key)

# Select the Gemini model used in this project.
GEMINI_MODEL = "gemini-3.5-flash-lite"


# ==========================================
# 3. GET AVAILABLE PDF DOCUMENTS
# ==========================================

# Retrieve the names of PDFs stored in Supabase.
def get_available_pdfs():

    # Connect to the Supabase PostgreSQL database.
    with psycopg.connect(
        database_url,
        connect_timeout=10,
        prepare_threshold=0
    ) as connection:

        # Create a cursor for database queries.
        with connection.cursor() as cursor:

            # Retrieve unique PDF filenames.
            cursor.execute("""
                SELECT DISTINCT filename
                FROM public.pdf_chunks
                ORDER BY filename
            """)

            # Extract the filenames from the query results.
            available_pdfs = [
                row[0]
                for row in cursor.fetchall()
            ]

    # Return the available PDF filenames.
    return available_pdfs


# ==========================================
# 4. QUESTION CLASSIFICATION FUNCTION
# ==========================================

# Identify which information source is needed for a question.
def classify_question(question):

    # Reject empty questions.
    if not isinstance(question, str) or not question.strip():
        raise ValueError("Question cannot be empty.")

    # Retrieve available PDF filenames from Supabase.
    available_pdfs = get_available_pdfs()

    # Convert the PDF filenames into readable text.
    pdf_context = (
        "\n".join(available_pdfs)
        if available_pdfs
        else "No PDF documents uploaded."
    )

    # Prepare instructions for Gemini.
    prompt = f"""
    You are a question-routing assistant for a Business Intelligence
    and AI Copilot application.

    The application has two information sources:

    1. BUSINESS:
       A structured business database containing products, sales,
       regions, quantities and revenue.

    2. PDF:
       Uploaded PDF documents stored in a document retrieval system.

    AVAILABLE UPLOADED PDF DOCUMENTS:
    {pdf_context}

    Classify the user's question into exactly one category:

    - business:
      Choose this when the question requires information from
      the business database.

    - pdf:
      Choose this when the question relates to the subject matter
      of an uploaded PDF document and requires information from it.

    - both:
      Choose this when answering requires information from BOTH
      the business database and uploaded PDF documents.

    - unclear:
      Choose this when the question is too vague, unrelated to
      the available sources, or cannot be confidently classified.

    Important rules:

    1. Do not answer the user's question.
    2. Do not generate SQL.
    3. Do not invent information.
    4. Use the uploaded PDF filenames to understand available topics.
    5. A question about a topic covered by an uploaded PDF should
       be classified as pdf.
    6. Do not classify every general question as a PDF question.
    7. Choose both only when both information sources are genuinely needed.
    8. Return valid JSON only.

    Required JSON format:

    {{
        "category": "business",
        "reason": "The question requires sales information."
    }}

    User question:
    {question}
    """

    # Ask Gemini to classify the question.
    response = gemini_client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config={
            "response_mime_type": "application/json"
        }
    )

    # Convert Gemini's response into a Python dictionary.
    try:
        result = json.loads(response.text)

    except (json.JSONDecodeError, TypeError):
        raise ValueError("Gemini returned an invalid JSON response.")

    # Define the categories accepted by the application.
    allowed_categories = [
        "business",
        "pdf",
        "both",
        "unclear"
    ]

    # Read the category returned by Gemini.
    category = result.get("category")

    # Reject unsupported categories.
    if category not in allowed_categories:
        raise ValueError("Gemini returned an invalid question category.")

    # Read the explanation returned by Gemini.
    reason = result.get("reason")

    # Check that the explanation is valid.
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("Gemini did not provide a classification reason.")

    # Return the classification result.
    return {
        "category": category,
        "reason": reason.strip()
    }


# ==========================================
# 5. TEST THE QUESTION ROUTER
# ==========================================

# Run these tests only when this file is executed directly.
if __name__ == "__main__":

    # Prepare sample questions for testing.
    test_questions = [
        "Which product generated the highest revenue?",
        "Who excavated Harappa?",
        "Compare the business sales with the information in the uploaded PDF.",
        "Tell me something interesting."
    ]

    # Process each sample question.
    for question in test_questions:

        # Display the question.
        print("\nQuestion:", question)

        try:
            # Classify the question.
            result = classify_question(question)

            # Display the classification.
            print("Router result:", json.dumps(result, indent=2))

        except Exception as error:

            # Display any errors encountered during testing.
            print("Error:", str(error))
