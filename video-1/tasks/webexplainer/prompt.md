Make a short narrated explainer video: "How does a neural network learn?", for curious people with no technical background. Build it as an animated web page; it will be recorded frame by frame and joined with your narration.

Leave these files in the workspace:
- `explainer.html`: the animation, one self-contained file (inline CSS and JavaScript, no external resources)
- `narration.wav`: made with the text_to_speech tool; it starts at 0 seconds
- `script.txt`: the narration, word for word

How the page must work:
- It fills a 1280 x 720 window.
- `window.duration` is the length in seconds, between 25 and 45. The narration must fit inside it and fill most of it.
- `window.seek(t)` draws the picture exactly as it should look at t seconds. It must depend only on t: no timers, CSS animations or randomness that changes between calls.

Content:
- Explain three ideas in order: a network is layers of connected units; it makes a guess and measures how wrong it is; it adjusts its connections and improves with repetition.
- The picture must keep moving and show what the narration is saying at that moment, with a short on-screen caption for each idea.
- On-screen words must be real HTML or SVG text (not drawn on a canvas), at least 20 pixels high, fully inside the frame, and never overlapping other text.
- Make it look polished.

Use view_page to see how moments look, for example with the script `seek(12)`.
