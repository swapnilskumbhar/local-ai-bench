`sales.csv` holds messy sales records for January to June 2026. Clean the data and build a sales dashboard as one self-contained file: `dashboard.html` (inline CSS and JavaScript, no external resources, with the data embedded in the page).

Cleaning rules:
- Dates come as 2026-03-05, 05/03/2026 (day first) or 5 Mar 2026.
- Ignore spaces around values and differences in letter case, and strip currency marks from amounts.
- Rows with the same order_id are duplicates: count the order once.
- Leave out refunded orders and orders with no amount.

The dashboard must show, using these ids:
- `revenue`: total revenue, such as $12,345.67
- `orders`: the number of orders counted
- `top-product`: the product with the most revenue
- `monthly`: a chart of revenue by month
- `products`: a chart of revenue by product
- `region`: a select with All, North, South, East and West. Changing it updates everything above.

For testing, keep `window.dash` matching what is shown: `{revenue: 12345.67, orders: 100, topProduct: "Notebook", monthly: {"2026-01": 1234.5, ...}}`

It must look polished and professional at 1280 x 720 without scrolling. Use browser_run to try the page and view_page to see how it looks.
