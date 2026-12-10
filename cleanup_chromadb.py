
# Import ChromaDB.
import chromadb

# Connect to our PDF database.
client = chromadb.PersistentClient(
    path="./chroma_pdf_db"
)

# Connect to the PDF collection.
collection = client.get_collection(
    name="pdf_documents"
)

# Delete all records belonging to this specific PDF.
collection.delete(
    where={
        "filename": "Indus_Valley_Civilization_Part_A_Revision_Guide.pdf"
    }
)

# Display the remaining number of records.
print("Remaining records:", collection.count())
