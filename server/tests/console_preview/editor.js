const draft = document.querySelector("form");
function invalidate() {
  draft.querySelector("[value=save]")?.remove();
  const snapshot = document.querySelector("#snapshot");
  if (snapshot) snapshot.remove();
  document.querySelector("#notice").textContent = "Текст изменён. Обновите предпросмотр.";
}
draft.addEventListener("input", invalidate);
window.addEventListener("pageshow", () => {
  if ([...draft.querySelectorAll("textarea")].some(field => field.value !== field.defaultValue))
    invalidate();
});

// Native Tab can leave a partially visible control and its outline clipped.
document.addEventListener("focusin", ({target}) => {
  if (!target.matches("a,textarea,button")) return;
  const box = target.getBoundingClientRect();
  if (box.top < 6 || box.bottom > innerHeight - 6)
    target.scrollIntoView({block: "center", inline: "nearest"});
});
