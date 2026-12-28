// Makes the handwritten pages follow the text while it is typed. Streamlit itself only sends the text when you
// leave the box or press Cmd+Enter, so this presses Cmd+Enter for you after a short pause.
(() => {
  if (window.liveText) return;                       // the script is added on every redraw; one copy is enough
  window.liveText = true;
  const PAUSE = 600, PATIENCE = 15000;               // milliseconds
  const editor = () => document.querySelector(".st-key-notes_text textarea");
  const written = () => document.querySelector(".written-text")?.textContent;
  const send = box => box.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", metaKey: true, ctrlKey: true, bubbles: true }));

  let timer;
  document.addEventListener("input", event => {
    if (event.target !== editor() || event.isComposing) return;
    clearTimeout(timer);
    timer = setTimeout(() => send(event.target), PAUSE);
  });

  // Clicking Download right after typing must not save a PDF without the last words: wait for the pages first.
  let let_through = false;
  document.addEventListener("click", event => {
    const button = event.target.closest?.(".st-key-download button");
    const box = editor();
    if (!button || !box || let_through || box.value === written()) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    clearTimeout(timer);
    send(box);
    const started = Date.now();
    const wait = setInterval(() => {
      if (box.value !== written() && Date.now() - started < PATIENCE) return;
      clearInterval(wait);
      let_through = true;
      document.querySelector(".st-key-download button")?.click();
      let_through = false;
    }, 100);
  }, true);
})();
