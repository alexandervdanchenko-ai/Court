"use strict";
(function () {
  // Shared only by the two ordinary registration pages; no storage or trackers.
  const get = id => document.getElementById(id);
  function exactKeys(object, keys) {
    return object !== null && typeof object === "object" && !Array.isArray(object) &&
      Object.keys(object).length === keys.length && keys.every(key => Object.hasOwn(object, key));
  }
  async function reviewedDocument(value) {
    if (!exactKeys(value, ["version", "sha256", "text"]) ||
        typeof value.version !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(value.version) ||
        typeof value.sha256 !== "string" || !/^[a-f0-9]{64}$/.test(value.sha256) ||
        typeof value.text !== "string" || !value.text || !globalThis.crypto?.subtle) throw new Error("policy");
    const bytes = new TextEncoder().encode(value.text);
    if (bytes.length > 256 * 1024) throw new Error("policy");
    const digest = new Uint8Array(await globalThis.crypto.subtle.digest("SHA-256", bytes));
    const actual = Array.from(digest, b => b.toString(16).padStart(2, "0")).join("");
    if (actual !== value.sha256) throw new Error("policy");
    return {version:value.version, sha256:value.sha256, text:value.text};
  }
  function controller(onChange) {
    const panel = get("registration-policy"), status = get("policy-status");
    const terms = get("policy-terms"), privacyNotice = get("policy-privacy-notice");
    const acceptTerms = get("accept-terms"), ackPrivacy = get("acknowledge-privacy-notice"), refresh = get("refresh-policy");
    if (![panel,status,terms,privacyNotice,acceptTerms,ackPrivacy,refresh].every(Boolean)) throw new Error("policy");
    let policy = null, loading = false;
    function invalidate() {
      policy = null;
      terms.textContent = ""; privacyNotice.textContent = "";
      acceptTerms.checked = false; ackPrivacy.checked = false;
      acceptTerms.disabled = true; ackPrivacy.disabled = true;
      onChange();
    }
    function selection() {
      if (!policy || loading || acceptTerms.checked !== true || ackPrivacy.checked !== true) return null;
      return {contract:"courtmon-registration/2",
        terms:{accepted:true,version:policy.terms.version,sha256:policy.terms.sha256},
        privacy_notice:{acknowledged:true,version:policy.privacy_notice.version,sha256:policy.privacy_notice.sha256}};
    }
    async function load() {
      if (loading) return false;
      loading = true; refresh.disabled = true; panel.hidden = false; invalidate();
      status.textContent = "Загружаем действующие документы...";
      try {
        const response = await fetch("/api/account/register", {method:"POST", headers:{"Content-Type":"application/json"},
          credentials:"same-origin", cache:"no-store", body:JSON.stringify({policy_preview:true})});
        if (!response.ok) throw new Error("policy");
        const data = await response.json();
        if (!exactKeys(data, ["registration_policy"]) || !exactKeys(data.registration_policy, ["contract","terms","privacy_notice"]) || data.registration_policy.contract !== "courtmon-registration/2") throw new Error("policy");
        const nextTerms = await reviewedDocument(data.registration_policy.terms);
        const nextPrivacy = await reviewedDocument(data.registration_policy.privacy_notice);
        if (nextTerms.sha256 === nextPrivacy.sha256) throw new Error("policy");
        policy = {terms:nextTerms, privacy_notice:nextPrivacy};
        terms.textContent = nextTerms.text; privacyNotice.textContent = nextPrivacy.text;
        acceptTerms.disabled = false; ackPrivacy.disabled = false;
        status.textContent = "Прочитайте условия бесплатной регистрации и политику обработки персональных данных, отметьте каждый пункт отдельно.";
        return true;
      } catch (_) {
        invalidate();
        status.textContent = "Не удалось подтвердить действующие документы. Регистрация недоступна до обновления документов.";
        return false;
      } finally {
        loading = false; refresh.disabled = false; onChange();
      }
    }
    acceptTerms.addEventListener("change", onChange);
    ackPrivacy.addEventListener("change", onChange);
    refresh.addEventListener("click", () => { void load(); });
    return {load, selection, invalidate, ready:() => policy !== null, loading:() => loading};
  }
  globalThis.CourtRegistrationPolicy = Object.freeze({controller});

  const form = get("challenge");
  if (!form) return; // On the cabinet this file provides only the shared controller.
  const message = get("message"), password = get("password"), submit = get("submit");
  const token = new URLSearchParams(location.hash.slice(1)).get("token") || "";
  history.replaceState(null, "", location.pathname);
  const verify = location.pathname === "/account/verify";
  const mode = document.querySelector('meta[name="court-registration-mode"]')?.content;
  const ordinary = verify && mode === "ordinary-contract-v2";
  if (!/^[A-Za-z0-9_-]{43}$/.test(token)) {
    form.hidden = true;
    message.textContent = "Ссылка отсутствует или недействительна. Запросите новое письмо.";
    return;
  }
  if (verify && mode !== "owner" && !ordinary) {
    form.hidden = true;
    message.textContent = "Регистрация пока недоступна.";
    return;
  }
  let busy = false, policy = null;
  const update = () => { submit.disabled = busy || (ordinary && !policy?.selection()); };
  if (ordinary) {
    policy = controller(update);
    update();
    void policy.load();
  }
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (busy) return;
    const acceptance = ordinary ? policy.selection() : null;
    if (ordinary && !acceptance) return;
    busy = true; update(); message.textContent = "Проверяем...";
    try {
      const payload = {token, password:password.value};
      if (ordinary) payload.acceptance = acceptance;
      const result = await fetch(verify ? "/api/account/verify" : "/api/account/reset/complete", {method:"POST",
        headers:{"Content-Type":"application/json"}, credentials:"same-origin", cache:"no-store", body:JSON.stringify(payload)});
      const data = await result.json();
      if (result.ok && data.ok === true) {
        if (ordinary) policy.invalidate();
        form.hidden = true;
        message.textContent = "Пароль установлен. Теперь можно войти в CourtMonitor.";
      } else {
        message.textContent = typeof data.error === "string" ? data.error : "Действие не выполнено. Запросите новое письмо.";
        if (ordinary) await policy.load(); // no automatic retry or token consumption by UI
      }
    } catch (_) {
      message.textContent = "Не удалось связаться с сервером. Повторите попытку.";
      if (ordinary) await policy.load();
    } finally {
      password.value = "";
      busy = false; update();
    }
  });
})();
