"use strict";
const form = document.getElementById("challenge");
const message = document.getElementById("message");
const password = document.getElementById("password");
const submit = document.getElementById("submit");
const token = new URLSearchParams(location.hash.slice(1)).get("token") || "";
history.replaceState(null, "", location.pathname);
if (!/^[A-Za-z0-9_-]{43}$/.test(token)) {
  form.hidden = true;
  message.textContent = "Ссылка отсутствует или недействительна. Запросите новое письмо.";
} else {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    submit.disabled = true;
    message.textContent = "Проверяем...";
    try {
      const endpoint = location.pathname === "/account/verify"
        ? "/api/account/verify" : "/api/account/reset/complete";
      const result = await fetch(endpoint, {method: "POST",
        headers: {"Content-Type": "application/json"}, credentials: "same-origin",
        body: JSON.stringify({token: token, password: password.value})});
      const data = await result.json();
      password.value = "";
      if (result.ok && data.ok === true) {
        form.hidden = true;
        message.textContent = "Пароль установлен. Теперь можно войти в CourtMonitor.";
      } else {
        message.textContent = data.error || "Действие не выполнено. Запросите новое письмо.";
      }
    } catch (_) {
      message.textContent = "Не удалось связаться с сервером. Повторите попытку.";
    } finally {
      submit.disabled = false;
    }
  });
}
