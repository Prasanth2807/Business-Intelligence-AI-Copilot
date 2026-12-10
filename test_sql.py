
# Import SQLite to connect Python with our database.
import sqlite3

# Connect to our business database.
connection = sqlite3.connect("business_data.db")

# Create a cursor to execute SQL queries.
cursor = connection.cursor()

# Calculate total revenue for each region.
cursor.execute("""
SELECT
    regions.region_name,
    SUM(sales.quantity * products.unit_price) AS total_revenue

FROM sales

-- Connect sales records with their product details.
JOIN products
    ON sales.product_id = products.product_id

-- Connect sales records with their region details.
JOIN regions
    ON sales.region_id = regions.region_id

-- Group transactions belonging to the same region.
GROUP BY regions.region_name

-- Display regions from highest to lowest revenue.
ORDER BY total_revenue DESC
""")

# Fetch the calculated results.
results = cursor.fetchall()

# Display the revenue report.
print("REVENUE BY REGION")

for result in results:
    print(result)

# Close the database connection.
connection.close()
