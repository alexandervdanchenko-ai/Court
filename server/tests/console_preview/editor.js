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
