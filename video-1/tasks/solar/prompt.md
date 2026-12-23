Build an interactive solar system as one self-contained file: `index.html` (inline CSS and JavaScript, no external resources).

What it must do:
- Show the Sun and all eight planets orbiting it, animated, filling a 1280 x 720 window. Every planet stays fully inside the window. Distances and sizes need not be to scale, but the order from the Sun must be right, and planets closer to the Sun must orbit faster.
- `pause` (a button) stops and resumes the motion.
- `speed` (a range input from 0 to 10, starting at 1) changes how fast time passes.
- Clicking a planet shows its name and at least one true fact in the element `info`.
- Look beautiful: this is a showpiece.

Use exactly those three ids. For testing, keep `window.solar` up to date on every frame with this shape, positions in page pixels:
`{sun: {x, y}, planets: [{name: "Mercury", x, y, r}, ...]}`

Use browser_run to try the page and view_page to see how it looks.
