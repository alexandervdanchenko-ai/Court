const draft = document.querySelector("form");
function invalidate() {
  draft.querySelector("[value=save]")?.remove();
  const snapshot = document.querySelector("#snapshot");
  if (snapshot) snapshot.remove();
  const message = "Текст изменён. Обновите предпросмотр.";
  const summary = document.querySelector("#error-summary");
  if (summary) {
    for (const field of draft.querySelectorAll('textarea[aria-invalid="true"]')) {
      if (field.value === field.defaultValue) continue;
      field.removeAttribute("aria-invalid");
      const hint = document.getElementById(field.getAttribute("aria-describedby"));
      hint.setAttribute("role", "status");
      hint.textContent = "Проверка устарела. Обновите предпросмотр.";
      summary.querySelector(`a[href="#${field.id}"]`).remove();
    }
    if (!summary.querySelector("a")) summary.querySelector("p").textContent = message;
  }
  document.querySelector("#notice").textContent = message;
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
