/* =========================================================
   ONLINE PAYMENT, RECEIPT AND "MY BOOKING"

   Flow:  guest fills the booking form -> the room is HELD (see policies.holdMinutes)
          -> guest pays (full amount or a deposit) by GCash / Maya / bank transfer
          -> the booking is CONFIRMED and a receipt is shown (and "emailed").

   DEMO NOTE: there is no real payment gateway here. Pressing "I've paid" tells the server the
   money arrived. To go live, the server (backend/public_api.py -> pay_booking) must check with
   GCash / Maya / the bank before confirming. The QR code and account numbers are samples too.
   ========================================================= */

const payState = { booking: null, email: "", option: "full", method: "", deadline: 0, timer: null, busy: false };
const lookupState = { email: "", info: null };

const fmtLongDate = (iso) => iso
  ? new Date(String(iso).slice(0, 10) + "T00:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })
  : "\u2014";
const peso2 = (n) => "\u20B1" + Number(n || 0).toLocaleString("en-PH", { minimumFractionDigits: 0, maximumFractionDigits: 2 });

/* ---------- payment window ---------- */
function openPaymentModal(booking, email) {
  payState.booking = booking;
  payState.email = email;
  const awaiting = booking.status === "awaiting_payment";
  payState.option = awaiting ? "full" : "balance";
  const methods = booking.methods && booking.methods.length ? booking.methods : policies.methods;
  payState.method = methods[0].name;
  payState.deadline = awaiting ? Date.now() + (booking.holdSecondsLeft || 0) * 1000 : 0;
  payState.busy = false;

  document.getElementById("payTitle").textContent = awaiting ? "Complete your payment" : "Pay your remaining balance";
  document.getElementById("paySummary").textContent =
    `${booking.reference} \u00B7 Room ${booking.roomNumber} (${booking.roomType}) \u00B7 ${fmtLongDate(booking.checkIn)} \u2192 ${fmtLongDate(booking.checkOut)} \u00B7 ${booking.nights} night${booking.nights > 1 ? "s" : ""}`;
  const btn = document.getElementById("payConfirmBtn");
  btn.disabled = false;
  btn.innerHTML = "I've paid &mdash; confirm my payment";

  renderPaymentChoices();
  renderPaymentQr();
  startHoldTimer();
  openModal("paymentModalBackdrop");
}

function paymentAmount() {
  const b = payState.booking;
  if (payState.option === "deposit") return b.minDeposit;
  if (payState.option === "balance") return b.balance;
  return b.total;
}

function renderPaymentChoices() {
  const b = payState.booking;
  const awaiting = b.status === "awaiting_payment";
  const options = [];
  if (awaiting) {
    options.push({ id: "full", title: "Pay in full", amount: b.total, note: "Nothing more to pay later." });
    if (b.minDeposit < b.total) {
      options.push({
        id: "deposit", title: `Pay a ${policies.depositPercent}% deposit`, amount: b.minDeposit,
        note: `The remaining ${peso2(b.total - b.minDeposit)} can be paid online any time before check-in.`,
      });
    }
  } else {
    options.push({ id: "balance", title: "Pay remaining balance", amount: b.balance, note: "Settles your booking in full." });
  }
  document.getElementById("payOptions").innerHTML = options.map((o) => `
    <label class="pay-choice${payState.option === o.id ? " is-selected" : ""}">
      <input type="radio" name="payOption" value="${o.id}" ${payState.option === o.id ? "checked" : ""}>
      <span class="pay-choice-main"><strong>${escapeHTML(o.title)}</strong><em>${peso2(o.amount)}</em></span>
      <span class="pay-choice-note">${escapeHTML(o.note)}</span>
    </label>`).join("");

  const methods = b.methods && b.methods.length ? b.methods : policies.methods;
  document.getElementById("payMethods").innerHTML = methods.map((m) => `
    <label class="pay-method${payState.method === m.name ? " is-selected" : ""}">
      <input type="radio" name="payMethod" value="${escapeHTML(m.name)}" ${payState.method === m.name ? "checked" : ""}>
      <span>${escapeHTML(m.name)}</span>
    </label>`).join("");
}

function renderPaymentQr() {
  const b = payState.booking;
  const methods = b.methods && b.methods.length ? b.methods : policies.methods;
  const m = methods.find((x) => x.name === payState.method) || methods[0];
  const amount = paymentAmount();
  // Sample QR: it carries the payment details as text. A real wallet/bank QR comes from their merchant tools.
  const payload = `BRLODGE|${m.name}|${b.reference}|PHP${Number(amount).toFixed(2)}|${m.accountNumber || ""}`;
  try {
    document.getElementById("payQr").innerHTML = qrSvg(payload);
  } catch (e) {
    document.getElementById("payQr").textContent = "QR unavailable";
  }
  document.getElementById("payAmount").textContent = `Amount to pay: ${peso2(amount)}`;
  const rows = [];
  if (m.bankName) rows.push(["Bank", m.bankName]);
  if (m.accountName) rows.push(["Account name", m.accountName]);
  if (m.accountNumber) rows.push(["Account number", m.accountNumber]);
  rows.push(["Reference", b.reference]);
  document.getElementById("payAccount").innerHTML = rows.map(([k, v]) =>
    `<div><span>${escapeHTML(k)}</span><strong>${escapeHTML(v)}</strong></div>`).join("");
}

function startHoldTimer() {
  clearInterval(payState.timer);
  const banner = document.getElementById("payHold");
  if (!payState.deadline) { banner.hidden = true; return; }
  banner.hidden = false;
  const tick = () => {
    const left = Math.ceil((payState.deadline - Date.now()) / 1000);
    if (left <= 0) {
      clearInterval(payState.timer);
      banner.textContent = "This reservation has expired because payment was not received in time. Please book again.";
      banner.classList.add("is-expired");
      document.getElementById("payConfirmBtn").disabled = true;
      return;
    }
    banner.classList.remove("is-expired");
    banner.textContent = `Your room is held for ${String(Math.floor(left / 60)).padStart(2, "0")}:${String(left % 60).padStart(2, "0")}. Please pay before the time runs out.`;
  };
  tick();
  payState.timer = setInterval(tick, 1000);
}

function closePaymentModal() {
  clearInterval(payState.timer);
  const b = payState.booking;
  closeModal("paymentModalBackdrop");
  if (b && b.status === "awaiting_payment" && payState.deadline > Date.now()) {
    const mins = Math.max(1, Math.ceil((payState.deadline - Date.now()) / 60000));
    showToast(`Your room is held for about ${mins} more minute${mins > 1 ? "s" : ""}. To finish paying, use My Booking with ${b.reference} and your email.`);
  }
  payState.booking = null;
}

async function confirmPayment() {
  const b = payState.booking;
  if (!b || payState.busy) return;
  payState.busy = true;
  const btn = document.getElementById("payConfirmBtn");
  btn.disabled = true;
  btn.textContent = "Confirming payment\u2026";
  try {
    const result = await apiPost("/api/bookings/pay", {
      reference: b.reference, email: payState.email, option: payState.option, method: payState.method,
    });
    clearInterval(payState.timer);
    payState.booking = null;
    closeModal("paymentModalBackdrop");
    showReceipt(result.receipt);
    if (lookupState.info && lookupState.info.reference === result.booking.reference) renderLookupResult(result.booking);
    await refreshAll();
    rerunAvailabilitySearch();
  } catch (err) {
    showToast(err.message, "error");
    if (err.status === 409) {
      clearInterval(payState.timer);
      payState.booking = null;
      closeModal("paymentModalBackdrop");
      await refreshAll();
    } else {
      btn.disabled = false;
      btn.innerHTML = "I've paid &mdash; confirm my payment";
    }
  } finally {
    payState.busy = false;
  }
}

/* ---------- receipt ---------- */
function receiptHTML(r) {
  const paid = r.status === "Paid";
  const rows = [
    ["Receipt no.", r.receiptNo], ["Date", fmtLongDate(r.issuedAt)],
    ["Booking reference", r.bookingRef], ["Guest", r.customerName],
    ["Room", `${r.roomNumber} (${r.roomType})`],
    ["Check-in", `${fmtLongDate(r.checkIn)} (from 2:00 PM)`], ["Check-out", `${fmtLongDate(r.checkOut)} (by 12:00 noon)`],
    ["Nights", r.nights],
  ];
  const money = [
    ["Payment method", r.method], ["Transaction ID", r.transactionId || "\u2014"],
    ["Booking total", peso2(r.total)], ["Paid in this payment", peso2(r.amount)],
    ["Total paid so far", peso2(r.totalPaid)], ["Balance remaining", peso2(r.balance)],
  ];
  const line = ([k, v]) => `<div class="receipt-row"><span>${escapeHTML(k)}</span><strong>${escapeHTML(String(v))}</strong></div>`;
  return `
    <div class="receipt">
      <div class="receipt-head">
        <img src="images/logo1.png" alt="" class="receipt-logo">
        <div><h3>B&amp;R Mountain Lodge</h3><p>Official payment receipt</p></div>
      </div>
      <p class="receipt-badge ${paid ? "is-paid" : "is-partial"}">${paid ? "PAID IN FULL \u2014 BOOKING CONFIRMED" : "DEPOSIT RECEIVED \u2014 BOOKING CONFIRMED"}</p>
      <div class="receipt-block">${rows.map(line).join("")}</div>
      <div class="receipt-block">${money.map(line).join("")}</div>
      <p class="receipt-foot">${paid
        ? "Thank you! Please show this receipt or your booking reference at the reception."
        : `Your remaining balance of ${escapeHTML(peso2(r.balance))} can be paid online before check-in using <em>My Booking</em>.`}</p>
    </div>`;
}

function showReceipt(r) {
  const emailed = r.emailedTo
    ? `<p class="receipt-email">\u2709 A copy of this receipt was sent to <strong>${escapeHTML(r.emailedTo)}</strong>. You can also take a screenshot of this page.</p>`
    : "";
  document.getElementById("receiptContent").innerHTML = emailed + receiptHTML(r);
  openModal("receiptModalBackdrop");
}

/* ---------- My Booking ---------- */
const STATUS_LABEL = {
  awaiting_payment: "Awaiting payment", confirmed: "Confirmed", checked_in: "Checked in",
  completed: "Completed", cancelled: "Cancelled", expired: "Expired",
};

function renderLookupResult(info) {
  lookupState.info = info;
  const box = document.getElementById("lookupResult");
  const live = ["confirmed", "checked_in"].includes(info.status);
  const canRebook = ["confirmed", "checked_in", "completed"].includes(info.status) && !info.roomNumber.includes(",");
  const buttons = [];
  if (info.status === "awaiting_payment" && info.holdSecondsLeft > 0) {
    buttons.push(`<button class="btn btn-primary" data-lookup="pay" type="button">Complete payment</button>`);
  }
  if (live && info.balance > 0) buttons.push(`<button class="btn btn-primary" data-lookup="pay" type="button">Pay balance (${escapeHTML(peso2(info.balance))})</button>`);
  if (canRebook) buttons.push(`<button class="btn btn-ghost" data-lookup="rebook" type="button">Book again from my check-out date</button>`);

  let notice = "";
  if (info.status === "awaiting_payment") {
    notice = info.holdSecondsLeft > 0
      ? `<p class="lookup-notice">Your room is held for about ${Math.ceil(info.holdSecondsLeft / 60)} more minute(s). Pay to confirm your booking.</p>`
      : `<p class="lookup-notice is-bad">This reservation has run out of time and will be released. Please book again.</p>`;
  } else if (info.status === "expired") {
    notice = `<p class="lookup-notice is-bad">This reservation expired because payment was not received in time. Please book again.</p>`;
  } else if (info.status === "cancelled") {
    notice = `<p class="lookup-notice is-bad">This booking was cancelled. Please contact the lodge if you have questions.</p>`;
  } else if (live && info.balance > 0) {
    notice = `<p class="lookup-notice">A balance of <strong>${escapeHTML(peso2(info.balance))}</strong> is still unpaid. You can pay it online any time before check-in.</p>`;
  }

  const receipts = info.receipts.length ? `
    <div class="lookup-receipts"><h4>Receipts</h4>
      ${info.receipts.map((r, i) => `<button class="receipt-link" data-lookup="receipt" data-index="${i}" type="button">${escapeHTML(r.receiptNo)} \u00B7 ${escapeHTML(peso2(r.amount))} via ${escapeHTML(r.method)} \u00B7 ${escapeHTML(fmtLongDate(r.issuedAt))}</button>`).join("")}
    </div>` : "";

  const cell = (k, v) => `<div><span>${escapeHTML(k)}</span><strong>${escapeHTML(String(v))}</strong></div>`;
  box.innerHTML = `
    <div class="lookup-card">
      <div class="lookup-head">
        <div><p class="card-room-no">${escapeHTML(info.reference)}</p><h3>Room ${escapeHTML(info.roomNumber)} \u00B7 ${escapeHTML(info.roomType)}</h3></div>
        <span class="pill pill-${info.status}">${STATUS_LABEL[info.status] || info.status}</span>
      </div>
      <div class="lookup-grid">
        ${cell("Guest", info.customerName)}${cell("Check-in", fmtLongDate(info.checkIn))}${cell("Check-out", fmtLongDate(info.checkOut))}
        ${cell("Nights", info.nights)}${cell("Total", peso2(info.total))}${cell("Paid", peso2(info.paid))}${cell("Balance", peso2(info.balance))}
      </div>
      ${notice}
      ${buttons.length ? `<div class="lookup-actions">${buttons.join("")}</div>` : ""}
      ${receipts}
    </div>`;
}

async function handleLookup(e) {
  e.preventDefault();
  if (!backendOnline) {
    showToast("The reservation system can't be reached right now. Please try again shortly.", "error");
    return;
  }
  const reference = document.getElementById("lookupRef").value.trim();
  const email = document.getElementById("lookupEmail").value.trim();
  try {
    const info = await apiPost("/api/bookings/lookup", { reference, email });
    lookupState.email = email;
    renderLookupResult(info);
  } catch (err) {
    document.getElementById("lookupResult").innerHTML = "";
    lookupState.info = null;
    showToast(err.message, "error");
  }
}

function rebookFromLookup() {
  const info = lookupState.info;
  if (!info) return;
  const room = mockRooms.find((r) => r.number === info.roomNumber);
  if (!room) { showToast("That room could not be found.", "error"); return; }
  const today = toLocalISO(new Date());
  openBookingModal(room.id, {
    name: info.customerName,
    email: lookupState.email,
    checkIn: info.checkOut < today ? today : info.checkOut,
    nights: info.nights,
  });
}

/* ---------- wiring ---------- */
function initPaymentUI() {
  const confirmBtn = document.getElementById("payConfirmBtn");
  if (!confirmBtn) return;
  confirmBtn.addEventListener("click", confirmPayment);

  document.querySelectorAll("[data-close-payment-modal]").forEach((b) => b.addEventListener("click", closePaymentModal));
  document.getElementById("paymentModalBackdrop").addEventListener("click", (e) => {
    if (e.target.id === "paymentModalBackdrop") closePaymentModal();
  });
  document.querySelectorAll("[data-close-receipt-modal]").forEach((b) => b.addEventListener("click", () => closeModal("receiptModalBackdrop")));
  document.getElementById("receiptModalBackdrop").addEventListener("click", (e) => {
    if (e.target.id === "receiptModalBackdrop") closeModal("receiptModalBackdrop");
  });
  document.getElementById("receiptPrint").addEventListener("click", () => window.print());
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (document.getElementById("paymentModalBackdrop").classList.contains("is-open")) closePaymentModal();
    closeModal("receiptModalBackdrop");
  });

  document.getElementById("payOptions").addEventListener("change", (e) => {
    if (e.target.name !== "payOption") return;
    payState.option = e.target.value;
    renderPaymentChoices();
    renderPaymentQr();
  });
  document.getElementById("payMethods").addEventListener("change", (e) => {
    if (e.target.name !== "payMethod") return;
    payState.method = e.target.value;
    renderPaymentChoices();
    renderPaymentQr();
  });

  document.getElementById("lookupForm").addEventListener("submit", handleLookup);
  document.getElementById("lookupResult").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-lookup]");
    if (!btn || !lookupState.info) return;
    const action = btn.dataset.lookup;
    if (action === "pay") openPaymentModal(lookupState.info, lookupState.email);
    else if (action === "rebook") rebookFromLookup();
    else if (action === "receipt") showReceipt(lookupState.info.receipts[Number(btn.dataset.index)]);
  });
}
