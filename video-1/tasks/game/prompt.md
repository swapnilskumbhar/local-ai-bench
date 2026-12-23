Build "Star Catcher", an arcade game, as one self-contained file: `index.html` (inline CSS and JavaScript, no external resources).

Rules:
- The player moves a basket along the bottom with the left and right arrow keys (held keys keep it moving).
- Stars fall from the top: catching one gives 10 points. Rocks also fall: catching one costs one of 3 lives. Missed stars cost nothing.
- The game speeds up as the score rises. At 0 lives it shows a game over screen with the final score.
- A start screen explains the controls. Enter starts the game, and restarts it after game over.
- Score and lives are always visible during play. The game fills a 1280 x 720 window and looks polished, with some animation or effects.

For testing, keep `window.game` up to date on every frame with this shape, positions in page pixels:
`{state: "start" | "playing" | "over", score: 0, lives: 3, basket: {x, y, width}, items: [{type: "star" | "rock", x, y}]}`
where x and y are the centre of each thing and `items` holds only things still falling.

Use browser_run to try the page and view_page to see how it looks.
