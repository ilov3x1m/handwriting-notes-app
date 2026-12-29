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
  const typed_in = new WeakSet();                    // boxes the person has changed since they appeared
  document.addEventListener("input", event => {
    if (event.target !== editor()) return;
    typed_in.add(event.target);
    if (event.isComposing) return;
    clearTimeout(timer);
    timer = setTimeout(() => send(event.target), PAUSE);
  });

  // Changing screens while pages are being written can bring the box back empty although the app still has the text
  // (seen in the browser version on Safari). Put the text back, unless the person emptied the box.
  let missing = 0;
  setInterval(() => {
    const box = editor(), text = written();
    const idle = document.querySelector("[data-testid=stApp]")?.dataset.testScriptState === "notRunning";
    missing = box && !box.value && text && idle && !typed_in.has(box) ? missing + 1 : 0;
    if (missing < 2) return;
    missing = 0;
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(box, text);
    box.dispatchEvent(new Event("input", { bubbles: true }));
  }, 250);

  // Stealth takes off when the pages are saved (style.css).
  let cheering;
  const cheer = () => {
    document.body.classList.add("mascot-cheers");
    clearTimeout(cheering);
    cheering = setTimeout(() => document.body.classList.remove("mascot-cheers"), 1800);
  };

  // Clicking Download right after typing must not save a PDF without the last words: wait for the pages first.
  let let_through = false;
  document.addEventListener("click", event => {
    const button = event.target.closest?.(".st-key-download button");
    const box = editor();
    if (!button) return;
    if (!box || let_through || box.value === written()) return cheer();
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
