
# Import ChromaDB.
import chromadb

# Connect to the PDF database used by main.py.
client = chromadb.PersistentClient(
    path="./chroma_pdf_db"
)

# Connect to the PDF collection.
collection = client.get_collection(
    name="pdf_documents"
)

# Display the total number of stored chunks.
print("Total stored chunks:", collection.count())

# Display the first five stored records.
results = collection.get(
    limit=5,
    include=["documents", "metadatas"]
)

# Print each record and its source information.
for i, document in enumerate(results["documents"]):

    print("\nDocument:", i + 1)
    print("Text:", document)
    print("Metadata:", results["metadatas"][i])
