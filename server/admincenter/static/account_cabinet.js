"use strict";
const get = id => document.getElementById(id);
const message = get("message");
const csrf = document.querySelector('meta[name="court-csrf"]')?.content;
// Trusted server-rendered display flags; only the backend admits routes.
const accountStageReadOnly = document.querySelector('meta[name="court-account-stage"]')?.content === "read-only";
const registrationMode = document.querySelector('meta[name="court-registration-mode"]')?.content;
const ordinaryRegistration = registrationMode === "ordinary-contract-v2" && (!accountStageReadOnly || document.querySelector('meta[name="court-registration"]')?.content === "enabled");
const registrationDisabled = accountStageReadOnly ? document.querySelector('meta[name="court-registration"]')?.content !== "enabled" : !ordinaryRegistration;
let registrationPolicy = null;
const resetDisabled = accountStageReadOnly && document.querySelector('meta[name="court-reset"]')?.content !== "enabled";
const stagePaymentNote = "Оплата и сверка платежей пока недоступны. История сохранена.";
function notify(value) { message.textContent = value; }
async function api(path, body) {
  const headers = {"Accept":"application/json"};
  const init = {headers, credentials:"same-origin", cache:"no-store"};
  if (body !== undefined) {
    init.method = "POST";
    headers["Content-Type"] = "application/json";
    if (csrf) headers["X-Court-CSRF"] = csrf;
    init.body = JSON.stringify(body);
  }
  const response = await fetch("/api/account/" + path, init);
  // A proxy error page is not an account API response. Never display parser text.
  let data;
  try { data = await response.json(); }
  catch (_) { throw new Error("Сервер временно недоступен. Повторите позже."); }
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    throw new Error("Сервер временно недоступен. Повторите позже.");
  }
  if (!response.ok) {
    if (csrf && response.status === 401) {
      location.replace("/account");
      throw new Error("Сессия завершена.");
    }
    throw new Error(data.error || "Действие не выполнено.");
  }
  return data;
}
let busy = false;
let profile = null;
let pending = null;
let candidate = null;
let syntheticCandidate = null;
let loaded = false;
async function task(work) {
  if (busy) return;
  busy = true;
  updateButtons();
  notify("Выполняется...");
  try { await work(); }
  catch (error) { notify(error instanceof Error ? error.message : "Не удалось связаться с сервером."); }
  finally { busy = false; updateButtons(); }
}
// Commercial server policy reports effective auto-renew disabled separately
// from a historical, still-revocable consent. Old test profiles lack both fields.
function priorRenewalConsent(current) {
  if (!current) return null;
  if (!Object.hasOwn(current,"legacy_auto_renew_consent") && !Object.hasOwn(current,"auto_renew_allowed"))
    return typeof current.auto_renew === "boolean" ? current.auto_renew : null;
  if (current.auto_renew_allowed !== false || current.auto_renew !== false ||
      typeof current.legacy_auto_renew_consent !== "boolean" || current.next_charge_at !== null) return null;
  return current.legacy_auto_renew_consent;
}
// The server owns the clock, the registration window and payment evidence.
// Neither a local date nor a pending order can establish the effective period.
function trialState(current) {
  const end = current?.trial_until;
  if (typeof end !== "string" ||
      !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$/.test(end) ||
      !Number.isFinite(Date.parse(end)) || current.trial_payment_allowed !== true) return "unavailable";
  const state = current.trial_status;
  const kind = current.subscription_kind;
  if (state === "active" && current.trial_active === true && ["trial","inactive"].includes(kind)) return state;
  if (state === "expired" && current.trial_active === false && kind === "inactive") return state;
  if (state === "replaced" && current.trial_active === false && ["paid","inactive"].includes(kind)) return state;
  return "unavailable";
}
// Display only. Keep trialState unavailable for checkout.
function showOwnerAccess(current) {
  const end = current.trial_until;
  return current.subscription_kind === "complimentary" && current.active === true &&
    current.paid_until === null && current.payment_review === false &&
    current.trial_status === "unavailable" && current.trial_active === false &&
    current.trial_payment_allowed === false &&
    (current.blocked === undefined || current.blocked === false) &&
    (current.status === undefined || current.status === "active") &&
    (current.firm_status === undefined || current.firm_status === "active") &&
    typeof end === "string" && /^(?!0000)\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(end) &&
    Number.isFinite(Date.parse(end)) && new Date(end).toISOString().slice(0,19) === end.slice(0,19);
}
const earlyTrialNote = "Оплата добровольна: после подтверждения платежа начинается оплаченный период 30 дней, оставшиеся бесплатные дни не прибавляются.";
const unknownTrialNote = "Не удалось подтвердить состояние пробного периода. Обновите кабинет.";
// Display/admission hint only: the API still owns quote/payment authority.
function newManualCheckoutAvailable(current) {
  return current?.fixture_checkout_mode !== true && current?.new_checkout_available === true &&
    !["synthetic-preview","unavailable"].includes(current?.tariff_preview?.state);
}
function updateButtons() {
  if (!csrf) {
    get("enter").disabled = busy;
    get("register").disabled = busy || registrationDisabled || (ordinaryRegistration &&
      (!registrationPolicy || registrationPolicy.loading() || (registrationPolicy.ready() && !registrationPolicy.selection())));
    get("reset").disabled = busy || resetDisabled;
    return;
  }
  const fixture = profile?.fixture_checkout_mode === true;
  const fixtureCanOpen = pending ?
    profile?.synthetic_local_preview_available === true && !!pending.local_confirmation &&
      (pending.local_confirmation.kind === "synthetic-order" || pending.retry_available !== false) :
    profile?.synthetic_checkout_available === true;
  get("pay").disabled = accountStageReadOnly || busy || !loaded || trialState(profile) === "unavailable" || (fixture ? !fixtureCanOpen :
    pending?.retry_available === false || !!pending?.save_payment_method || priorRenewalConsent(profile) !== false || (!newManualCheckoutAvailable(profile) && !pending));
  get("reconcile").disabled = accountStageReadOnly || busy || !loaded || !pending ||
    (fixture ? pending.local_confirmation?.kind !== "synthetic-order" : pending.retry_available === false);
  get("renew").disabled = accountStageReadOnly || busy || !loaded || priorRenewalConsent(profile) !== true;
  get("logout").disabled = busy;
  get("support-refresh").disabled = busy;
}
if (!csrf) {
  if (ordinaryRegistration && globalThis.CourtRegistrationPolicy) registrationPolicy = globalThis.CourtRegistrationPolicy.controller(updateButtons);
  get("login").addEventListener("submit", event => {
    event.preventDefault();
    task(async () => {
      try {
        await api("browser/login", {email:get("email").value, password:get("password").value});
        location.replace("/account");
      } finally { get("password").value = ""; }
    });
  });
  for (const id of ["register","reset"]) {
    get(id).addEventListener("click", () => {
      if ((id === "register" && registrationDisabled) || (id === "reset" && resetDisabled)) {
        notify(id === "register" ? "Регистрация пока недоступна." : "Восстановление пароля пока недоступно.");
        return;
      }
      if (id === "register" && ordinaryRegistration) {
        if (!registrationPolicy || registrationPolicy.loading()) return;
        if (!registrationPolicy.ready()) {
          task(async () => { const ok = await registrationPolicy.load(); notify(ok ? "Ознакомьтесь с документами регистрации." : "Документы регистрации пока недоступны."); });
          return;
        }
        const acceptance = registrationPolicy.selection();
        if (!acceptance || !get("email").reportValidity()) return;
        task(async () => {
          try {
            const data = await api(id, {email:get("email").value, acceptance});
            registrationPolicy.invalidate();
            notify(data.message || "Проверьте электронную почту.");
          } catch (error) {
            await registrationPolicy.load();
            throw error;
          }
        });
        return;
      }
      if (!get("email").reportValidity()) return;
      task(async () => {
        const data = await api(id, {email:get("email").value});
        notify(data.message || "Проверьте электронную почту.");
      });
    });
  }
  updateButtons();
} else {
  // The fragment links have no network effect. Close the flyout after a
  // selection and retain a useful keyboard focus target at the heading.
  const menu = get("sections-menu");
  menu.addEventListener("click", event => {
    const link = event.target.closest("a[href^='#section-']");
    if (!link || !menu.contains(link)) return;
    const target = get(link.hash.slice(1));
    if (!target) return;
    event.preventDefault();
    menu.open = false;
    target.focus({preventScroll:true});
    target.scrollIntoView({block:"start"});
  });
  menu.addEventListener("keydown", event => {
    if (event.key === "Escape" && menu.open) {
      menu.open = false;
      menu.querySelector("summary").focus();
      event.preventDefault();
    }
  });
  const states = {"pending":"Ожидает подтверждения","credited":"Зачислен","canceled":"Отменён","refunded":"Возврат"};
  const date = value => {
    if (!value) return "—";
    const parsed = new Date(value);
    return Number.isNaN(parsed.valueOf()) ? "—" : parsed.toLocaleString("ru-RU");
  };
  const safeOrder = order => order && /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(order.order_id);
  async function refresh() {
    loaded = false;
    updateButtons();
    // Read the order first; entitlement is always fetched independently from
    // the authenticated server, never inferred from an order or return URL.
    const history = await api("orders");
    const current = await api("me");
    if (!Array.isArray(history.orders)) throw new Error("Не удалось загрузить историю.");
    profile = current;
    get("email").textContent = current.email;
    get("status").textContent = current.payment_review ? "Требуется проверка платежа" : current.active ? "Активна" : "Неактивна";
    get("status").dataset.state = current.payment_review || !current.active ? "attention" : "active";
    get("until").textContent = date(current.paid_until);
    get("trial").textContent = date(current.trial_until);
    get("price").textContent = current.tariff_preview?.state === "synthetic-preview" ?
      current.price_rub + " ₽ / " + current.period_days + " дней (тестовый тариф, не для оплаты)" :
      !newManualCheckoutAvailable(current) ? "Новый тариф пока недоступен" :
      current.price_rub + " ₽ / " + current.period_days + " дней";
    const priorConsent = priorRenewalConsent(current);
    get("previous-renewal").hidden = priorConsent === false;
    get("renew").hidden = priorConsent !== true;
    get("renew-status").textContent = priorConsent === true ?
      "Сервис сообщает о ранее сохранённом согласии. Его можно отключить. Новое автоматическое продление не предлагается." :
      priorConsent === null ? "Не удалось подтвердить состояние прежнего согласия. Обновите кабинет или обратитесь в поддержку." : "";
    get("orders").replaceChildren();
    for (const order of history.orders) {
      const row = document.createElement("li");
      row.textContent = date(order.created_at) + " · " + order.amount + " ₽ · " +
        (order.local_confirmation?.kind === "synthetic-order" ? "Тестовый заказ (без оплаты)" :
          (states[order.state] || "Неизвестный статус")) + (order.mode === "renew" ? " · Прежнее автопродление" : "");
      get("orders").append(row);
    }
    if (!history.orders.length) {
      const row = document.createElement("li");
      row.textContent = "Платежей пока нет.";
      get("orders").append(row);
    }
    pending = history.orders.find(order => order.mode === "manual" && order.state === "pending" && safeOrder(order)) || null;
    if (pending) candidate = null;
    // A verified terminal status also clears an uncertain local candidate. If the
    // request failed before reaching the server, keep the same UUID for the retry.
    if (candidate && history.orders.some(o => o.order_id === candidate.order_id && o.state !== "pending")) candidate = null;
    get("payment-note").textContent = pending ?
      "Имеется незавершённый платёж. Сначала проверьте его или вернитесь к той же оплате." :
      "Оплата проходит на защищённой странице платёжного сервиса.";
    if (!newManualCheckoutAvailable(current)) {
      get("payment-note").textContent = pending ?
        "Прежний заказ сохраняет свою цену: " + pending.amount + " ₽. Новый заказ пока недоступен." :
        "Новые платежи недоступны до отдельного подтверждения условий. Оплаченный период не изменяется.";
    }
    if (pending?.retry_available === false) get("payment-note").textContent = "Тестовый заказ: оплата и сверка у провайдера недоступны.";
    get("pay").textContent = pending?.retry_available === false ? "Тестовый заказ" : pending ? "Продолжить прежнюю оплату" :
      !newManualCheckoutAvailable(current) ? "Новая оплата недоступна" : "Перейти к оплате";
    if (current.fixture_checkout_mode === true) {
      get("pay").textContent = pending ? "Просмотреть прежний заказ" :
        current.synthetic_checkout_available === true ? "Создать тестовый заказ" : "Тестовый заказ недоступен";
      if (pending?.local_confirmation) {
        const ref = pending.local_confirmation;
        get("payment-note").textContent = (ref.kind === "synthetic-order" ? "Тестовый заказ" : "Прежний заказ") +
          ": " + pending.amount + " ₽ / " + pending.period_days + " дней. № " + ref.reference +
          ". Реальная оплата и QR недоступны. Ожидается подтверждение: проверьте позже, не создавая новый заказ.";
        if (ref.kind === "synthetic-order") get("pay").textContent = "Открыть тестовую страницу СБП";
      } else {
        get("payment-note").textContent = pending ? "Прежний заказ сохранён. QR недоступен в тестовом кабинете." :
          "Только тест. Реальная оплата и QR недоступны.";
      }
    }
    if (current.fixture_checkout_mode !== true && pending?.save_payment_method) {
      get("payment-note").textContent = "Прежний заказ сохранён: " + pending.amount + " ₽. Для него запрошено сохранение способа оплаты; не повторяйте заказ, сначала проверьте его или обратитесь в поддержку.";
      get("pay").textContent = "Прежний заказ требует проверки";
    } else if (current.fixture_checkout_mode !== true && priorConsent !== false) {
      get("payment-note").textContent = priorConsent === true ? "Сначала отключите прежнее согласие. Новое продление проводится вручную." :
        "Не удалось подтвердить состояние прежнего согласия. Проверьте кабинет или обратитесь в поддержку.";
      get("pay").textContent = "Продление пока недоступно";
    }
    const trial = trialState(current);
    // Display the historical end as an explicit UTC value supplied by /me.
    // The local clock is never consulted and trial is not an entitlement claim.
    if (trial === "active") {
      get("trial").textContent = "7 дней бесплатно после регистрации, без карты и автосписаний. До: " + current.trial_until + " (UTC)";
      if (current.fixture_checkout_mode === true)
        get("payment-note").textContent += " Правило продукта: " + earlyTrialNote;
      else {
        get("payment-note").textContent += " " + earlyTrialNote;
        if (current.active === true && current.subscription_kind === "trial")
          get("status").textContent = "Бесплатный период";
      }
    } else if (trial === "expired") {
      get("trial").textContent = "Бесплатный период завершён: " + current.trial_until + " (UTC)";
      if (current.subscription_kind === "inactive")
        get("payment-note").textContent += " После окончания бесплатного периода весь интерфейс программы блокируется, кроме личного кабинета; локальные файлы сохраняются. Оплата в кабинете остаётся доступной при подтверждённых условиях.";
    } else if (trial === "replaced") {
      get("trial").textContent = "Бесплатный период завершён при переходе на оплаченный доступ.";
    } else if (showOwnerAccess(current)) {
      get("status").textContent = "Бессрочный доступ владельца";
      get("trial").textContent = "Пробный период не применяется";
    } else {
      get("trial").textContent = unknownTrialNote;
      get("payment-note").textContent += " " + unknownTrialNote;
    }
    if (accountStageReadOnly) {
      get("price").textContent = "Оплата недоступна на данном этапе";
      get("pay").textContent = "Оплата недоступна";
      get("reconcile").textContent = "Сверка недоступна";
      get("payment-note").textContent = (pending ?
        "Прежний заказ сохранён по своей цене: " + pending.amount + " ₽. " : "") + stagePaymentNote;
      if (trial === "expired" && current.subscription_kind === "inactive")
        get("payment-note").textContent += " После окончания бесплатного периода весь интерфейс программы блокируется, кроме личного кабинета; локальные файлы сохраняются.";
      get("renew").hidden = true;
      if (priorConsent === true) {
        get("renew-status").textContent = "Прежнее согласие сохранено для справки. Управление им пока недоступно. Новое автоматическое продление не предлагается.";
      }
    }
    loaded = true;
    updateButtons();
  }
  function openSyntheticOrder(ref, expected) {
    if (!safeOrder(expected) || !ref || ref.kind !== "synthetic-order" || ref.can_pay !== false ||
        ref.confirmation_url !== null || ref.reference !== expected.order_id || ref.amount !== expected.amount ||
        ref.currency !== "RUB" || expected.currency !== "RUB" || ref.period_days !== 30 || expected.period_days !== 30)
      throw new Error("Недопустимый тестовый ответ.");
    // This is a local read-only fixture route, not a provider link or QR.
    location.assign("/account/tariff-preview/order/" + expected.order_id);
  }
  get("pay").addEventListener("click", () => task(async () => {
    if (accountStageReadOnly) { notify(stagePaymentNote); return; }
    await refresh();
    if (trialState(profile) === "unavailable") throw new Error(unknownTrialNote);
    if (profile.fixture_checkout_mode === true) {
      if (pending) {
        if (profile.synthetic_local_preview_available !== true || !pending.local_confirmation ||
            (pending.local_confirmation.kind !== "synthetic-order" && pending.retry_available === false))
          throw new Error("Прежний заказ сохранён; оплата недоступна.");
        const ref = await api("tariff-preview/local-order", {order_id:pending.order_id});
        if (pending.local_confirmation.kind === "synthetic-order") { openSyntheticOrder(ref,pending); return; }
        if (ref.can_pay !== false || ref.confirmation_url !== null || ref.reference !== pending.order_id ||
            ref.kind !== "historical-order" || ref.amount !== pending.amount ||
            ref.currency !== pending.currency || ref.period_days !== pending.period_days)
          throw new Error("Недопустимый тестовый ответ.");
        notify("Прежний заказ: " + ref.amount + " ₽ / " + ref.period_days + " дней. № " +
          ref.reference + ". QR и оплата недоступны.");
        return;
      }
      if (profile.synthetic_checkout_available !== true) throw new Error("Тестовый заказ недоступен.");
      const q = await api("tariff-preview/quote", {});
      const asMoney = n => String(Math.floor(n / 100)) + "." + String(n % 100).padStart(2, "0");
      if (q.can_pay !== false || q.state !== "synthetic-preview" || !safeOrder({order_id:q.quote_id}) ||
          !Number.isSafeInteger(q.amount_minor) || q.amount_minor <= 0 ||
          q.currency !== "RUB" || q.period_days !== 30 || !Number.isSafeInteger(q.version) ||
          q.version !== profile.tariff_preview?.version || asMoney(q.amount_minor) !== profile.price_rub ||
          q.effective_at !== profile.tariff_preview?.effective_at) {
        await refresh();throw new Error("Тариф изменился. Проверьте обновлённые условия.");
      }
      if (!window.confirm("Создать только тестовый заказ? " + asMoney(q.amount_minor) + " ₽ / " +
          q.period_days + " дней, версия " + q.version + ", действует с " + q.effective_at + " (UTC)" +
          ". Реальной оплаты не будет." + (trialState(profile) === "active" ? " Правило продукта: " + earlyTrialNote : ""))) { notify("Тестовый заказ не создан."); return; }
      if (!syntheticCandidate || syntheticCandidate.quote_id !== q.quote_id)
        syntheticCandidate = {quote_id:q.quote_id,order_id:crypto.randomUUID()};
      const ack = {quote_id:q.quote_id,version:q.version,amount_minor:q.amount_minor,currency:q.currency,
        period_days:q.period_days,effective_at:q.effective_at};
      const result = await api("tariff-preview/accept",{order_id:syntheticCandidate.order_id,acknowledgement:ack,confirmed:true});
      const ref = result.local_confirmation;
      if (result.can_pay !== false || result.amount !== asMoney(q.amount_minor) || result.currency !== q.currency ||
          result.period_days !== q.period_days || !ref || ref.can_pay !== false || ref.confirmation_url !== null ||
          ref.reference !== syntheticCandidate.order_id || ref.kind !== "synthetic-order" ||
          ref.amount !== result.amount || ref.currency !== q.currency || ref.period_days !== q.period_days)
        throw new Error("Недопустимый тестовый ответ.");
      const expected = {order_id:syntheticCandidate.order_id,amount:result.amount,currency:q.currency,period_days:q.period_days};
      syntheticCandidate = null;
      await refresh();
      if (!pending || pending.order_id !== expected.order_id || pending.amount !== expected.amount ||
          pending.currency !== expected.currency || pending.period_days !== expected.period_days)
        throw new Error("Не удалось подтвердить создание заказа. Обновите кабинет.");
      openSyntheticOrder(ref,expected);
      return;
    }
    // Refresh may discover a new effective price after the user clicked.
    if (pending?.retry_available === false || (!newManualCheckoutAvailable(profile) && !pending))
      throw new Error("Новая оплата пока недоступна.");
    if (priorRenewalConsent(profile) !== false || pending?.save_payment_method)
      throw new Error("Сначала проверьте прежний заказ или отключите прежнее согласие.");
    // An early purchase is optional, not part of registration or renewal.
    // State is reloaded just before the user action; the server remains the
    // settlement authority. Historical orders retain their UUID and price.
    if (trialState(profile) === "active" && !window.confirm(earlyTrialNote + " Продолжить вручную через СБП?")) {
      notify("Оплата не начата."); return;
    }
    const order = pending || candidate || {
      order_id:crypto.randomUUID(), save_payment_method:false
    };
    candidate = order;
    let data;
    try {
      data = await api("checkout", {order_id:order.order_id, save_payment_method:false});
    } catch (error) {
      // Recover a server-created order after a lost response or competing tab.
      // Keep the candidate if the refresh also fails.
      try { await refresh(); } catch (_) {}
      throw error;
    }
    if (data.state === "pending") {
      const target = new URL(data.confirmation_url);
      if (target.protocol !== "https:" || !["yookassa.ru","yoomoney.ru"].includes(target.hostname)
          || target.username || target.password || (target.port && target.port !== "443"))
        throw new Error("Получен недопустимый адрес оплаты.");
      location.assign(target.href);
    } else {
      candidate = null;
      await refresh();
      notify("Статус платежа обновлён.");
    }
  }));
  get("reconcile").addEventListener("click", () => task(async () => {
    if (accountStageReadOnly) { notify(stagePaymentNote); return; }
    if (!pending) return;
    if (profile?.fixture_checkout_mode === true) {
      if (pending.local_confirmation?.kind !== "synthetic-order") return;
      const id = pending.order_id;
      await refresh();
      notify(pending?.order_id === id ? "Тестовый заказ ожидает подтверждения. Реального платежа нет." :
        "Статус обновлён по данным сервера. Возврат не подтверждает оплату.");
      return;
    }
    if (pending.retry_available === false) return;
    await api("checkout/" + pending.order_id + "/reconcile", {});
    await refresh();
    notify("Статус платежа проверен.");
  }));
  get("renew").addEventListener("click", () => task(async () => {
    if (accountStageReadOnly) { notify("Управление прежним согласием пока недоступно."); return; }
    await refresh();
    const priorConsent = priorRenewalConsent(profile);
    if (priorConsent !== true) { notify(priorConsent === false ? "Прежнего согласия нет." : "Статус прежнего согласия требует проверки."); return; }
    await api("autorenew", {enabled:false});
    await refresh();
    notify(priorRenewalConsent(profile) === false ?
      "Прежнее согласие отключено." : "Статус прежнего согласия требует проверки.");
  }));
  get("logout").addEventListener("click", () => task(async () => {
    await api("logout", {});
    location.replace("/account");
  }));
  async function refreshReports() {
    try {
      const current = await api("support/reports");
      if (!Array.isArray(current.reports)) throw new Error();
      const list = get("support-reports");
      list.replaceChildren();
      const labels = {new:"Получен",reviewing:"В работе",resolved:"Решён"};
      for (const item of current.reports) {
        const row = document.createElement("li");
        row.textContent = date(item.received_at * 1000) + " · " + (labels[item.status] || "Неизвестный статус") +
          " · № " + item.report_id;
        list.append(row);
      }
      get("support-note").textContent = current.reports.length ? "" : "Отправленных отчётов пока нет.";
    } catch (_) {
      get("support-note").textContent = "Не удалось загрузить обращения. Повторите позже.";
    }
  }
  get("support-refresh").addEventListener("click", () => task(async () => { await refreshReports(); notify(""); }));
  task(async () => { await refresh(); await refreshReports(); notify(""); });
}
