const button = document.getElementById('copy-prompt');
const prompt = document.getElementById('prompt-text');
const status = document.getElementById('copy-status');

button.hidden = false;
button.addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(prompt.textContent.trim());
    status.textContent = 'Скопійовано. Вставте запит у чат з агентом.';
  } catch {
    const range = document.createRange();
    range.selectNodeContents(prompt);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    status.textContent = 'Запит виділено. Скопіюйте його через Ctrl+C або ⌘C.';
  }
});
