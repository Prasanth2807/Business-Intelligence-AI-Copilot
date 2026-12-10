
# Import SQLite so Python can create and manage a database.
import sqlite3

# Connect to the database file.
# If the file does not exist, SQLite will create it automatically.
connection = sqlite3.connect("business_data.db")

# Create a cursor to execute SQL commands.
cursor = connection.cursor()

# Create a table to store product information.
cursor.execute("""
CREATE TABLE IF NOT EXISTS products (

    product_id INTEGER PRIMARY KEY,
    product_name TEXT NOT NULL,
    category TEXT NOT NULL,
    unit_price REAL NOT NULL

)
""")

# Create a table to store regional information.
cursor.execute("""
CREATE TABLE IF NOT EXISTS regions (

    region_id INTEGER PRIMARY KEY,
    region_name TEXT NOT NULL

)
""")

# Create a table to store sales transactions.
cursor.execute("""
CREATE TABLE IF NOT EXISTS sales (

    sale_id INTEGER PRIMARY KEY,
    product_id INTEGER NOT NULL,
    region_id INTEGER NOT NULL,
    quantity INTEGER NOT NULL,
    sale_date TEXT NOT NULL,

    FOREIGN KEY (product_id) REFERENCES products(product_id),
    FOREIGN KEY (region_id) REFERENCES regions(region_id)

)
""")

# Insert fictional product information.
cursor.executemany("""
INSERT OR IGNORE INTO products
(product_id, product_name, category, unit_price)
VALUES (?, ?, ?, ?)
""", [
    (1, "Laptop", "Electronics", 55000),
    (2, "Smartphone", "Electronics", 25000),
    (3, "Office Chair", "Furniture", 8000),
    (4, "Desk", "Furniture", 12000),
    (5, "Headphones", "Accessories", 3000)
])

# Insert fictional regional information.
cursor.executemany("""
INSERT OR IGNORE INTO regions
(region_id, region_name)
VALUES (?, ?)
""", [
    (1, "South"),
    (2, "North"),
    (3, "East"),
    (4, "West")
])

# Insert fictional sales transactions.
cursor.executemany("""
INSERT OR IGNORE INTO sales
(sale_id, product_id, region_id, quantity, sale_date)
VALUES (?, ?, ?, ?, ?)
""", [
    (1, 1, 1, 10, "2026-01-05"),
    (2, 2, 2, 15, "2026-01-08"),
    (3, 3, 1, 20, "2026-01-12"),
    (4, 4, 3, 8, "2026-01-15"),
    (5, 5, 4, 30, "2026-01-18"),
    (6, 1, 2, 5, "2026-02-03"),
    (7, 2, 1, 12, "2026-02-07"),
    (8, 3, 4, 10, "2026-02-11"),
    (9, 4, 1, 6, "2026-02-15"),
    (10, 5, 3, 25, "2026-02-20")
])

# Save all database changes.
connection.commit()

# Display the names of the tables created.
cursor.execute("""
SELECT name
FROM sqlite_master
WHERE type = 'table'
""")

# Retrieve the table names.
tables = cursor.fetchall()

# Print the database tables.
print("Database created successfully!")
print("Tables available:")

for table in tables:
    print(table[0])

# Close the database connection.
connection.close()
