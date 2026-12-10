# ==========================================
# 1. IMPORT REQUIRED LIBRARIES
# ==========================================

# Import FastAPI tools for creating API endpoints.
from fastapi import FastAPI, UploadFile, File, HTTPException, Query

# Import BaseModel to validate user input.
from pydantic import BaseModel

# Import SQLite for business database operations.
import sqlite3

# Import PyMuPDF for extracting text from PDF files.
import fitz

# Import ChromaDB for storing and retrieving document chunks.
import chromadb

# Import Sentence Transformers for generating embeddings.
from sentence_transformers import SentenceTransformer

# Import regular expressions for splitting PDF text into sentences.
import re

# Import JSON tools for processing Gemini responses.
import json

# Import Gemini SDK.
from google import genai

# Import operating system tools.
import os

# Import tools for loading environment variables.
from dotenv import load_dotenv

# Import SQLGlot to inspect and validate generated SQL.
import sqlglot

# Generate unique IDs for new chat conversations.
import uuid

# Import tools for locating and serving frontend files.
from pathlib import Path
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles


# ==========================================
# 2. APPLICATION AND AI CONFIGURATION
# ==========================================

# Create the FastAPI application.
app = FastAPI(title="Business Intelligence AI Copilot")

# Find the frontend folder inside the main project folder.
FRONTEND_DIR = Path(__file__).resolve().parent / "frontend"

# Make the frontend CSS and JavaScript files available to the browser.
app.mount(
    "/static",
    StaticFiles(directory=str(FRONTEND_DIR / "static")),
    name="static"
)

# Load the Gemini API key from the project .env file.
load_dotenv(".env", override=True)

# Read the Gemini API key.
api_key = os.getenv("GEMINI_API_KEY")

# Stop the application if the API key is missing.
if not api_key:
    raise ValueError("Gemini API key not found.")

# Create the Gemini API client.
gemini_client = genai.Client(api_key=api_key)

# Load the embedding model once when the application starts.
model = SentenceTransformer("all-MiniLM-L6-v2")

# Create a persistent ChromaDB database.
chroma_client = chromadb.PersistentClient(path="./chroma_pdf_db")

# Create or retrieve the PDF document collection.
collection = chroma_client.get_or_create_collection(
    name="pdf_documents"
)



# ==========================================
# 3. USER REQUEST MODELS
# ==========================================

# Define the information a user can provide for a business question.
class BusinessQuestion(BaseModel):
    question: str

    # Optional hint to help AI identify the correct database table.
    table_hint: str | None = None

    # Optional explanation of what data the user wants.
    additional_context: str | None = None


# Define the request structure for the unified chat endpoint.
class ChatRequest(BaseModel):

    # Store the user's question.
    question: str

    # Store the selected information source.
    # The user can choose business, pdf, or both.
    source: str

    # Store whether PDF search should use every PDF or selected PDFs.
    pdf_scope: str = "all"

    # Store the selected PDF filenames when selected-only mode is used.
    pdf_filenames: list[str] | None = None

    # Store the conversation ID for follow-up questions.
    thread_id: str | None = None


# Define the request structure for removing a stored PDF.
class PdfDeleteRequest(BaseModel):

    # Store the exact filename to remove from ChromaDB.
    filename: str


# ==========================================
# 4. DATABASE CONNECTION FUNCTIONS
# ==========================================

# Create a normal connection to the business database.
def get_db_connection():

    # Open the SQLite database.
    connection = sqlite3.connect("business_data.db")

    # Allow database rows to be accessed using column names.
    connection.row_factory = sqlite3.Row

    # Return the database connection.
    return connection


# Create a read-only connection for AI-generated SQL queries.
def get_readonly_db_connection():

    # Open the database in read-only mode.
    connection = sqlite3.connect(
        "file:business_data.db?mode=ro",
        uri=True,
        timeout=5
    )

    # Return query results using column names.
    connection.row_factory = sqlite3.Row

    # Prevent database changes through this connection.
    connection.execute("PRAGMA query_only = ON")

    # Return the protected connection.
    return connection


# Retrieve the actual database tables and columns.
def get_database_schema():

    # Connect to the business database.
    connection = get_db_connection()

    try:
        # Create a cursor to execute database commands.
        cursor = connection.cursor()

        # Retrieve all table names.
        cursor.execute("""
            -- Find all user-created database tables.
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
            AND name NOT LIKE 'sqlite_%'
        """)

        # Retrieve the table names.
        tables = cursor.fetchall()

        # Create a dictionary to store the database structure.
        schema = {}

        # Process each table.
        for table in tables:

            # Get the current table name.
            table_name = table["name"]

            # Retrieve the columns and their data types.
            cursor.execute(f'PRAGMA table_info("{table_name}")')

            # Store the column information.
            columns = cursor.fetchall()

            # Add the table and its columns to the schema.
            schema[table_name] = [
                {
                    "column_name": column["name"],
                    "data_type": column["type"]
                }
                for column in columns
            ]

        # Return the complete database structure.
        return schema

    finally:
        # Close the database connection.
        connection.close()


# ==========================================
# 5. SQL VALIDATION AND PROCESSING FUNCTIONS
# ==========================================

# Validate SQL generated by Gemini before database execution.
def validate_sql_query(sql_query):

    try:
        # Parse the generated SQL using SQLite syntax.
        parsed_queries = sqlglot.parse(
            sql_query,
            read="sqlite"
        )

        # Reject empty SQL or multiple SQL statements.
        if len(parsed_queries) != 1 or parsed_queries[0] is None:
            return False, "Only one SQL statement is allowed."

        # Get the parsed SQL statement.
        parsed = parsed_queries[0]

        # Allow only SELECT queries.
        if not isinstance(parsed, sqlglot.exp.Query):
            return False, "Only SELECT queries are allowed."

        # Reject queries that attempt to write data.
        if parsed.find(sqlglot.exp.Into):
            return False, "SELECT INTO operations are not allowed."

        if parsed.find(sqlglot.exp.Command):
            return False, "SQL commands are not allowed."

        # Reject SELECT statements that read from attached databases.
        for table in parsed.find_all(sqlglot.exp.Table):

            if table.db or table.catalog:
                return False, "Access to external databases is not allowed."

        # Convert the validated query back into SQLite SQL.
        safe_sql = parsed.sql(dialect="sqlite")

        # Return the validated SQL.
        return True, safe_sql

    except Exception:
        # Reject SQL that cannot be parsed.
        return False, "Invalid SQL query."


# Add a maximum row limit to SQL queries.
def add_sql_row_limit(sql_query, max_rows=100):

    # Parse the validated SQL query.
    parsed = sqlglot.parse_one(
        sql_query,
        read="sqlite"
    )

    # Add a LIMIT clause if the query does not already have one.
    if not parsed.args.get("limit"):
        parsed = parsed.limit(max_rows)

    # Convert the query back into SQLite SQL.
    return parsed.sql(dialect="sqlite")


# Generate an SQL query from the user's natural-language question.
def generate_sql_from_question(
    question,
    table_hint=None,
    additional_context=None
):

    # Get the available database tables and their columns.
    schema = get_database_schema()

    # Convert the schema into readable text for Gemini.
    schema_text = json.dumps(schema, indent=2)

    # Prepare optional table information supplied by the user.
    user_context = f"""
    User-selected table: {table_hint or "Not specified"}
    Additional context: {additional_context or "Not specified"}
    """

    # Give Gemini instructions for generating a safe SQL query.
    prompt = f"""
    You are a Text-to-SQL assistant.

    Database schema:
    {schema_text}

    User question:
    {question}

    Additional user context:
    {user_context}

    Instructions:
    1. Generate only SQLite SELECT queries.
    2. Use only tables and columns present in the database schema.
    3. If the user specifies a table, use that table as a constraint.
    4. Do not invent tables or columns.
    5. Return valid JSON in this exact format:
       {{"sql": "SELECT ..."}}
    6. Do not include Markdown or explanations.
    """

    # Send the prompt to Gemini and request a JSON response.
    response = gemini_client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config={
            "response_mime_type": "application/json"
        }
    )

    # Convert Gemini's JSON response into a Python dictionary.
    try:
        response_data = json.loads(response.text)

    except (json.JSONDecodeError, TypeError):
        raise HTTPException(
            status_code=502,
            detail="Gemini returned an invalid JSON response."
        )

    # Extract the generated SQL query.
    sql_query = response_data.get("sql")

    # Reject an empty or invalid SQL response.
    if not isinstance(sql_query, str) or not sql_query.strip():
        raise HTTPException(
            status_code=400,
            detail="AI could not generate a valid SQL query."
        )

    # Return the generated SQL.
    return sql_query


# Execute validated SQL using a read-only database connection.
def execute_readonly_sql(sql_query):

    # Open the protected database connection.
    connection = get_readonly_db_connection()

    try:
        # Retrieve the names of permitted business tables.
        allowed_tables = set(get_database_schema().keys())

        # Parse the SQL query.
        parsed = sqlglot.parse_one(
            sql_query,
            read="sqlite"
        )

        # Reject queries that reference tables outside our schema.
        for table in parsed.find_all(sqlglot.exp.Table):

            if table.name not in allowed_tables:
                raise HTTPException(
                    status_code=400,
                    detail=f"Access to table '{table.name}' is not allowed."
                )

        # Stop queries that consume too many SQLite processing operations.
        connection.set_progress_handler(
            lambda: 1,
            1000000
        )

        # Execute the SQL query.
        cursor = connection.execute(sql_query)

        # Retrieve a maximum of 100 result rows.
        rows = cursor.fetchmany(100)

        # Convert database rows into JSON-friendly dictionaries.
        results = [dict(row) for row in rows]

        # Return the actual database results.
        return results

    except sqlite3.Error as error:

        # Return a clear error if SQLite cannot execute the query.
        raise HTTPException(
            status_code=400,
            detail=f"SQL execution failed: {str(error)}"
        )

    finally:
        # Always close the database connection.
        connection.close()


# ==========================================
# 6. PDF PROCESSING HELPER FUNCTIONS
# ==========================================

# Divide PDF text into larger, overlapping chunks while preserving sentences.
def create_chunks(text, max_chars=900, overlap_sentences=2):

    # Remove unnecessary line breaks and extra spaces.
    cleaned_text = " ".join(text.split())

    # Split the text into sentences.
    sentences = re.split(
        r'(?<!\d\.)(?<=[.!?])\s+',
        cleaned_text
    )

    # Prepare a list to store the final chunks.
    chunks = []

    # Temporarily collect sentences for the current chunk.
    current_sentences = []

    # Process each sentence.
    for sentence in sentences:

        # Remove unnecessary spaces.
        sentence = sentence.strip()

        # Ignore empty sentences.
        if not sentence:
            continue

        # Handle an unusually long sentence without losing its text.
        if len(sentence) > max_chars:

            # Save any sentences already collected.
            if current_sentences:
                chunks.append(" ".join(current_sentences))
                current_sentences = []

            # Split the long sentence into overlapping character windows.
            overlap_chars = 150
            step_size = max_chars - overlap_chars

            for start_position in range(0, len(sentence), step_size):

                # Extract the current window from the long sentence.
                sentence_window = sentence[
                    start_position:start_position + max_chars
                ]

                # Save the window when it contains text.
                if sentence_window.strip():
                    chunks.append(sentence_window.strip())

                # Stop after the final window has been saved.
                if start_position + max_chars >= len(sentence):
                    break

            continue

        # Check whether adding this sentence exceeds the chunk size.
        proposed_chunk = " ".join(
            current_sentences + [sentence]
        )

        if current_sentences and len(proposed_chunk) > max_chars:

            # Save the completed chunk.
            chunks.append(" ".join(current_sentences))

            # Carry the last few sentences into the next chunk.
            # This overlap preserves context across chunk boundaries.
            current_sentences = current_sentences[-overlap_sentences:]

            # Remove older overlap sentences if the next chunk is still too large.
            while current_sentences and len(
                " ".join(current_sentences + [sentence])
            ) > max_chars:
                current_sentences.pop(0)

            # Add the current sentence to the new chunk.
            current_sentences.append(sentence)

        else:

            # Add the sentence to the current chunk.
            current_sentences.append(sentence)

    # Save the remaining sentences.
    if current_sentences:
        chunks.append(" ".join(current_sentences))

    # Return all generated chunks.
    return chunks




# ==========================================
# 7. BASIC APPLICATION ENDPOINTS
# ==========================================

# Display the frontend when someone opens the application homepage.
@app.get("/")
def home():

    # Return the frontend HTML file.
    return FileResponse(FRONTEND_DIR / "index.html")


# Check the application health status.
@app.get("/health")
def health_check():

    # Return a healthy status.
    return {"status": "healthy"}


# ==========================================
# 8. BUSINESS DATABASE ENDPOINTS
# ==========================================

# Retrieve the actual database tables and columns.
@app.get("/database-schema")
def database_schema():

    # Retrieve the database structure.
    schema = get_database_schema()

    # Return the structure as JSON.
    return {
        "message": "Database schema retrieved successfully",
        "schema": schema
    }


# Retrieve total revenue grouped by region.
@app.get("/business-data/sales-by-region")
def get_sales_by_region():

    # Connect to the business database.
    connection = get_db_connection()

    try:
        # Create a cursor to execute the SQL query.
        cursor = connection.cursor()

        # Calculate total revenue for each region.
        cursor.execute("""
            -- Calculate revenue by multiplying quantity and unit price.
            SELECT
                regions.region_name,
                SUM(sales.quantity * products.unit_price) AS total_revenue
            FROM sales
            JOIN products
                ON sales.product_id = products.product_id
            JOIN regions
                ON sales.region_id = regions.region_id
            GROUP BY regions.region_name
            ORDER BY total_revenue DESC
        """)

        # Retrieve all rows returned by the SQL query.
        results = cursor.fetchall()

        # Return the results as JSON.
        return {
            "report": "Revenue by region",
            "results": [
                {
                    "region": row["region_name"],
                    "total_revenue": row["total_revenue"]
                }
                for row in results
            ]
        }

    finally:
        # Close the database connection.
        connection.close()


# Answer business questions using the existing predefined SQL query.
@app.post("/ask-business-data")
def ask_business_data(request: BusinessQuestion):

    # Connect to the business database.
    connection = get_db_connection()

    try:
        # Create a cursor to execute the SQL query.
        cursor = connection.cursor()

        # Retrieve total revenue for each region.
        cursor.execute("""
            -- Calculate revenue for each region.
            SELECT
                regions.region_name,
                SUM(sales.quantity * products.unit_price) AS total_revenue
            FROM sales
            JOIN products
                ON sales.product_id = products.product_id
            JOIN regions
                ON sales.region_id = regions.region_id
            GROUP BY regions.region_name
            ORDER BY total_revenue DESC
        """)

        # Retrieve all query results.
        results = cursor.fetchall()

        # Convert database rows into a list of dictionaries.
        business_data = [
            {
                "region": row["region_name"],
                "total_revenue": row["total_revenue"]
            }
            for row in results
        ]

    finally:
        # Close the database connection.
        connection.close()

    # Prepare instructions and business data for Gemini.
    prompt = f"""
    You are a business data analysis assistant.

    Answer the user's question using ONLY the business data provided.

    Do not invent figures or use outside information.
    Give a clear and simple answer.

    The data does not specify a currency.
    Therefore, do not add currency symbols or assume a currency.

    Business data:
    {business_data}

    User question:
    {request.question}
    """

    # Send the question and business data to Gemini.
    response = gemini_client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt
    )

    # Return the answer to the user.
    return {
        "question": request.question,
        "answer": response.text
    }


# ==========================================
# 9. DYNAMIC TEXT-TO-SQL ENDPOINTS
# ==========================================

# Test dynamic SQL generation using Gemini.
@app.post("/test-generate-sql")
def test_generate_sql(request: BusinessQuestion):

    # Generate SQL using the question and optional user context.
    generated_sql = generate_sql_from_question(
        request.question,
        request.table_hint,
        request.additional_context
    )

    # Validate the SQL generated by Gemini.
    is_valid, validation_result = validate_sql_query(
        generated_sql
    )

    # Reject the query if validation fails.
    if not is_valid:
        raise HTTPException(
            status_code=400,
            detail=validation_result
        )

    # Add the default row limit.
    limited_sql = add_sql_row_limit(validation_result)

    # Return the generated and validated SQL.
    return {
        "question": request.question,
        "table_hint": request.table_hint,
        "additional_context": request.additional_context,
        "generated_sql": generated_sql,
        "validated_sql": validation_result,
        "limited_sql": limited_sql,
        "validation_status": "passed"
    }


# Test the complete dynamic SQL generation and execution process.
@app.post("/test-execute-sql")
def test_execute_sql(request: BusinessQuestion):

    # Generate SQL using the question and optional user context.
    generated_sql = generate_sql_from_question(
        request.question,
        request.table_hint,
        request.additional_context
    )

    # Validate the generated SQL.
    is_valid, validation_result = validate_sql_query(
        generated_sql
    )

    # Stop if the SQL is invalid.
    if not is_valid:
        raise HTTPException(
            status_code=400,
            detail=validation_result
        )

    # Apply the default row limit.
    limited_sql = add_sql_row_limit(validation_result)

    # Execute the query against the actual business database.
    results = execute_readonly_sql(limited_sql)

    # Return the generated SQL and actual database results.
    return {
        "question": request.question,
        "table_hint": request.table_hint,
        "additional_context": request.additional_context,
        "generated_sql": generated_sql,
        "executed_sql": limited_sql,
        "results": results,
        "total_rows": len(results),
        "message": "Dynamic SQL executed successfully"
    }


# Answer business questions using ambiguity detection,
# dynamic SQL execution and Gemini explanations.
@app.post("/ask-business-data-dynamic")
def ask_business_data_dynamic(request: BusinessQuestion):

    # First, understand the user's question and check for ambiguity.
    analysis = analyze_business_question(
        request.question,
        request.table_hint,
        request.additional_context
    )

    # If the question is unclear, return the clarification request.
    # No SQL will be executed in this case.
    if analysis["status"] == "clarification_needed":
        return {
            "question": request.question,
            "status": "clarification_needed",
            "message": analysis.get("message"),
            "clarification_question": analysis.get(
                "clarification_question"
            ),
            "selected_tables": analysis.get("selected_tables", []),
            "generated_sql": None,
            "executed_sql": None,
            "results": None,
            "answer": None
        }

    # Get the SQL generated during question analysis.
    generated_sql = analysis["sql"]

    # Validate the generated SQL before execution.
    is_valid, validation_result = validate_sql_query(
        generated_sql
    )

    # Reject the query if validation fails.
    if not is_valid:
        raise HTTPException(
            status_code=400,
            detail=validation_result
        )

    # Apply the row limit.
    limited_sql = add_sql_row_limit(validation_result)

    # Execute the query against the read-only database.
    results = execute_readonly_sql(limited_sql)

    # Prepare the retrieved data for Gemini.
    prompt = f"""
    You are a business intelligence assistant.

    Answer the user's question using ONLY the database results below.

    Rules:
    1. Do not invent figures or information.
    2. Explain the results in simple, clear language.
    3. If the results are empty, say that no matching data was found.
    4. Do not assume a currency.
    5. Do not add currency symbols.
    6. Mention relevant figures from the results.

    User question:
    {request.question}

    Database results:
    {json.dumps(results, indent=2)}

    Provide a concise business explanation.
    """

    # Ask Gemini to explain the actual database results.
    response = gemini_client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt
    )

    # Return the SQL, database results and AI explanation.
    return {
        "question": request.question,
        "status": "ready",
        "table_hint": request.table_hint,
        "additional_context": request.additional_context,
        "selected_tables": analysis.get("selected_tables", []),
        "generated_sql": generated_sql,
        "executed_sql": limited_sql,
        "results": results,
        "answer": response.text,
        "message": "Business question answered successfully"
    }


# ==========================================
# 10. BUSINESS QUESTION AMBIGUITY DETECTION
# ==========================================

# Ask Gemini whether the user's question is clear enough to generate SQL.
def analyze_business_question(
    question,
    table_hint=None,
    additional_context=None
):

    # Retrieve the available database tables and columns.
    schema = get_database_schema()

    # Convert the database schema into readable JSON.
    schema_text = json.dumps(schema, indent=2)

    # Prepare the user's optional table and context information.
    user_context = f"""
    User-selected table: {table_hint or "Not specified"}
    Additional context: {additional_context or "Not specified"}
    """

    # Give Gemini instructions to identify ambiguity before generating SQL.
    prompt = f"""
    You are an intelligent business database assistant.

    Your first responsibility is to understand the user's question.
    Do not assume which table the user means when the question is ambiguous.

    Available database schema:
    {schema_text}

    User question:
    {question}

    Additional user context:
    {user_context}

    Follow these rules:

    1. Identify which tables are relevant to the user's question.
    2. If exactly one interpretation is reasonably clear, return status "ready".
    3. If multiple tables or interpretations could answer the question,
       return status "clarification_needed".
    4. If the user has provided a valid table hint, consider it when
       interpreting the question.
    5. If the table hint does not exist in the database, ask the user
       to provide a valid table name.
    6. Do not guess the meaning of unclear business terms.
    7. Do not generate SQL when clarification is needed.
    8. When the question is clear, generate a SQLite SELECT query.
    9. Use only tables and columns from the provided schema.
    10. Do not generate INSERT, UPDATE, DELETE, DROP or other
        database modification commands.

    Return valid JSON only, using this structure:

    When the question is clear:
    {{
        "status": "ready",
        "message": "The question is clear.",
        "clarification_question": null,
        "selected_tables": ["table_name"],
        "sql": "SELECT ..."
    }}

    When clarification is required:
    {{
        "status": "clarification_needed",
        "message": "More information is required.",
        "clarification_question": "Which information do you mean?",
        "selected_tables": [],
        "sql": null
    }}
    """

    # Send the question and schema to Gemini.
    response = gemini_client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config={
            "response_mime_type": "application/json"
        }
    )

    # Convert Gemini's JSON response into a Python dictionary.
    try:
        result = json.loads(response.text)

    except (json.JSONDecodeError, TypeError):
        raise HTTPException(
            status_code=502,
            detail="Gemini returned an invalid JSON response."
        )

    # Check whether Gemini returned an accepted status.
    if result.get("status") not in ["ready", "clarification_needed"]:
        raise HTTPException(
            status_code=502,
            detail="Gemini returned an invalid question-analysis status."
        )

    # If clarification is required, return the clarification request.
    if result["status"] == "clarification_needed":

        clarification = result.get("clarification_question")

        # Ensure Gemini provided a usable clarification question.
        if not isinstance(clarification, str) or not clarification.strip():
            raise HTTPException(
                status_code=502,
                detail="Gemini did not provide a clarification question."
            )

        return result

    # If the question is clear, ensure Gemini generated SQL.
    sql_query = result.get("sql")

    if not isinstance(sql_query, str) or not sql_query.strip():
        raise HTTPException(
            status_code=502,
            detail="Gemini did not generate SQL for the clear question."
        )

    # Return the question analysis and generated SQL.
    return result


# Test the question-understanding and ambiguity-detection process.
@app.post("/test-question-understanding")
def test_question_understanding(request: BusinessQuestion):

    # Ask Gemini to analyze the user's question.
    analysis = analyze_business_question(
        request.question,
        request.table_hint,
        request.additional_context
    )

    # Return the analysis without executing any SQL.
    return {
        "question": request.question,
        "table_hint": request.table_hint,
        "additional_context": request.additional_context,
        "status": analysis["status"],
        "message": analysis.get("message"),
        "clarification_question": analysis.get("clarification_question"),
        "selected_tables": analysis.get("selected_tables", []),
        "generated_sql": analysis.get("sql"),
        "message_from_application": "Question analysis completed. No SQL was executed."
    }


# ==========================================
# 10B. SQL TESTING ENDPOINTS
# ==========================================

# Temporarily test the SQL validation function.
@app.get("/test-sql-validation")
def test_sql_validation():

    # Prepare examples of safe and unsafe SQL queries.
    test_queries = [
        "SELECT * FROM products",
        "SELECT SUM(quantity) FROM sales",
        "DELETE FROM sales",
        "DROP TABLE products",
        "SELECT * FROM products; DELETE FROM sales"
    ]

    # Store the validation results.
    results = []

    # Test each SQL query.
    for query in test_queries:

        # Check whether the SQL query is safe.
        is_valid, result = validate_sql_query(query)

        # Store the query and its validation result.
        results.append({
            "query": query,
            "is_valid": is_valid,
            "result": result
        })

    # Return all test results.
    return {
        "message": "SQL validation tests completed",
        "results": results
    }


# Temporarily test the SQL row-limit function.
@app.get("/test-sql-row-limit")
def test_sql_row_limit():

    # Prepare queries with and without an existing LIMIT.
    test_queries = [
        "SELECT * FROM products",
        "SELECT * FROM sales LIMIT 5",
        "SELECT region_id, SUM(quantity) FROM sales GROUP BY region_id"
    ]

    # Store the test results.
    results = []

    # Process each query.
    for query in test_queries:

        # Add the default row limit when needed.
        limited_query = add_sql_row_limit(query)

        # Store the original and modified queries.
        results.append({
            "original_query": query,
            "limited_query": limited_query
        })

    # Return the test results.
    return {
        "message": "SQL row-limit tests completed",
        "results": results
    }


# Temporarily test read-only database protection.
@app.get("/test-readonly-database")
def test_readonly_database():

    # Prepare one safe query and two database modification attempts.
    test_queries = [
        "SELECT * FROM products",
        "DELETE FROM sales",
        "DROP TABLE products"
    ]

    # Store the results of each test.
    results = []

    # Test each SQL query separately.
    for query in test_queries:

        # Open a protected read-only connection.
        connection = get_readonly_db_connection()

        try:
            # Attempt to execute the SQL query.
            cursor = connection.execute(query)

            # Fetch results only when the query is a SELECT.
            if query.strip().upper().startswith("SELECT"):
                rows = cursor.fetchall()

                results.append({
                    "query": query,
                    "blocked": False,
                    "rows_returned": len(rows),
                    "message": "SELECT query executed successfully"
                })

        except sqlite3.Error as error:

            # Record database errors for blocked operations.
            results.append({
                "query": query,
                "blocked": True,
                "message": str(error)
            })

        finally:
            # Close the database connection.
            connection.close()

    # Return the test results.
    return {
        "message": "Read-only database tests completed",
        "results": results
    }


# ==========================================
# 11. PDF UPLOAD ENDPOINT
# ==========================================

# Upload a PDF, extract text, create embeddings and store everything.
@app.post("/upload-pdf")
async def upload_pdf(file: UploadFile = File(...)):

    # Check whether the uploaded file is a PDF.
    if not file.filename or not file.filename.lower().endswith(".pdf"):

        raise HTTPException(
            status_code=400,
            detail="Only PDF files are allowed"
        )

    # Read the uploaded PDF into memory.
    pdf_content = await file.read()

    try:
        # Open the PDF using PyMuPDF.
        document = fitz.open(
            stream=pdf_content,
            filetype="pdf"
        )

        # Prepare lists to collect text and metadata.
        all_chunks = []
        all_ids = []
        all_metadata = []

        # Process each PDF page separately.
        for page_number, page in enumerate(document, start=1):

            # Extract text from the current page.
            page_text = page.get_text()

            # Divide the page text into smaller chunks.
            page_chunks = create_chunks(page_text)

            # Process each chunk from this page.
            for chunk_number, chunk_text in enumerate(
                page_chunks, start=1
            ):

                # Create a predictable ID for each PDF chunk.
                chunk_id = (
                    f"{file.filename}_page_{page_number}_chunk_{chunk_number}"
                )

                # Save the chunk text.
                all_chunks.append(chunk_text)

                # Save its unique ID.
                all_ids.append(chunk_id)

                # Save the original PDF and page information.
                all_metadata.append({
                    "filename": file.filename,
                    "page": page_number,
                    "chunk": chunk_number
                })

        # Get the total number of PDF pages before closing it.
        total_pages = len(document)

        # Close the PDF document.
        document.close()

        # Stop if the PDF contains no extractable text.
        if not all_chunks:

            raise HTTPException(
                status_code=400,
                detail="No extractable text found in this PDF"
            )

        # Convert every PDF chunk into an embedding vector.
        embeddings = model.encode(all_chunks)

        # Remove previous chunks from this PDF before storing updated chunks.
        collection.delete(where={
            "filename": file.filename
        })

        # Store the original text, embeddings and metadata in ChromaDB.
        collection.upsert(
            ids=all_ids,
            documents=all_chunks,
            embeddings=embeddings.tolist(),
            metadatas=all_metadata
        )

        # Return a summary of the completed upload.
        return {
            "filename": file.filename,
            "total_pages": total_pages,
            "total_chunks": len(all_chunks),
            "stored_in_chromadb": True,
            "message": "PDF processed and stored successfully"
        }

    except HTTPException:
        raise

    except Exception as error:

        # Return an error if PDF processing or storage fails.
        raise HTTPException(
            status_code=400,
            detail=f"Unable to process PDF: {str(error)}"
        )


# ==========================================
# 12. PDF DOCUMENT LIBRARY ENDPOINTS
# ==========================================

# Return a distinct list of PDFs currently stored in ChromaDB.
def get_uploaded_pdf_documents():

    # Retrieve metadata for all stored PDF chunks.
    stored_data = collection.get(
        include=["metadatas"]
    )

    # Group chunks by their original PDF filename.
    documents_by_name = {}

    for metadata in stored_data.get("metadatas") or []:

        # Skip incomplete metadata records.
        filename = metadata.get("filename")
        if not filename:
            continue

        # Create a document record the first time a filename appears.
        if filename not in documents_by_name:
            documents_by_name[filename] = {
                "filename": filename,
                "chunk_count": 0,
                "pages": set()
            }

        # Count the stored chunk.
        documents_by_name[filename]["chunk_count"] += 1

        # Record the page number when it is available.
        page_number = metadata.get("page")
        if page_number is not None:
            documents_by_name[filename]["pages"].add(page_number)

    # Convert page sets into sorted lists for JSON responses.
    documents = []

    for document in documents_by_name.values():
        pages = sorted(document["pages"])
        documents.append({
            "filename": document["filename"],
            "chunk_count": document["chunk_count"],
            "page_count": len(pages),
            "pages": pages
        })

    # Return documents in a predictable alphabetical order.
    documents.sort(key=lambda item: item["filename"].casefold())

    return documents


# Get the uploaded PDF library for the frontend.
@app.get("/pdfs")
def list_uploaded_pdfs():

    # Retrieve all distinct uploaded PDFs.
    documents = get_uploaded_pdf_documents()

    # Return document names and basic metadata.
    return {
        "documents": documents,
        "total_documents": len(documents),
        "total_chunks": sum(item["chunk_count"] for item in documents),
        "default_scope": "all"
    }


# Remove one PDF and all of its chunks from ChromaDB.
@app.post("/pdfs/delete")
def delete_uploaded_pdf(request: PdfDeleteRequest):

    # Remove unnecessary spaces from the supplied filename.
    filename = request.filename.strip()

    # Reject an empty filename.
    if not filename:
        raise HTTPException(
            status_code=400,
            detail="A PDF filename is required."
        )

    # Confirm that the document exists in the PDF library.
    available_filenames = {
        item["filename"] for item in get_uploaded_pdf_documents()
    }

    if filename not in available_filenames:
        raise HTTPException(
            status_code=404,
            detail="The requested PDF was not found."
        )

    # Delete every chunk belonging to this PDF.
    collection.delete(
        where={"filename": filename}
    )

    # Return the refreshed document list.
    documents = get_uploaded_pdf_documents()

    return {
        "deleted_filename": filename,
        "documents": documents,
        "total_documents": len(documents),
        "message": "PDF removed from the document library."
    }


# Validate the requested PDF search scope and return the filename filter.
def resolve_pdf_selection(pdf_scope, pdf_filenames):

    # Normalize the requested search scope.
    scope = (pdf_scope or "all").strip().lower()

    # Retrieve the currently available PDF filenames.
    available_filenames = {
        item["filename"] for item in get_uploaded_pdf_documents()
    }

    # Require at least one uploaded document.
    if not available_filenames:
        raise HTTPException(
            status_code=400,
            detail="No PDFs have been uploaded. Upload at least one PDF first."
        )

    # Search all uploaded documents when all mode is selected.
    if scope == "all":
        return None

    # Reject unsupported search modes.
    if scope != "selected":
        raise HTTPException(
            status_code=400,
            detail="PDF scope must be 'all' or 'selected'."
        )

    # Remove empty entries and duplicate filenames.
    requested_filenames = list(dict.fromkeys(
        filename.strip()
        for filename in (pdf_filenames or [])
        if isinstance(filename, str) and filename.strip()
    ))

    # Require at least one selected PDF in selected-only mode.
    if not requested_filenames:
        raise HTTPException(
            status_code=400,
            detail="Select at least one PDF, or switch to 'Search all uploaded PDFs'."
        )

    # Reject selections that are no longer in the document library.
    unknown_filenames = [
        filename for filename in requested_filenames
        if filename not in available_filenames
    ]

    if unknown_filenames:
        raise HTTPException(
            status_code=400,
            detail=(
                "These selected PDFs are not available: "
                + ", ".join(unknown_filenames)
            )
        )

    return requested_filenames


# ==========================================
# 13. PDF QUESTION-ANSWERING ENDPOINT
# ==========================================

# Retrieve PDF passages and generate answers with verified quotations.
@app.post("/ask-pdf")
def ask_pdf(
    question: str,
    pdf_filenames: list[str] | None = Query(default=None)
):

    # Check whether the PDF collection contains documents.
    if collection.count() == 0:
        raise HTTPException(
            status_code=404,
            detail="No PDF documents have been uploaded yet"
        )

    # Validate selected filenames when a subset was supplied.
    if pdf_filenames is not None:
        selected_filenames = resolve_pdf_selection("selected", pdf_filenames)
    else:
        selected_filenames = None

    # Build the ChromaDB metadata filter for the requested PDF scope.
    pdf_where = None

    if selected_filenames:
        if len(selected_filenames) == 1:
            pdf_where = {"filename": selected_filenames[0]}
        else:
            pdf_where = {"filename": {"$in": selected_filenames}}

    # Retrieve the chunks belonging to the requested document scope.
    document_query = {
        "include": ["documents", "metadatas"]
    }

    if pdf_where is not None:
        document_query["where"] = pdf_where

    active_document = collection.get(**document_query)

    # Check whether the requested documents contain stored text chunks.
    if not active_document["ids"]:
        raise HTTPException(
            status_code=404,
            detail="No stored text chunks were found for the selected PDFs."
        )

    # Prepare the original question and alternative semantic search queries.
    search_queries = [question]

    # Normalize the question for topic detection.
    question_lower = question.casefold()

    # Identify broad questions about occupations or economic activities.
    occupation_terms = (
        "occupation",
        "livelihood",
        "main work",
        "economic activity",
        "economic activities",
        "economy"
    )

    if any(term in question_lower for term in occupation_terms):

        # Search using related terms that may appear in the book.
        search_queries.append(
            "Harappan economic life agriculture farming cultivation "
            "wheat barley crops ploughing irrigation cattle herding "
            "animal husbandry trade crafts pottery metalworking"
        )

    # Add Harappan-specific terminology when the question is about Harappa.
    if "harapp" in question_lower or "indus" in question_lower:

        # Search using common names and related historical vocabulary.
        search_queries.append(
            "Harappan Harappa Indus Valley civilization agriculture "
            "farming cultivation crops plough cattle trade crafts economy"
        )

    # Remove duplicate search queries while preserving their order.
    search_queries = list(dict.fromkeys(search_queries))

    # Convert all search queries into embedding vectors.
    query_embeddings = model.encode(search_queries).tolist()

    # Search the active PDF using vector similarity for each query.
    # Larger chunks are used so relevant sentences retain nearby context.
    # Prepare the vector-search arguments for the selected PDF scope.
    vector_query = {
        "query_embeddings": query_embeddings,
        "n_results": min(20, len(active_document["ids"])),
        "include": ["documents", "metadatas", "distances"]
    }

    # Add a filename filter only when the user selected specific PDFs.
    if pdf_where is not None:
        vector_query["where"] = pdf_where

    # Search the requested documents using vector similarity.
    vector_results = collection.query(**vector_query)

    # Define common question words that should not affect keyword ranking.
    stop_words = {
        "what", "when", "where", "who", "whom", "whose",
        "which", "why", "how", "is", "are", "was", "were",
        "the", "and", "for", "from", "with", "about", "does",
        "did", "has", "have", "explain", "describe", "tell",
        "give", "show", "according", "define", "meaning",
        "please", "can", "could", "would", "should", "its",
        "main", "people", "their", "there", "this", "that"
    }

    # Extract useful words from the original question.
    question_terms = [
        term.casefold()
        for term in re.findall(r"\b[A-Za-z][A-Za-z0-9-]{2,}\b", question)
        if term.casefold() not in stop_words
    ]

    # Prepare keyword weights for the original question terms.
    keyword_weights = {}

    for term in question_terms:

        # Give the topic noun more weight than broad civilization labels.
        if term in {"harappan", "harappa", "indus"}:
            keyword_weights[term] = 1.5
        else:
            keyword_weights[term] = 3.0

    # Add related economic terms for occupation questions.
    occupation_topic_stems = []

    if any(term in question_lower for term in occupation_terms):
        occupation_topic_stems = [
            "agricultur", "farm", "cultivat", "crop", "plough",
            "plow", "wheat", "barley", "irrigat", "pastoral",
            "cattle", "herd", "livestock", "trade", "trader",
            "merchant", "craft", "artisan", "potter", "metalwork",
            "bead", "fishing", "fisher", "sheep", "goat", "econom"
        ]

    # Add occupation-related terms to the local keyword score.
    for term in occupation_topic_stems:
        keyword_weights[term] = max(keyword_weights.get(term, 0), 2.5)

    # Build a lookup of every chunk in the active PDF.
    active_chunks = {}
    chunks_by_page = {}

    for chunk_id, document_text, metadata in zip(
        active_document["ids"],
        active_document["documents"],
        active_document["metadatas"]
    ):

        # Store the chunk text and its original page metadata.
        active_chunks[chunk_id] = {
            "text": document_text,
            "filename": metadata["filename"],
            "page": metadata["page"],
            "chunk": metadata["chunk"],
            "distance": None,
            "lexical_score": 0.0,
            "vector_rank": None
        }

        # Group chunks by page so neighboring chunks can be added as context.
        chunks_by_page.setdefault(metadata["page"], []).append(
            (metadata["chunk"], chunk_id)
        )

    # Sort each page's chunks in their original document order.
    for page_number in chunks_by_page:
        chunks_by_page[page_number].sort(key=lambda item: item[0])

    # Calculate a lexical relevance score for every chunk in the active PDF.
    for chunk_id, chunk in active_chunks.items():

        # Normalize the passage text for matching.
        passage_lower = chunk["text"].casefold()

        # Reward question terms that actually appear in the passage.
        lexical_score = 0.0

        for term, weight in keyword_weights.items():

            # Use substring matching for occupation word stems.
            if term in occupation_topic_stems:
                if term in passage_lower:
                    lexical_score += weight

            # Use whole-word matching for the user's original question terms.
            elif re.search(r"\b" + re.escape(term) + r"\b", passage_lower):
                lexical_score += weight

        # Reward passages that mention both Harappan context and economic activity.
        if occupation_topic_stems:

            has_harappan_context = any(
                context_term in passage_lower
                for context_term in ("harapp", "indus civilization", "indus valley")
            )

            activity_hits = sum(
                1
                for term in occupation_topic_stems
                if term in passage_lower
            )

            if has_harappan_context and activity_hits:
                lexical_score += 2.0

            # Reward passages containing multiple kinds of economic evidence.
            if activity_hits >= 2:
                lexical_score += min(activity_hits, 5) * 0.5

        # Save the calculated keyword score.
        chunk["lexical_score"] = lexical_score

    # Track the best vector distance and rank for each retrieved chunk.
    vector_rank = 0

    for query_index, result_ids in enumerate(vector_results["ids"]):

        # Process the vector results in their returned order.
        for result_index, chunk_id in enumerate(result_ids):
            vector_rank += 1

            # Ignore a result that does not exist in the active PDF lookup.
            if chunk_id not in active_chunks:
                continue

            # Get the distance score for this query result.
            distance = vector_results["distances"][query_index][result_index]

            # Keep the best distance and rank when a chunk appears more than once.
            existing_distance = active_chunks[chunk_id]["distance"]

            if existing_distance is None or distance < existing_distance:
                active_chunks[chunk_id]["distance"] = distance
                active_chunks[chunk_id]["vector_rank"] = vector_rank

    # Select the strongest lexical matches across the entire active PDF.
    lexical_results = sorted(
        active_chunks.items(),
        key=lambda item: item[1]["lexical_score"],
        reverse=True
    )

    # Keep only chunks with at least one meaningful keyword match.
    lexical_results = [
        item for item in lexical_results
        if item[1]["lexical_score"] > 0
    ][:12]

    # Combine vector results and lexical results into one candidate set.
    candidate_ids = set()

    # Include the strongest vector-search results.
    for result_ids in vector_results["ids"]:
        candidate_ids.update(result_ids)

    # Include the strongest lexical matches.
    for chunk_id, chunk in lexical_results:
        candidate_ids.add(chunk_id)

        # Add adjacent chunks from the same page to preserve surrounding context.
        same_page_chunks = chunks_by_page.get(chunk["page"], [])

        for position, (chunk_number, nearby_id) in enumerate(same_page_chunks):

            # Find the current chunk in the page's ordered chunk list.
            if nearby_id == chunk_id:

                # Include the previous chunk when one exists.
                if position > 0:
                    candidate_ids.add(same_page_chunks[position - 1][1])

                # Include the next chunk when one exists.
                if position + 1 < len(same_page_chunks):
                    candidate_ids.add(same_page_chunks[position + 1][1])

                break

    # Create the combined candidate list.
    combined_results = []

    for chunk_id in candidate_ids:

        # Retrieve the complete chunk information.
        chunk = active_chunks[chunk_id]

        # Convert vector distance into a small ranking bonus.
        if chunk["vector_rank"] is not None:
            vector_bonus = 1.0 / (1 + chunk["vector_rank"])
        else:
            vector_bonus = 0.0

        # Give directly relevant keyword matches priority over weak vector matches.
        final_score = chunk["lexical_score"] + vector_bonus

        # Store the final ranking score for sorting and debugging.
        chunk["final_score"] = final_score
        combined_results.append(chunk)

    # Sort candidates by combined lexical and vector relevance.
    combined_results.sort(
        key=lambda item: item["final_score"],
        reverse=True
    )

    # Keep a manageable number of passages for Gemini.
    relevant_results = combined_results[:10]

    # DEBUG: Display retrieval method and selected passages.
    print("\n========== PDF RETRIEVAL DEBUG ==========")
    print(
        "PDF search scope:",
        "All uploaded PDFs" if selected_filenames is None else selected_filenames
    )
    print("Search queries:", search_queries)
    print("Question keywords:", question_terms)
    print("Occupation expansion terms:", occupation_topic_stems)
    print("PDF chunks scanned:", len(active_chunks))
    print("Vector queries:", len(search_queries))
    print("Keyword-ranked chunks:", len(lexical_results))

    for i, result in enumerate(relevant_results):

        print(f"\nPassage {i + 1}:")
        print("Distance:", result["distance"])
        print("Lexical score:", result["lexical_score"])
        print("Combined score:", result["final_score"])
        print("Metadata:", {
            "filename": result["filename"],
            "page": result["page"],
            "chunk": result["chunk"]
        })
        print("Text:", result["text"])

    print("\n=========================================")

    # Stop if no passages were retrieved from the active PDF.
    if not relevant_results:
        return {
            "question": question,
            "answer": "No passages could be retrieved from the active PDF.",
            "retrieved_chunks": 0,
            "sources": [],
            "message": "No matching passages found"
        }

    # Prepare the PDF passages with unique source IDs.
    context = ""

    # Create a dictionary to connect source IDs with original passages.
    source_lookup = {}

    # Add each passage to the context.
    for i, result in enumerate(relevant_results):

        # Create a source ID.
        source_id = f"S{i + 1}"

        # Connect the source ID with its original passage.
        source_lookup[source_id] = result

        # Add the source information and text.
        context += (
            f"\nSource ID: {source_id}\n"
            f"Filename: {result['filename']}\n"
            f"Page: {result['page']}\n"
            f"Passage: {result['text']}\n"
        )

    # Create instructions for Gemini.
    prompt = f"""
    You are a document question-answering assistant.

    Answer the user's question using ONLY the PDF passages below.

    Follow these rules:
    1. Do not use outside knowledge.
    2. Do not invent facts.
    3. If the passages do not answer the question, say so.
    4. Give a simple and direct answer.
    5. Read all supplied passages before deciding whether evidence exists.
    6. For broad questions, combine compatible facts from multiple passages.
    7. Look for relevant evidence expressed through synonyms or related terms.
    8. Cite only source IDs that directly support each claim.
    9. For every citation, provide an exact consecutive quotation
       copied from that source passage.
    10. Do not invent quotations, filenames, pages or source IDs.
    11. If the passages provide only partial evidence, state the limitation
        clearly rather than guessing.
    12. Return valid JSON only. Do not use Markdown code fences.

    Required JSON structure:
    {{
        "answer": "Your answer here",
        "citations": [
            {{
                "source_id": "S1",
                "evidence_quote": "Exact words copied from the passage"
            }}
        ]
    }}

    If no answer is supported, return an empty citations array.

    PDF passages:
    {context}

    User question:
    {question}
    """

    # Ask Gemini to generate an answer with supporting quotations.
    response = gemini_client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config={
            "response_mime_type": "application/json"
        }
    )

    # Read Gemini's response.
    try:
        ai_result = json.loads(response.text)

    except (json.JSONDecodeError, TypeError):
        raise HTTPException(
            status_code=502,
            detail="Gemini returned an invalid JSON response"
        )

    # Extract the generated answer.
    answer = ai_result.get("answer", "")

    # Extract the citations suggested by Gemini.
    ai_citations = ai_result.get("citations", [])

    # DEBUG: Display the citations generated by Gemini.
    print("\n========== GEMINI CITATION DEBUG ==========")
    print(ai_citations)
    print("\n===========================================")

    # Prepare the verified source list.
    verified_sources = []

    # Track source IDs that have already been included.
    used_source_ids = set()

    # Validate every citation.
    for citation in ai_citations:

        # Ignore citation entries that are not JSON objects.
        if not isinstance(citation, dict):
            continue

        # Get the source ID and supporting quotation.
        source_id = citation.get("source_id")
        evidence_quote = citation.get("evidence_quote")

        # Reject unknown source IDs or missing quotations.
        if (
            source_id not in source_lookup
            or not isinstance(evidence_quote, str)
            or not evidence_quote.strip()
            or source_id in used_source_ids
        ):
            continue

        # Get the original retrieved passage.
        original_source = source_lookup[source_id]

        # Normalize text to compare whitespace and letter case.
        normalized_quote = " ".join(
            evidence_quote.casefold().split()
        )

        # Normalize the original passage.
        normalized_passage = " ".join(
            original_source["text"].casefold().split()
        )

        # Accept the citation only if the quotation exists in the passage.
        if normalized_quote not in normalized_passage:
            continue

        # Record the verified source.
        verified_sources.append({
            "filename": original_source["filename"],
            "page": original_source["page"],
            "chunk": original_source["chunk"],
            "evidence_quote": evidence_quote
        })

        # Mark this source as already used.
        used_source_ids.add(source_id)

    # Do not return an unsupported answer without verified citations.
    if not verified_sources:
        return {
            "question": question,
            "answer": "I could not generate an answer with verifiable supporting passages from the active PDF.",
            "retrieved_chunks": len(relevant_results),
            "sources": [],
            "message": "No verifiable citations found"
        }

    # Return the answer and verified supporting sources.
    return {
        "question": question,
        "answer": answer,
        "retrieved_chunks": len(relevant_results),
        "verified_citations": len(verified_sources),
        "sources": verified_sources,
        "message": "AI answer generated with verified source quotations"
    }



# ==========================================
# 13. BUSINESS WORKFLOW HELPER
# ==========================================

# Process business questions through the existing LangGraph workflow.
def run_business_workflow(question, thread_id):

    # Import the compiled LangGraph workflow.
    from conversation_graph import conversation_graph

    # Import the message format required by LangGraph.
    from langchain_core.messages import HumanMessage

    # Configure LangGraph using the conversation ID.
    config = {
        "configurable": {
            "thread_id": thread_id
        }
    }

    # Retrieve the existing conversation state.
    existing_checkpoint = conversation_graph.get_state(config)

    # Get the saved conversation values.
    existing_state = existing_checkpoint.values or {}

    # Check whether the conversation is waiting for clarification.
    if existing_state.get("status") == "waiting_for_clarification":

        # Send the user's reply as clarification.
        workflow_input = {
            "messages": [
                HumanMessage(content=question)
            ],
            "clarification": question
        }

    else:

        # Prevent a completed conversation from being reused.
        if existing_state:
            raise HTTPException(
                status_code=409,
                detail=(
                    "This conversation has already been processed. "
                    "Start a new conversation using a new thread_id."
                )
            )

        # Start a new business-data conversation.
        workflow_input = {
            "messages": [
                HumanMessage(content=question)
            ],
            "original_question": question
        }

    # Execute the LangGraph workflow.
    conversation_graph.invoke(
        workflow_input,
        config=config
    )

    # Retrieve the latest conversation state.
    final_state = conversation_graph.get_state(config).values

    # Return the business workflow results.
    return {
        "thread_id": thread_id,
        "question": final_state.get(
            "original_question",
            question
        ),
        "status": final_state.get("status"),
        "clarification_question": final_state.get(
            "clarification_question"
        ),
        "generated_sql": final_state.get("generated_sql"),
        "executed_sql": final_state.get("executed_sql"),
        "results": final_state.get("query_results"),
        "answer": final_state.get("final_answer")
    }


# ==========================================
# 13.5. SPLIT QUESTIONS BY INFORMATION SOURCE
# ==========================================

# Separate a combined question into business and PDF questions.
def split_question_by_source(question):

    # Ask Gemini to identify which parts need business data
    # and which parts need information from uploaded PDFs.
    prompt = f"""
    You are a question-routing assistant.

    Separate the user's question into two independent questions:

    1. business_question:
       Questions requiring structured business database information,
       such as products, sales, revenue, quantity, and regions.

    2. pdf_question:
       Questions requiring information from uploaded PDF documents.

    RULES:

    - If the question contains both types, separate both.
    - If it only needs business data, set pdf_question to null.
    - If it only needs PDF information, set business_question to null.
    - Do not invent additional questions.
    - Preserve the user's original meaning.
    - Each question must be independently understandable.
    - Return only valid JSON. Do not use Markdown.

    Required JSON format:
    {{
        "business_question": "question or null",
        "pdf_question": "question or null"
    }}

    USER QUESTION:
    {question}
    """

    # Ask Gemini to split the question.
    response = gemini_client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt
    )

    # Read Gemini's response.
    response_text = response.text.strip()

    # Extract the JSON object in case Gemini adds extra text.
    json_match = re.search(
        r"\{.*\}",
        response_text,
        re.DOTALL
    )

    # Reject responses that do not contain JSON.
    if not json_match:
        raise ValueError(
            "Gemini could not separate the business and PDF questions."
        )

    # Convert the JSON response into a Python dictionary.
    questions = json.loads(json_match.group())

    # Extract the business question.
    business_question = questions.get("business_question")

    # Extract the PDF question.
    pdf_question = questions.get("pdf_question")

    # Convert empty values and the string "null" into None.
    if not business_question or str(business_question).strip().lower() == "null":
        business_question = None
    else:
        business_question = str(business_question).strip()

    if not pdf_question or str(pdf_question).strip().lower() == "null":
        pdf_question = None
    else:
        pdf_question = str(pdf_question).strip()

    # Make sure Gemini identified at least one valid question.
    if not business_question and not pdf_question:
        raise ValueError(
            "No valid business or PDF question was generated."
        )

    # Return the separated questions.
    return {
        "business_question": business_question,
        "pdf_question": pdf_question
    }


# ==========================================
# 14. UNIFIED CHAT ENDPOINT
# ==========================================

# Accept a question and the information source selected by the user.
@app.post("/chat")
def chat(request: ChatRequest):

    # Remove unnecessary spaces from the question.
    question = request.question.strip()

    # Reject an empty question.
    if not question:
        raise HTTPException(
            status_code=400,
            detail="Question cannot be empty."
        )

    # Normalize the selected source.
    source = request.source.strip().lower()

    # Define the supported information sources.
    allowed_sources = [
        "business",
        "pdf",
        "both"
    ]

    # Reject unsupported source options.
    if source not in allowed_sources:
        raise HTTPException(
            status_code=400,
            detail="Source must be business, pdf, or both."
        )

    # Reuse the supplied conversation ID when available.
    thread_id = (
        request.thread_id.strip()
        if request.thread_id
        else None
    )

    # Reject an empty conversation ID.
    if request.thread_id is not None and not thread_id:
        raise HTTPException(
            status_code=400,
            detail="Thread ID cannot be empty."
        )

    # Generate a new conversation ID when necessary.
    if not thread_id:
        thread_id = str(uuid.uuid4())

    # Validate PDF scope when the user selected PDF-only mode.
    selected_pdf_filenames = None

    if source == "pdf":
        selected_pdf_filenames = resolve_pdf_selection(
            request.pdf_scope,
            request.pdf_filenames
        )

    try:

        # ==========================================
        # OPTION 1: BUSINESS DATABASE
        # ==========================================

        if source == "business":

            # Execute the business-data workflow.
            business_result = run_business_workflow(
                question,
                thread_id
            )

            # Return the business-data response.
            return {
                "thread_id": thread_id,
                "question": business_result["question"],
                "source": "business",
                "status": business_result["status"],
                "business_data": business_result,
                "pdf_data": None,
                "answer": business_result["answer"],
                "message": "Business workflow executed successfully"
            }

        # ==========================================
        # OPTION 2: PDF DOCUMENTS
        # ==========================================

        elif source == "pdf":

            # Reuse the existing PDF question-answering function.
            pdf_result = ask_pdf(question, selected_pdf_filenames)

            # Return the PDF answer and its citations.
            return {
                "thread_id": thread_id,
                "question": question,
                "source": "pdf",
                "status": "completed",
                "business_data": None,
                "pdf_data": pdf_result,
                "answer": pdf_result["answer"],
                "sources": pdf_result.get("sources", []),
                "message": "PDF workflow executed successfully"
            }

        # ==========================================
        # OPTION 3: BUSINESS DATABASE + PDF
        # ==========================================

        elif source == "both":

            # Separate the user's question by information source.
            separated_questions = split_question_by_source(question)

            # Store the separated business question.
            business_question = separated_questions["business_question"]

            # Store the separated PDF question.
            pdf_question = separated_questions["pdf_question"]

            # Initialize both results.
            business_result = None
            pdf_result = None

            # ==========================================
            # CHECK PDF AVAILABILITY WHEN REQUIRED
            # ==========================================

            # Validate the PDF selection only when this question needs PDF information.
            if pdf_question:
                selected_pdf_filenames = resolve_pdf_selection(
                    request.pdf_scope,
                    request.pdf_filenames
                )

            # ==========================================
            # RUN BUSINESS WORKFLOW WHEN REQUIRED
            # ==========================================

            if business_question:

                # Send only the business-related question to LangGraph.
                business_result = run_business_workflow(
                    business_question,
                    thread_id
                )

            # ==========================================
            # RUN PDF WORKFLOW WHEN REQUIRED
            # ==========================================

            if pdf_question:

                # Send only the PDF-related question to the RAG system.
                pdf_result = ask_pdf(pdf_question, selected_pdf_filenames)

            # ==========================================
            # HANDLE BUSINESS CLARIFICATION
            # ==========================================

            # Check whether the business workflow needs clarification.
            if (
                business_result
                and business_result["status"] == "waiting_for_clarification"
            ):

                # Return the clarification request and any PDF answer.
                return {
                    "thread_id": thread_id,
                    "question": question,
                    "source": "both",
                    "status": "waiting_for_clarification",
                    "clarification_question": (
                        business_result["clarification_question"]
                    ),
                    "business_data": business_result,
                    "pdf_data": pdf_result,
                    "answer": (
                        "The PDF question has been processed. "
                        "Please answer the business clarification question "
                        "to complete the analysis."
                    ),
                    "message": "Business clarification required"
                }

            # ==========================================
            # HANDLE QUESTIONS USING ONLY ONE SOURCE
            # ==========================================

            # If only business data was required, return its answer.
            if business_result and not pdf_result:

                return {
                    "thread_id": thread_id,
                    "question": question,
                    "source": "both",
                    "status": business_result["status"],
                    "business_data": business_result,
                    "pdf_data": None,
                    "answer": business_result["answer"],
                    "message": "Business question processed successfully"
                }

            # If only PDF information was required, return its answer.
            if pdf_result and not business_result:

                return {
                    "thread_id": thread_id,
                    "question": question,
                    "source": "both",
                    "status": "completed",
                    "business_data": None,
                    "pdf_data": pdf_result,
                    "answer": pdf_result["answer"],
                    "sources": pdf_result.get("sources", []),
                    "message": "PDF question processed successfully"
                }

            # ==========================================
            # COMBINE BOTH ANSWERS
            # ==========================================

            # Prepare the results from both information sources.
            combined_context = {
                "business_question": business_question,
                "business_answer": business_result["answer"],
                "business_results": business_result["results"],
                "pdf_question": pdf_question,
                "pdf_answer": pdf_result["answer"],
                "pdf_sources": pdf_result.get("sources", [])
            }

            # Give Gemini instructions to combine both answers.
            prompt = f"""
            You are a Business Intelligence AI assistant.

            Answer the user's original question using the
            business database and PDF results below.

            BUSINESS QUESTION:
            {combined_context["business_question"]}

            BUSINESS DATABASE RESULTS:
            {json.dumps(combined_context["business_results"], indent=2)}

            BUSINESS DATABASE ANSWER:
            {combined_context["business_answer"]}

            PDF QUESTION:
            {combined_context["pdf_question"]}

            PDF DOCUMENT ANSWER:
            {combined_context["pdf_answer"]}

            PDF SOURCES:
            {json.dumps(combined_context["pdf_sources"], indent=2)}

            INSTRUCTIONS:

            1. Use only the supplied information.
            2. Do not invent facts or figures.
            3. Clearly distinguish business and PDF information.
            4. Combine the answers into one understandable response.
            5. Mention when a source does not contain sufficient evidence.
            6. Preserve PDF filenames and page numbers.
            7. Use simple English.

            ORIGINAL USER QUESTION:
            {question}
            """

            # Generate the combined answer using Gemini.
            response = gemini_client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt
            )

            # Return the combined answer and both original results.
            return {
                "thread_id": thread_id,
                "question": question,
                "source": "both",
                "status": "completed",
                "business_data": business_result,
                "pdf_data": pdf_result,
                "answer": response.text,
                "sources": pdf_result.get("sources", []),
                "message": "Combined workflow executed successfully"
            }

    except HTTPException:

        # Preserve intentional HTTP errors.
        raise

    except Exception as error:

        # Return an error if the workflow fails.
        raise HTTPException(
            status_code=500,
            detail=f"Chat workflow failed: {str(error)}"
        )
