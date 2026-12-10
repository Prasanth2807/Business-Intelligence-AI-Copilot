
# ==========================================
# 1. IMPORT REQUIRED LIBRARIES
# ==========================================

# Import FastAPI tools for creating API endpoints.
from fastapi import FastAPI, UploadFile, File, HTTPException, Query

# Import BaseModel to validate user input.
from pydantic import BaseModel

# Import PyMuPDF for extracting text from PDF files.
import fitz

# Import regular expressions for splitting and searching text.
import re

# Import JSON tools for processing Gemini responses.
import json

# Import Gemini SDK.
from google import genai
from google.genai import types

# Import operating system tools.
import os

# Import tools for loading environment variables.
from dotenv import load_dotenv

# Import SQLGlot to inspect and validate generated SQL.
import sqlglot

# Import PostgreSQL tools.
import psycopg
from psycopg.rows import dict_row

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
BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR / "frontend"

# Make the frontend CSS and JavaScript files available.
app.mount(
    "/static",
    StaticFiles(directory=str(FRONTEND_DIR / "static")),
    name="static"
)

# Load local environment variables without overwriting Vercel variables.
load_dotenv(BASE_DIR / ".env", override=False)

# Read the Gemini API key.
api_key = os.getenv("GEMINI_API_KEY")

# Read the Supabase PostgreSQL connection string.
SUPABASE_DB_URL = os.getenv("SUPABASE_DB_URL")

# Stop the application if a required environment variable is missing.
if not api_key:
    raise ValueError("GEMINI_API_KEY environment variable is missing.")

if not SUPABASE_DB_URL:
    raise ValueError("SUPABASE_DB_URL environment variable is missing.")

# Create the Gemini API client.
gemini_client = genai.Client(api_key=api_key)

# Define the Gemini text-generation model.
GEMINI_MODEL = "gemini-3.5-flash-lite"

# Define the Gemini embedding model.
EMBEDDING_MODEL = "gemini-embedding-001"

# Match the 768-dimensional vector column already created in Supabase.
EMBEDDING_DIMENSIONS = 768

# Keep PDF uploads below Vercel's standard request-body limit.
MAX_UPLOAD_BYTES = 4 * 1024 * 1024


# ==========================================
# 3. USER REQUEST MODELS
# ==========================================

# Define the information a user can provide for a business question.
class BusinessQuestion(BaseModel):
    question: str
    table_hint: str | None = None
    additional_context: str | None = None


# Define the request structure for the unified chat endpoint.
class ChatRequest(BaseModel):
    question: str
    source: str
    pdf_scope: str = "all"
    pdf_filenames: list[str] | None = None
    thread_id: str | None = None


# Define the request structure for removing a stored PDF.
class PdfDeleteRequest(BaseModel):
    filename: str


# ==========================================
# 4. DATABASE CONNECTION FUNCTIONS
# ==========================================

# Create a connection to the Supabase PostgreSQL database.
def get_db_connection():

    return psycopg.connect(
        SUPABASE_DB_URL,
        row_factory=dict_row,
        connect_timeout=10
    )


# Create a read-only PostgreSQL connection for AI-generated SQL.
def get_readonly_db_connection():

    connection = get_db_connection()

    try:
        # Prevent data modification in this transaction.
        connection.execute("SET TRANSACTION READ ONLY")

        # Limit how long a generated query can run.
        connection.execute(
            "SET LOCAL statement_timeout = '5000ms'"
        )

        return connection

    except Exception:
        connection.close()
        raise


# Retrieve the actual database tables and columns from Supabase.
def get_database_schema():

    connection = get_db_connection()

    try:
        # Retrieve table and column information from the public schema.
        rows = connection.execute("""
            SELECT
                table_name,
                column_name,
                data_type
            FROM information_schema.columns
            WHERE table_schema = 'public'
            ORDER BY table_name, ordinal_position
        """).fetchall()

        # Organize the database structure into a dictionary.
        schema = {}

        for row in rows:

            table_name = row["table_name"]

            if table_name not in schema:
                schema[table_name] = []

            schema[table_name].append({
                "column_name": row["column_name"],
                "data_type": row["data_type"]
            })

        return schema

    finally:
        connection.close()


# ==========================================
# 5. SQL VALIDATION AND PROCESSING FUNCTIONS
# ==========================================

# Validate SQL generated by Gemini before database execution.
def validate_sql_query(sql_query):

    try:
        # Parse the generated SQL using PostgreSQL syntax.
        parsed_queries = sqlglot.parse(
            sql_query,
            read="postgres"
        )

        # Reject empty SQL or multiple SQL statements.
        if len(parsed_queries) != 1 or parsed_queries[0] is None:
            return False, "Only one SQL statement is allowed."

        parsed = parsed_queries[0]

        # Allow only SELECT queries.
        if not isinstance(parsed, sqlglot.exp.Query):
            return False, "Only SELECT queries are allowed."

        # Reject SELECT INTO operations.
        if parsed.find(sqlglot.exp.Into):
            return False, "SELECT INTO operations are not allowed."

        # Reject SQL commands.
        if parsed.find(sqlglot.exp.Command):
            return False, "SQL commands are not allowed."

        # Reject references to external database schemas.
        for table in parsed.find_all(sqlglot.exp.Table):

            if table.catalog:
                return False, "External database access is not allowed."

            if table.db and table.db.lower() != "public":
                return False, "Only the public schema is allowed."

        # Convert the validated query back into PostgreSQL SQL.
        safe_sql = parsed.sql(dialect="postgres")

        return True, safe_sql

    except Exception:
        return False, "Invalid SQL query."


# Add a maximum row limit to SQL queries.
def add_sql_row_limit(sql_query, max_rows=100):

    parsed = sqlglot.parse_one(
        sql_query,
        read="postgres"
    )

    # Add a LIMIT clause if one does not already exist.
    if not parsed.args.get("limit"):
        parsed = parsed.limit(max_rows)

    return parsed.sql(dialect="postgres")


# Generate SQL from the user's natural-language question.
def generate_sql_from_question(
    question,
    table_hint=None,
    additional_context=None
):

    # Retrieve the actual Supabase database schema.
    schema = get_database_schema()

    schema_text = json.dumps(schema, indent=2)

    user_context = f"""
    User-selected table: {table_hint or "Not specified"}
    Additional context: {additional_context or "Not specified"}
    """

    # Prepare instructions for Gemini.
    prompt = f"""
    You are a Text-to-SQL assistant.

    Database schema:
    {schema_text}

    User question:
    {question}

    Additional user context:
    {user_context}

    Instructions:
    1. Generate only PostgreSQL SELECT queries.
    2. Use only tables and columns in the provided schema.
    3. Use the public schema when qualifying tables.
    4. If the user specifies a table, use it as a constraint.
    5. Do not invent tables or columns.
    6. Do not generate INSERT, UPDATE, DELETE or DDL commands.
    7. Return valid JSON in this exact format:
       {{"sql": "SELECT ..."}}
    8. Do not include Markdown or explanations.
    """

    response = gemini_client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config={
            "response_mime_type": "application/json"
        }
    )

    try:
        response_data = json.loads(response.text)

    except (json.JSONDecodeError, TypeError):
        raise HTTPException(
            status_code=502,
            detail="Gemini returned an invalid JSON response."
        )

    sql_query = response_data.get("sql")

    if not isinstance(sql_query, str) or not sql_query.strip():
        raise HTTPException(
            status_code=400,
            detail="AI could not generate a valid SQL query."
        )

    return sql_query


# Execute validated SQL using a read-only PostgreSQL transaction.
def execute_readonly_sql(sql_query):

    # Retrieve the names of permitted business tables.
    allowed_tables = set(get_database_schema().keys())

    # Parse the SQL query.
    parsed = sqlglot.parse_one(
        sql_query,
        read="postgres"
    )

    # Reject references to tables outside the public schema.
    for table in parsed.find_all(sqlglot.exp.Table):

        if table.name not in allowed_tables:
            raise HTTPException(
                status_code=400,
                detail=f"Access to table '{table.name}' is not allowed."
            )

        if table.db and table.db.lower() != "public":
            raise HTTPException(
                status_code=400,
                detail="Only the public schema is allowed."
            )

    connection = None

    try:
        # Open a protected read-only connection.
        connection = get_readonly_db_connection()

        # Execute the validated query.
        cursor = connection.execute(sql_query)

        # Retrieve no more than 100 rows.
        rows = cursor.fetchmany(100)

        # Return JSON-friendly dictionaries.
        return [dict(row) for row in rows]

    except psycopg.Error as error:
        raise HTTPException(
            status_code=400,
            detail=f"SQL execution failed: {str(error)}"
        )

    finally:
        if connection:
            connection.close()


# ==========================================
# 6. GEMINI EMBEDDING FUNCTIONS
# ==========================================

# Convert text passages into Gemini embedding vectors in manageable batches.
def generate_embeddings(texts, task_type="RETRIEVAL_QUERY"):

    if not texts:
        return []

    all_embeddings = []

    # Process a maximum of 50 texts per API request.
    batch_size = 50

    try:
        for start in range(0, len(texts), batch_size):

            batch = texts[start:start + batch_size]

            response = gemini_client.models.embed_content(
                model=EMBEDDING_MODEL,
                contents=batch,
                config=types.EmbedContentConfig(
                    output_dimensionality=EMBEDDING_DIMENSIONS,
                    task_type=task_type
                )
            )

            batch_embeddings = [
                list(item.values)
                for item in response.embeddings
            ]

            # Verify the number and dimensions of returned embeddings.
            if len(batch_embeddings) != len(batch):
                raise ValueError(
                    "Gemini returned an unexpected number of embeddings."
                )

            for embedding in batch_embeddings:

                if len(embedding) != EMBEDDING_DIMENSIONS:
                    raise ValueError(
                        "Unexpected embedding dimensions."
                    )

            all_embeddings.extend(batch_embeddings)

        return all_embeddings

    except HTTPException:
        raise

    except Exception as error:
        raise HTTPException(
            status_code=502,
            detail=f"Gemini embedding generation failed: {str(error)}"
        )


# Convert an embedding vector into PostgreSQL pgvector format.
def format_embedding(embedding):

    return "[" + ",".join(
        str(float(value)) for value in embedding
    ) + "]"


# ==========================================
# 7. PDF PROCESSING HELPER FUNCTIONS
# ==========================================

# Divide PDF text into overlapping chunks while preserving sentences.
def create_chunks(text, max_chars=900, overlap_sentences=2):

    cleaned_text = " ".join(text.split())

    sentences = re.split(
        r'(?<!\d\.)(?<=[.!?])\s+',
        cleaned_text
    )

    chunks = []
    current_sentences = []

    for sentence in sentences:

        sentence = sentence.strip()

        if not sentence:
            continue

        # Handle unusually long sentences separately.
        if len(sentence) > max_chars:

            if current_sentences:
                chunks.append(" ".join(current_sentences))
                current_sentences = []

            overlap_chars = 150
            step_size = max_chars - overlap_chars

            for start_position in range(0, len(sentence), step_size):

                sentence_window = sentence[
                    start_position:start_position + max_chars
                ]

                if sentence_window.strip():
                    chunks.append(sentence_window.strip())

                if start_position + max_chars >= len(sentence):
                    break

            continue

        proposed_chunk = " ".join(
            current_sentences + [sentence]
        )

        if current_sentences and len(proposed_chunk) > max_chars:

            chunks.append(" ".join(current_sentences))

            # Carry the last few sentences into the next chunk.
            current_sentences = current_sentences[-overlap_sentences:]

            while current_sentences and len(
                " ".join(current_sentences + [sentence])
            ) > max_chars:
                current_sentences.pop(0)

            current_sentences.append(sentence)

        else:
            current_sentences.append(sentence)

    if current_sentences:
        chunks.append(" ".join(current_sentences))

    return chunks


# ==========================================
# 8. BASIC APPLICATION ENDPOINTS
# ==========================================

# Display the frontend when someone opens the application homepage.
@app.get("/")
def home():

    return FileResponse(FRONTEND_DIR / "index.html")


# Check the application health status.
@app.get("/health")
def health_check():

    return {"status": "healthy"}


# ==========================================
# 9. BUSINESS DATABASE ENDPOINTS
# ==========================================

# Retrieve the actual database tables and columns.
@app.get("/database-schema")
def database_schema():

    schema = get_database_schema()

    return {
        "message": "Database schema retrieved successfully",
        "schema": schema
    }


# Retrieve total revenue grouped by region.
@app.get("/business-data/sales-by-region")
def get_sales_by_region():

    connection = get_db_connection()

    try:
        # Calculate total revenue using Supabase business tables.
        results = connection.execute("""
            SELECT
                regions.region_name,
                SUM(sales.quantity * products.unit_price) AS total_revenue
            FROM public.sales AS sales
            JOIN public.products AS products
                ON sales.product_id = products.product_id
            JOIN public.regions AS regions
                ON sales.region_id = regions.region_id
            GROUP BY regions.region_name
            ORDER BY total_revenue DESC
        """).fetchall()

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
        connection.close()


# Answer business questions using the predefined revenue query.
@app.post("/ask-business-data")
def ask_business_data(request: BusinessQuestion):

    connection = get_db_connection()

    try:
        results = connection.execute("""
            SELECT
                regions.region_name,
                SUM(sales.quantity * products.unit_price) AS total_revenue
            FROM public.sales AS sales
            JOIN public.products AS products
                ON sales.product_id = products.product_id
            JOIN public.regions AS regions
                ON sales.region_id = regions.region_id
            GROUP BY regions.region_name
            ORDER BY total_revenue DESC
        """).fetchall()

        business_data = [
            {
                "region": row["region_name"],
                "total_revenue": row["total_revenue"]
            }
            for row in results
        ]

    finally:
        connection.close()

    prompt = f"""
    You are a business data analysis assistant.

    Answer the user's question using ONLY the business data provided.
    Do not invent figures or use outside information.
    Give a clear and simple answer.
    Do not assume a currency or add currency symbols.

    Business data:
    {business_data}

    User question:
    {request.question}
    """

    response = gemini_client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt
    )

    return {
        "question": request.question,
        "answer": response.text
    }


# ==========================================
# 10. DYNAMIC TEXT-TO-SQL ENDPOINTS
# ==========================================

# Test dynamic SQL generation using Gemini.
@app.post("/test-generate-sql")
def test_generate_sql(request: BusinessQuestion):

    generated_sql = generate_sql_from_question(
        request.question,
        request.table_hint,
        request.additional_context
    )

    is_valid, validation_result = validate_sql_query(generated_sql)

    if not is_valid:
        raise HTTPException(
            status_code=400,
            detail=validation_result
        )

    limited_sql = add_sql_row_limit(validation_result)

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

    generated_sql = generate_sql_from_question(
        request.question,
        request.table_hint,
        request.additional_context
    )

    is_valid, validation_result = validate_sql_query(generated_sql)

    if not is_valid:
        raise HTTPException(
            status_code=400,
            detail=validation_result
        )

    limited_sql = add_sql_row_limit(validation_result)
    results = execute_readonly_sql(limited_sql)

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


# ==========================================
# 11. BUSINESS QUESTION AMBIGUITY DETECTION
# ==========================================

# Ask Gemini whether the user's question is clear enough for SQL generation.
def analyze_business_question(
    question,
    table_hint=None,
    additional_context=None
):

    schema = get_database_schema()

    schema_text = json.dumps(schema, indent=2)

    user_context = f"""
    User-selected table: {table_hint or "Not specified"}
    Additional context: {additional_context or "Not specified"}
    """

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

    1. Identify which tables are relevant.
    2. If one interpretation is reasonably clear, return status "ready".
    3. If multiple interpretations are possible, return
       status "clarification_needed".
    4. Consider a valid user table hint.
    5. If the table hint does not exist, ask for a valid table name.
    6. Do not guess unclear business terms.
    7. Do not generate SQL when clarification is needed.
    8. Generate PostgreSQL SELECT SQL when the question is clear.
    9. Use only tables and columns from the schema.
    10. Never generate database modification commands.

    Return valid JSON only.

    When clear:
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

    response = gemini_client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config={
            "response_mime_type": "application/json"
        }
    )

    try:
        result = json.loads(response.text)

    except (json.JSONDecodeError, TypeError):
        raise HTTPException(
            status_code=502,
            detail="Gemini returned an invalid JSON response."
        )

    if result.get("status") not in ["ready", "clarification_needed"]:
        raise HTTPException(
            status_code=502,
            detail="Gemini returned an invalid question-analysis status."
        )

    if result["status"] == "clarification_needed":

        clarification = result.get("clarification_question")

        if not isinstance(clarification, str) or not clarification.strip():
            raise HTTPException(
                status_code=502,
                detail="Gemini did not provide a clarification question."
            )

        return result

    sql_query = result.get("sql")

    if not isinstance(sql_query, str) or not sql_query.strip():
        raise HTTPException(
            status_code=502,
            detail="Gemini did not generate SQL for the clear question."
        )

    return result


# Answer business questions using ambiguity detection and dynamic SQL.
@app.post("/ask-business-data-dynamic")
def ask_business_data_dynamic(request: BusinessQuestion):

    analysis = analyze_business_question(
        request.question,
        request.table_hint,
        request.additional_context
    )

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

    generated_sql = analysis["sql"]

    is_valid, validation_result = validate_sql_query(generated_sql)

    if not is_valid:
        raise HTTPException(
            status_code=400,
            detail=validation_result
        )

    limited_sql = add_sql_row_limit(validation_result)
    results = execute_readonly_sql(limited_sql)

    prompt = f"""
    You are a business intelligence assistant.

    Answer the user's question using ONLY the database results below.

    Rules:
    1. Do not invent figures or information.
    2. Explain the results in simple language.
    3. If results are empty, say no matching data was found.
    4. Do not assume a currency.
    5. Mention relevant figures.

    User question:
    {request.question}

    Database results:
    {json.dumps(results, indent=2)}

    Provide a concise business explanation.
    """

    response = gemini_client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt
    )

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


# Test the question-understanding process without executing SQL.
@app.post("/test-question-understanding")
def test_question_understanding(request: BusinessQuestion):

    analysis = analyze_business_question(
        request.question,
        request.table_hint,
        request.additional_context
    )

    return {
        "question": request.question,
        "table_hint": request.table_hint,
        "additional_context": request.additional_context,
        "status": analysis["status"],
        "message": analysis.get("message"),
        "clarification_question": analysis.get("clarification_question"),
        "selected_tables": analysis.get("selected_tables", []),
        "generated_sql": analysis.get("sql"),
        "message_from_application": (
            "Question analysis completed. No SQL was executed."
        )
    }


# ==========================================
# 12. SQL TESTING ENDPOINTS
# ==========================================

# Test the SQL validation function.
@app.get("/test-sql-validation")
def test_sql_validation():

    test_queries = [
        "SELECT * FROM products",
        "SELECT SUM(quantity) FROM sales",
        "DELETE FROM sales",
        "DROP TABLE products",
        "SELECT * FROM products; DELETE FROM sales"
    ]

    results = []

    for query in test_queries:

        is_valid, result = validate_sql_query(query)

        results.append({
            "query": query,
            "is_valid": is_valid,
            "result": result
        })

    return {
        "message": "SQL validation tests completed",
        "results": results
    }


# Test the SQL row-limit function.
@app.get("/test-sql-row-limit")
def test_sql_row_limit():

    test_queries = [
        "SELECT * FROM products",
        "SELECT * FROM sales LIMIT 5",
        "SELECT region_id, SUM(quantity) FROM sales GROUP BY region_id"
    ]

    results = []

    for query in test_queries:

        limited_query = add_sql_row_limit(query)

        results.append({
            "original_query": query,
            "limited_query": limited_query
        })

    return {
        "message": "SQL row-limit tests completed",
        "results": results
    }


# Test read-only database protection.
@app.get("/test-readonly-database")
def test_readonly_database():

    test_queries = [
        "SELECT * FROM public.products",
        "DELETE FROM public.sales",
        "DROP TABLE public.products"
    ]

    results = []

    for query in test_queries:

        connection = None

        try:
            connection = get_readonly_db_connection()

            cursor = connection.execute(query)

            if query.strip().upper().startswith("SELECT"):

                rows = cursor.fetchall()

                results.append({
                    "query": query,
                    "blocked": False,
                    "rows_returned": len(rows),
                    "message": "SELECT query executed successfully"
                })

        except Exception as error:

            results.append({
                "query": query,
                "blocked": True,
                "message": str(error)
            })

        finally:
            if connection:
                connection.close()

    return {
        "message": "Read-only database tests completed",
        "results": results
    }


# ==========================================
# 13. PDF UPLOAD ENDPOINT
# ==========================================

# Upload a PDF, extract text, generate Gemini embeddings and store in Supabase.
@app.post("/upload-pdf")
async def upload_pdf(file: UploadFile = File(...)):

    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=400,
            detail="Only PDF files are allowed."
        )

    # Read the file in small pieces to enforce the upload-size limit.
    pdf_content = bytearray()

    try:
        while True:

            # Read at most one more byte than the allowed size.
            remaining_bytes = MAX_UPLOAD_BYTES + 1 - len(pdf_content)

            if remaining_bytes <= 0:
                raise HTTPException(
                    status_code=413,
                    detail="PDF file is too large. Maximum upload size is 4 MB."
                )

            file_chunk = await file.read(
                min(64 * 1024, remaining_bytes)
            )

            if not file_chunk:
                break

            pdf_content.extend(file_chunk)

            if len(pdf_content) > MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="PDF file is too large. Maximum upload size is 4 MB."
                )

        # Convert the uploaded content into bytes for PyMuPDF.
        pdf_content = bytes(pdf_content)

    finally:
        # Close the uploaded file after reading it.
        await file.close()

    document = None

    try:
        # Open the PDF using PyMuPDF.
        document = fitz.open(
            stream=pdf_content,
            filetype="pdf"
        )

        all_chunks = []
        all_metadata = []

        # Process each PDF page separately.
        for page_number, page in enumerate(document, start=1):

            page_text = page.get_text()

            page_chunks = create_chunks(page_text)

            for chunk_number, chunk_text in enumerate(
                page_chunks,
                start=1
            ):

                all_chunks.append(chunk_text)

                all_metadata.append({
                    "filename": file.filename,
                    "page": page_number,
                    "chunk": chunk_number
                })

        total_pages = len(document)

        document.close()
        document = None

        if not all_chunks:
            raise HTTPException(
                status_code=400,
                detail="No extractable text found in this PDF."
            )

        # Generate document embeddings using the document retrieval task.
        embeddings = generate_embeddings(
            all_chunks,
            task_type="RETRIEVAL_DOCUMENT"
        )

        connection = get_db_connection()

        try:
            # Remove previous chunks for this filename.
            connection.execute(
                "DELETE FROM public.pdf_chunks WHERE filename = %s",
                (file.filename,)
            )

            # Insert the new PDF chunks and embeddings.
            for chunk_index, (chunk_text, embedding, metadata) in enumerate(
                zip(all_chunks, embeddings, all_metadata),
                start=1
            ):

                connection.execute("""
                    INSERT INTO public.pdf_chunks
                    (
                        filename,
                        chunk_index,
                        content,
                        embedding,
                        metadata
                    )
                    VALUES (
                        %s,
                        %s,
                        %s,
                        %s::extensions.vector,
                        %s::jsonb
                    )
                """, (
                    file.filename,
                    chunk_index,
                    chunk_text,
                    format_embedding(embedding),
                    json.dumps(metadata)
                ))

            # Save all inserted chunks together.
            connection.commit()

        except Exception:
            connection.rollback()
            raise

        finally:
            connection.close()

        return {
            "filename": file.filename,
            "total_pages": total_pages,
            "total_chunks": len(all_chunks),
            "stored_in_supabase": True,
            "message": "PDF processed and stored successfully."
        }

    except HTTPException:
        raise

    except Exception as error:
        raise HTTPException(
            status_code=400,
            detail=f"Unable to process PDF: {str(error)}"
        )

    finally:
        if document:
            document.close()


# ==========================================
# 14. PDF DOCUMENT LIBRARY ENDPOINTS
# ==========================================

# Return a distinct list of PDFs currently stored in Supabase.
def get_uploaded_pdf_documents():

    connection = get_db_connection()

    try:
        rows = connection.execute("""
            SELECT
                filename,
                COUNT(*) AS chunk_count,
                COUNT(DISTINCT (metadata->>'page')) AS page_count
            FROM public.pdf_chunks
            GROUP BY filename
            ORDER BY filename
        """).fetchall()

        documents = []

        for row in rows:

            # Retrieve the page numbers for the current PDF.
            page_rows = connection.execute("""
                SELECT DISTINCT
                    (metadata->>'page')::integer AS page_number
                FROM public.pdf_chunks
                WHERE filename = %s
                  AND metadata->>'page' IS NOT NULL
                ORDER BY page_number
            """, (row["filename"],)).fetchall()

            documents.append({
                "filename": row["filename"],
                "chunk_count": row["chunk_count"],
                "page_count": row["page_count"],
                "pages": [
                    page["page_number"] for page in page_rows
                ]
            })

        return documents

    finally:
        connection.close()


# Get the uploaded PDF library for the frontend.
@app.get("/pdfs")
def list_uploaded_pdfs():

    documents = get_uploaded_pdf_documents()

    return {
        "documents": documents,
        "total_documents": len(documents),
        "total_chunks": sum(
            item["chunk_count"] for item in documents
        ),
        "default_scope": "all"
    }


# Remove one PDF and all of its chunks from Supabase.
@app.post("/pdfs/delete")
def delete_uploaded_pdf(request: PdfDeleteRequest):

    filename = request.filename.strip()

    if not filename:
        raise HTTPException(
            status_code=400,
            detail="A PDF filename is required."
        )

    available_filenames = {
        item["filename"] for item in get_uploaded_pdf_documents()
    }

    if filename not in available_filenames:
        raise HTTPException(
            status_code=404,
            detail="The requested PDF was not found."
        )

    connection = get_db_connection()

    try:
        connection.execute(
            "DELETE FROM public.pdf_chunks WHERE filename = %s",
            (filename,)
        )

        connection.commit()

    finally:
        connection.close()

    documents = get_uploaded_pdf_documents()

    return {
        "deleted_filename": filename,
        "documents": documents,
        "total_documents": len(documents),
        "message": "PDF removed from the document library."
    }


# Validate the requested PDF search scope.
def resolve_pdf_selection(pdf_scope, pdf_filenames):

    scope = (pdf_scope or "all").strip().lower()

    available_filenames = {
        item["filename"] for item in get_uploaded_pdf_documents()
    }

    if not available_filenames:
        raise HTTPException(
            status_code=400,
            detail="No PDFs have been uploaded. Upload at least one PDF first."
        )

    if scope == "all":
        return None

    if scope != "selected":
        raise HTTPException(
            status_code=400,
            detail="PDF scope must be 'all' or 'selected'."
        )

    requested_filenames = list(dict.fromkeys(
        filename.strip()
        for filename in (pdf_filenames or [])
        if isinstance(filename, str) and filename.strip()
    ))

    if not requested_filenames:
        raise HTTPException(
            status_code=400,
            detail="Select at least one PDF, or switch to search all PDFs."
        )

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
# 15. PDF RETRIEVAL AND QUESTION ANSWERING
# ==========================================

# Retrieve relevant passages and generate answers with verified quotations.
def answer_pdf_question(question, selected_filenames=None):

    connection = get_db_connection()

    try:
        # Retrieve all text chunks within the requested PDF scope.
        if selected_filenames:

            rows = connection.execute("""
                SELECT
                    id,
                    filename,
                    chunk_index,
                    content,
                    metadata
                FROM public.pdf_chunks
                WHERE filename = ANY(%s)
            """, (selected_filenames,)).fetchall()

        else:

            rows = connection.execute("""
                SELECT
                    id,
                    filename,
                    chunk_index,
                    content,
                    metadata
                FROM public.pdf_chunks
            """).fetchall()

    finally:
        connection.close()

    if not rows:
        raise HTTPException(
            status_code=404,
            detail="No stored text chunks were found for the selected PDFs."
        )

    # Prepare the original question and related semantic searches.
    search_queries = [question]

    question_lower = question.casefold()

    occupation_terms = (
        "occupation",
        "livelihood",
        "main work",
        "economic activity",
        "economic activities",
        "economy"
    )

    if any(term in question_lower for term in occupation_terms):

        search_queries.append(
            "Harappan economic life agriculture farming cultivation "
            "wheat barley crops ploughing irrigation cattle herding "
            "animal husbandry trade crafts pottery metalworking"
        )

    if "harapp" in question_lower or "indus" in question_lower:

        search_queries.append(
            "Harappan Harappa Indus Valley civilization agriculture "
            "farming cultivation crops plough cattle trade crafts economy"
        )

    search_queries = list(dict.fromkeys(search_queries))

    # Generate query embeddings using the retrieval-query task.
    query_embeddings = generate_embeddings(
        search_queries,
        task_type="RETRIEVAL_QUERY"
    )

    # Prepare a lookup of every stored PDF chunk.
    active_chunks = {}
    chunks_by_page = {}

    for row in rows:

        metadata = row["metadata"] or {}

        # Handle metadata in case it is returned as JSON text.
        if isinstance(metadata, str):
            metadata = json.loads(metadata)

        chunk_id = str(row["id"])

        page_number = metadata.get("page", 1)
        chunk_number = metadata.get("chunk", row["chunk_index"])

        active_chunks[chunk_id] = {
            "text": row["content"],
            "filename": row["filename"],
            "page": page_number,
            "chunk": chunk_number,
            "distance": None,
            "lexical_score": 0.0,
            "vector_rank": None
        }

        # Group chunks by filename and page to preserve context.
        page_key = (row["filename"], page_number)

        chunks_by_page.setdefault(page_key, []).append(
            (chunk_number, chunk_id)
        )

    # Sort chunks within each page.
    for page_key in chunks_by_page:
        chunks_by_page[page_key].sort(key=lambda item: item[0])

    # Retrieve nearest chunks from pgvector for each query.
    connection = get_db_connection()

    try:
        for query_embedding in query_embeddings:

            embedding_text = format_embedding(query_embedding)

            # Search using the cosine-distance operator in the extensions schema.
            if selected_filenames:

                vector_rows = connection.execute("""
                    SELECT
                        id,
                        embedding OPERATOR(extensions.<=>)
                            %s::extensions.vector AS distance
                    FROM public.pdf_chunks
                    WHERE filename = ANY(%s)
                      AND embedding IS NOT NULL
                    ORDER BY embedding OPERATOR(extensions.<=>)
                        %s::extensions.vector
                    LIMIT 20
                """, (
                    embedding_text,
                    selected_filenames,
                    embedding_text
                )).fetchall()

            else:

                vector_rows = connection.execute("""
                    SELECT
                        id,
                        embedding OPERATOR(extensions.<=>)
                            %s::extensions.vector AS distance
                    FROM public.pdf_chunks
                    WHERE embedding IS NOT NULL
                    ORDER BY embedding OPERATOR(extensions.<=>)
                        %s::extensions.vector
                    LIMIT 20
                """, (
                    embedding_text,
                    embedding_text
                )).fetchall()

            # Keep the best rank and distance for each chunk across all searches.
            for rank, result in enumerate(vector_rows, start=1):

                chunk_id = str(result["id"])

                if chunk_id not in active_chunks:
                    continue

                distance = float(result["distance"])

                existing_distance = active_chunks[chunk_id]["distance"]
                existing_rank = active_chunks[chunk_id]["vector_rank"]

                if existing_distance is None or distance < existing_distance:
                    active_chunks[chunk_id]["distance"] = distance

                if existing_rank is None or rank < existing_rank:
                    active_chunks[chunk_id]["vector_rank"] = rank

    finally:
        connection.close()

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

    question_terms = [
        term.casefold()
        for term in re.findall(
            r"\b[A-Za-z][A-Za-z0-9-]{2,}\b",
            question
        )
        if term.casefold() not in stop_words
    ]

    keyword_weights = {}

    for term in question_terms:

        if term in {"harappan", "harappa", "indus"}:
            keyword_weights[term] = 1.5
        else:
            keyword_weights[term] = 3.0

    occupation_topic_stems = []

    if any(term in question_lower for term in occupation_terms):

        occupation_topic_stems = [
            "agricultur", "farm", "cultivat", "crop", "plough",
            "plow", "wheat", "barley", "irrigat", "pastoral",
            "cattle", "herd", "livestock", "trade", "trader",
            "merchant", "craft", "artisan", "potter", "metalwork",
            "bead", "fishing", "fisher", "sheep", "goat", "econom"
        ]

    for term in occupation_topic_stems:
        keyword_weights[term] = max(
            keyword_weights.get(term, 0),
            2.5
        )

    # Calculate keyword relevance for every chunk.
    for chunk_id, chunk in active_chunks.items():

        passage_lower = chunk["text"].casefold()
        lexical_score = 0.0

        for term, weight in keyword_weights.items():

            if term in occupation_topic_stems:

                if term in passage_lower:
                    lexical_score += weight

            elif re.search(
                r"\b" + re.escape(term) + r"\b",
                passage_lower
            ):
                lexical_score += weight

        if occupation_topic_stems:

            has_harappan_context = any(
                context_term in passage_lower
                for context_term in (
                    "harapp",
                    "indus civilization",
                    "indus valley"
                )
            )

            activity_hits = sum(
                1
                for term in occupation_topic_stems
                if term in passage_lower
            )

            if has_harappan_context and activity_hits:
                lexical_score += 2.0

            if activity_hits >= 2:
                lexical_score += min(activity_hits, 5) * 0.5

        chunk["lexical_score"] = lexical_score

    # Find the strongest lexical matches.
    lexical_results = sorted(
        active_chunks.items(),
        key=lambda item: item[1]["lexical_score"],
        reverse=True
    )

    lexical_results = [
        item for item in lexical_results
        if item[1]["lexical_score"] > 0
    ][:12]

    # Combine vector and lexical results.
    candidate_ids = {
        chunk_id
        for chunk_id, chunk in active_chunks.items()
        if chunk["vector_rank"] is not None
    }

    for chunk_id, chunk in lexical_results:

        candidate_ids.add(chunk_id)

        # Add neighboring chunks from the same page.
        page_key = (chunk["filename"], chunk["page"])

        same_page_chunks = chunks_by_page.get(page_key, [])

        for position, (chunk_number, nearby_id) in enumerate(
            same_page_chunks
        ):

            if nearby_id == chunk_id:

                if position > 0:
                    candidate_ids.add(
                        same_page_chunks[position - 1][1]
                    )

                if position + 1 < len(same_page_chunks):
                    candidate_ids.add(
                        same_page_chunks[position + 1][1]
                    )

                break

    # Rank all candidates.
    combined_results = []

    for chunk_id in candidate_ids:

        chunk = active_chunks[chunk_id]

        if chunk["vector_rank"] is not None:
            vector_bonus = 1.0 / (1 + chunk["vector_rank"])
        else:
            vector_bonus = 0.0

        final_score = chunk["lexical_score"] + vector_bonus

        chunk["final_score"] = final_score
        combined_results.append(chunk)

    combined_results.sort(
        key=lambda item: item["final_score"],
        reverse=True
    )

    relevant_results = combined_results[:10]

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
    source_lookup = {}

    for i, result in enumerate(relevant_results):

        source_id = f"S{i + 1}"

        source_lookup[source_id] = result

        context += (
            f"\nSource ID: {source_id}\n"
            f"Filename: {result['filename']}\n"
            f"Page: {result['page']}\n"
            f"Passage: {result['text']}\n"
        )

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
    7. Look for evidence expressed through synonyms or related terms.
    8. Cite only source IDs that directly support each claim.
    9. For every citation, provide an exact consecutive quotation.
    10. Do not invent quotations, filenames, pages or source IDs.
    11. If evidence is partial, state the limitation.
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

    response = gemini_client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config={
            "response_mime_type": "application/json"
        }
    )

    try:
        ai_result = json.loads(response.text)

    except (json.JSONDecodeError, TypeError):
        raise HTTPException(
            status_code=502,
            detail="Gemini returned an invalid JSON response."
        )

    answer = ai_result.get("answer", "")
    ai_citations = ai_result.get("citations", [])

    verified_sources = []
    used_source_ids = set()

    # Verify every quotation against the original PDF passage.
    for citation in ai_citations:

        if not isinstance(citation, dict):
            continue

        source_id = citation.get("source_id")
        evidence_quote = citation.get("evidence_quote")

        if (
            source_id not in source_lookup
            or not isinstance(evidence_quote, str)
            or not evidence_quote.strip()
            or source_id in used_source_ids
        ):
            continue

        original_source = source_lookup[source_id]

        normalized_quote = " ".join(
            evidence_quote.casefold().split()
        )

        normalized_passage = " ".join(
            original_source["text"].casefold().split()
        )

        if normalized_quote not in normalized_passage:
            continue

        verified_sources.append({
            "filename": original_source["filename"],
            "page": original_source["page"],
            "chunk": original_source["chunk"],
            "evidence_quote": evidence_quote
        })

        used_source_ids.add(source_id)

    if not verified_sources:
        return {
            "question": question,
            "answer": (
                "I could not generate an answer with verifiable "
                "supporting passages from the active PDF."
            ),
            "retrieved_chunks": len(relevant_results),
            "sources": [],
            "message": "No verifiable citations found"
        }

    return {
        "question": question,
        "answer": answer,
        "retrieved_chunks": len(relevant_results),
        "verified_citations": len(verified_sources),
        "sources": verified_sources,
        "message": "AI answer generated with verified source quotations"
    }


# Expose the PDF question-answering function as an API endpoint.
@app.post("/ask-pdf")
def ask_pdf(
    question: str,
    pdf_filenames: list[str] | None = Query(default=None)
):

    if pdf_filenames is not None:
        selected_filenames = resolve_pdf_selection(
            "selected",
            pdf_filenames
        )
    else:
        selected_filenames = None

    return answer_pdf_question(
        question,
        selected_filenames
    )


# ==========================================
# 16. BUSINESS WORKFLOW HELPER
# ==========================================

# Process business questions through the existing LangGraph workflow.
def run_business_workflow(question, thread_id):

    # Import the compiled LangGraph workflow.
    from conversation_graph import conversation_graph

    # Import the message format required by LangGraph.
    from langchain_core.messages import HumanMessage

    config = {
        "configurable": {
            "thread_id": thread_id
        }
    }

    existing_checkpoint = conversation_graph.get_state(config)

    existing_state = existing_checkpoint.values or {}

    if existing_state.get("status") == "waiting_for_clarification":

        workflow_input = {
            "messages": [
                HumanMessage(content=question)
            ],
            "clarification": question
        }

    else:

        if existing_state:
            raise HTTPException(
                status_code=409,
                detail=(
                    "This conversation has already been processed. "
                    "Start a new conversation using a new thread_id."
                )
            )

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

    final_state = conversation_graph.get_state(config).values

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
# 17. SPLIT QUESTIONS BY INFORMATION SOURCE
# ==========================================

# Separate a combined question into business and PDF questions.
def split_question_by_source(question):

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

    response = gemini_client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config={
            "response_mime_type": "application/json"
        }
    )

    try:
        questions = json.loads(response.text)

    except (json.JSONDecodeError, TypeError):
        raise HTTPException(
            status_code=502,
            detail="Gemini could not separate the business and PDF questions."
        )

    business_question = questions.get("business_question")
    pdf_question = questions.get("pdf_question")

    if not business_question or str(business_question).strip().lower() == "null":
        business_question = None
    else:
        business_question = str(business_question).strip()

    if not pdf_question or str(pdf_question).strip().lower() == "null":
        pdf_question = None
    else:
        pdf_question = str(pdf_question).strip()

    if not business_question and not pdf_question:
        raise HTTPException(
            status_code=502,
            detail="No valid business or PDF question was generated."
        )

    return {
        "business_question": business_question,
        "pdf_question": pdf_question
    }


# ==========================================
# 18. UNIFIED CHAT ENDPOINT
# ==========================================

# Accept a question and the information source selected by the user.
@app.post("/chat")
def chat(request: ChatRequest):

    question = request.question.strip()

    if not question:
        raise HTTPException(
            status_code=400,
            detail="Question cannot be empty."
        )

    source = request.source.strip().lower()

    allowed_sources = [
        "business",
        "pdf",
        "both"
    ]

    if source not in allowed_sources:
        raise HTTPException(
            status_code=400,
            detail="Source must be business, pdf, or both."
        )

    thread_id = (
        request.thread_id.strip()
        if request.thread_id
        else None
    )

    if request.thread_id is not None and not thread_id:
        raise HTTPException(
            status_code=400,
            detail="Thread ID cannot be empty."
        )

    if not thread_id:
        thread_id = str(uuid.uuid4())

    # Validate PDF scope when the user selects PDF-only mode.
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

            business_result = run_business_workflow(
                question,
                thread_id
            )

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

            pdf_result = answer_pdf_question(
                question,
                selected_pdf_filenames
            )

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

            separated_questions = split_question_by_source(question)

            business_question = separated_questions["business_question"]
            pdf_question = separated_questions["pdf_question"]

            business_result = None
            pdf_result = None

            # Validate PDF selection only when PDF information is required.
            if pdf_question:
                selected_pdf_filenames = resolve_pdf_selection(
                    request.pdf_scope,
                    request.pdf_filenames
                )

            # Run the business workflow when required.
            if business_question:

                business_result = run_business_workflow(
                    business_question,
                    thread_id
                )

            # Run PDF retrieval when required.
            if pdf_question:

                pdf_result = answer_pdf_question(
                    pdf_question,
                    selected_pdf_filenames
                )

            # Handle business clarification.
            if (
                business_result
                and business_result["status"] == "waiting_for_clarification"
            ):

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

            # Return only business results when no PDF question exists.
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

            # Return only PDF results when no business question exists.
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

            # Combine both answers.
            combined_context = {
                "business_question": business_question,
                "business_answer": business_result["answer"],
                "business_results": business_result["results"],
                "pdf_question": pdf_question,
                "pdf_answer": pdf_result["answer"],
                "pdf_sources": pdf_result.get("sources", [])
            }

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
            5. Mention when a source lacks sufficient evidence.
            6. Preserve PDF filenames and page numbers.
            7. Use simple English.

            ORIGINAL USER QUESTION:
            {question}
            """

            response = gemini_client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt
            )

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
        raise

    except Exception as error:
        raise HTTPException(
            status_code=500,
            detail=f"Chat workflow failed: {str(error)}"
        )
