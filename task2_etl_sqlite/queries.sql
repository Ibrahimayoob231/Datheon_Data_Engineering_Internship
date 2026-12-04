-- Analytical queries used by etl_pipeline.py (run in any SQLite client)

-- Overview
SELECT COUNT(*) AS books, ROUND(AVG(price), 2) AS avg_price,
       MIN(price) AS min_price, MAX(price) AS max_price
FROM books;

-- Average price & count per rating
SELECT COALESCE(CAST(rating AS TEXT), 'unrated') AS rating,
       COUNT(*) AS books, ROUND(AVG(price), 2) AS avg_price
FROM books GROUP BY rating ORDER BY rating DESC;

-- Stock availability
SELECT CASE in_stock WHEN 1 THEN 'in stock' ELSE 'out of stock' END AS status,
       COUNT(*) AS books,
       ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM books), 1) AS pct
FROM books GROUP BY in_stock;

-- Price band distribution
SELECT price_band, COUNT(*) AS books, ROUND(AVG(rating), 2) AS avg_rating
FROM books GROUP BY price_band
ORDER BY CASE price_band WHEN 'budget' THEN 1 WHEN 'mid' THEN 2 ELSE 3 END;

-- Top 5 most expensive
SELECT title, price, rating FROM books ORDER BY price DESC, title LIMIT 5;

-- Best value: rated 4+ and cheapest (in stock)
SELECT title, price, rating FROM books
WHERE rating >= 4 AND in_stock = 1 ORDER BY price, title LIMIT 5;
