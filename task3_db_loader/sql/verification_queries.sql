-- Verification queries: each returns the number of violations (expected: 0)

-- books table is not empty
SELECT CASE WHEN COUNT(*) = 0 THEN 1 ELSE 0 END FROM books;

-- no duplicate URLs
SELECT COUNT(*) FROM (SELECT url FROM books GROUP BY url HAVING COUNT(*) > 1) d;

-- no blank titles
SELECT COUNT(*) FROM books WHERE title IS NULL OR TRIM(title) = '';

-- no negative prices
SELECT COUNT(*) FROM books WHERE price < 0;

-- ratings are NULL or 1-5
SELECT COUNT(*) FROM books WHERE rating IS NOT NULL AND rating NOT BETWEEN 1 AND 5;

-- price_band matches price
SELECT COUNT(*) FROM books WHERE
               (price < 20 AND price_band <> 'budget')
            OR (price >= 20 AND price < 40 AND price_band <> 'mid')
            OR (price >= 40 AND price_band <> 'premium');

-- first_seen <= last_seen
SELECT COUNT(*) FROM books WHERE first_seen > last_seen;

-- no orphan price_history rows (FK integrity)
SELECT COUNT(*) FROM price_history ph
           LEFT JOIN books b ON b.id = ph.book_id WHERE b.id IS NULL;

-- every book has price history
SELECT COUNT(*) FROM books b
           WHERE NOT EXISTS (SELECT 1 FROM price_history ph WHERE ph.book_id = b.id);

-- latest history price equals current price
SELECT COUNT(*) FROM books b WHERE b.price <> (
               SELECT ph.price FROM price_history ph WHERE ph.book_id = b.id
               ORDER BY ph.recorded_at DESC, ph.id DESC LIMIT 1);

-- successful runs reconcile (read = ins+upd+unch+rejected+dupes)
SELECT COUNT(*) FROM load_runs WHERE status = 'success'
           AND rows_read <> inserted + updated + unchanged + rejected + duplicates;

-- no runs stuck in 'running'
SELECT COUNT(*) FROM load_runs WHERE status = 'running';
