
# Import ChromaDB to create and manage our vector database.
import chromadb

# Import SentenceTransformer to convert text into numerical vectors.
from sentence_transformers import SentenceTransformer


# Load the embedding model we tested earlier.
model = SentenceTransformer("all-MiniLM-L6-v2")


# Create a local ChromaDB database for this test.
client = chromadb.PersistentClient(
    path="./custom_embedding_db"
)


# Create or connect to a collection for our documents.
collection = client.get_or_create_collection(
    name="custom_documents"
)


# Prepare three sample documents.
documents = [
    "The company made a profit of 10 lakh rupees.",
    "The business earned 10 lakh rupees in profit.",
    "The weather is very pleasant today."
]


# Assign a unique ID to each document.
document_ids = ["doc1", "doc2", "doc3"]


# Convert all three documents into numerical vectors.
document_embeddings = model.encode(documents)


# Store the original documents and our own embeddings in ChromaDB.
collection.add(
    ids=document_ids,
    documents=documents,
    embeddings=document_embeddings.tolist()
)


# Print the number of documents stored in the collection.
print("Documents stored:", collection.count())


# Prepare a natural-language question.
question = "How much profit did the company make?"


# Convert the question into a vector using the same embedding model.
question_embedding = model.encode(question)


# Search ChromaDB for the two most relevant documents.
results = collection.query(
    query_embeddings=[question_embedding.tolist()],
    n_results=2
)


# Print the retrieved documents.
print("\nSearch results:\n")

for document in results["documents"][0]:

    # Display each matching document.
    print(document)
    print("--------------------")
