from sentence_transformers import SentenceTransformer
from sklearn.metrics.pairwise import cosine_similarity

model = SentenceTransformer("all-MiniLM-L6-v2")

sentences = [
    "The company made a profit of 10 lakh rupees.",
    "The business earned 10 lakh rupees in profit.",
    "The weather is very pleasant today."
]

embeddings = model.encode(sentences)

similarity = cosine_similarity(embeddings)

print("\nSimilarity scores:\n")

for i in range(len(sentences)):
    for j in range(len(sentences)):
        print(f"Sentence {i + 1} vs Sentence {j + 1}: "
              f"{similarity[i][j]:.4f}")