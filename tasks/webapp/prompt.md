Build "Pocket", a personal expense tracker, as one self-contained file: `index.html` (inline CSS and JavaScript, no external resources).

What it must do:
- Add an expense with a description, an amount and a category (Food, Travel, Home, Fun).
- List expenses, newest first, each with a delete button.
- Show the total, and a bar chart of spending by category that updates at once.
- Filter the list by category. The total and chart always cover all expenses.
- Reject an empty description, or an amount that is not above zero, with a visible message.
- Keep the data after a page reload.
- Look polished, and work at 1280 x 720 and at 375 px wide without sideways scrolling.

Use these ids so that it can be tested: `desc`, `amount`, `category` (a select), `add` (button), `list` (each expense is a direct child with class `item`, containing a button with class `delete`), `total` (text such as `$12.50`), `filter` (a select with `All` and the four categories), `chart`, `error`.
Category option values are exactly the category names. Start with no expenses.

Use browser_run to try the page and view_page to see how it looks.
