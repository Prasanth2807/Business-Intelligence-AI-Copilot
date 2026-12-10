
# ==========================================
# 1. IMPORT REQUIRED LIBRARIES
# ==========================================

# Import tools for reading environment variables.
import os

# Import tools for locating the project folder.
from pathlib import Path

# Import tools for loading environment variables.
from dotenv import load_dotenv

# Import Psycopg for connecting to PostgreSQL.
import psycopg


# ==========================================
# 2. LOAD SUPABASE CONFIGURATION
# ==========================================

# Identify the folder containing this Python file.
PROJECT_FOLDER = Path(__file__).resolve().parent

# Locate the project's .env file.
ENV_FILE = PROJECT_FOLDER / ".env"

# Load local environment variables without overriding deployment settings.
load_dotenv(dotenv_path=ENV_FILE, override=False)

# Read the Supabase PostgreSQL connection string.
database_url = os.getenv("SUPABASE_DB_URL")

# Stop if the connection string is missing.
if not database_url:
    raise ValueError(
        "SUPABASE_DB_URL was not found. Check your .env file."
    )


# ==========================================
# 3. CONNECT TO SUPABASE
# ==========================================

# Connect to the Supabase PostgreSQL database.
# The connection automatically closes after the with block.
with psycopg.connect(
    database_url,
    connect_timeout=10,
    prepare_threshold=0
) as connection:

    # Create a cursor for executing SQL commands.
    with connection.cursor() as cursor:

        # ==========================================
        # 4. CHECK REQUIRED DATABASE TABLES
        # ==========================================

        # Retrieve application tables from the public schema.
        cursor.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
              AND table_type = 'BASE TABLE'
            ORDER BY table_name
        """)

        # Retrieve all table names.
        tables = cursor.fetchall()

        # Display the database tables.
        print("Supabase connection successful!")
        print("\nTables available:")

        for table in tables:
            print(table[0])

        # ==========================================
        # 5. CHECK BUSINESS DATA
        # ==========================================

        # Check how many products are stored.
        cursor.execute("SELECT COUNT(*) FROM public.products")
        product_count = cursor.fetchone()[0]

        # Check how many regions are stored.
        cursor.execute("SELECT COUNT(*) FROM public.regions")
        region_count = cursor.fetchone()[0]

        # Check how many sales transactions are stored.
        cursor.execute("SELECT COUNT(*) FROM public.sales")
        sales_count = cursor.fetchone()[0]

        # Display the available business records.
        print("\nBusiness data summary:")
        print(f"Products: {product_count}")
        print(f"Regions: {region_count}")
        print(f"Sales transactions: {sales_count}")

        # ==========================================
        # 6. CHECK PDF VECTOR STORAGE
        # ==========================================

        # Check whether the PDF storage table exists.
        cursor.execute("""
            SELECT EXISTS (
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_name = 'pdf_chunks'
            )
        """)

        # Retrieve the table existence result.
        pdf_table_exists = cursor.fetchone()[0]

        # Display the PDF storage status.
        print("\nPDF storage table available:", pdf_table_exists)

        # Count stored PDF chunks if the table exists.
        if pdf_table_exists:

            # Retrieve the number of stored PDF chunks.
            cursor.execute(
                "SELECT COUNT(*) FROM public.pdf_chunks"
            )

            # Read the count.
            pdf_chunk_count = cursor.fetchone()[0]

            # Display the count.
            print("Stored PDF chunks:", pdf_chunk_count)


# ==========================================
# 7. COMPLETION MESSAGE
# ==========================================

# The connection and cursor have been closed automatically.
print("\nSupabase database verification completed!")
