/* =========================================================
   STAFF DASHBOARD
   This file is only ever sent to a signed-in member of staff on the
   hotel's own computer. It holds no data of its own: everything comes
   from /api/admin/..., where the SERVER checks the login, the CSRF
   token and the person's role on every request.

   Hiding a menu item below is only a convenience - the server is
   what actually refuses anything the role isn't allowed to do.
   ========================================================= */
(function () {
  "use strict";

  const bookingIndex = new Map();                       // dbId -> booking, for the cancel window
  const remember = (list) => list.forEach((b) => bookingIndex.set(b.dbId, b));
  const state = { me: null, csrf: "", methods: [], statuses: [], bookingTab: "future", forcedPassword: false };
  const $ = (id) => document.getElementById(id);

  /* ---------- tiny helpers ---------- */
  // Everything that came from the database or from people is escaped before it touches innerHTML.
  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
    ));
  }
  const peso = (n) => "\u20B1" + Math.round(Number(n) || 0).toLocaleString("en-PH");
  const fmtDate = (iso) => iso
    ? new Date(iso + "T00:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })
    : "\u2014";
  const fmtDateTime = (text) => (text ? esc(text.slice(0, 16)) : "\u2014");
  function todayISO() {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }
  const debounce = (fn, ms = 250) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

  function toast(message, type) {
    const el = document.createElement("div");
    el.className = "toast" + (type === "error" ? " toast-error" : "");
    el.textContent = message;
    $("toastStack").appendChild(el);
    setTimeout(() => { el.style.transition = "opacity .3s"; el.style.opacity = "0"; setTimeout(() => el.remove(), 300); },
      Math.max(3200, Math.min(9000, message.length * 60)));
  }

  /* ---------- talking to the server ---------- */
  async function api(method, path, body) {
    const options = { method, credentials: "same-origin", headers: {} };
    if (method !== "GET") {
      options.headers["Content-Type"] = "application/json";
      options.headers["X-CSRF-Token"] = state.csrf;
      options.body = JSON.stringify(body === undefined ? {} : body);
    }
    const response = await fetch("/api/admin" + path, options);
    let data = null;
    try { data = await response.json(); } catch (e) { /* no body */ }

    if (response.status === 401) {                       // session ended or never existed
      location.replace("/admin/login.html?expired=1");
      throw new Error("Signed out");
    }
    if (!response.ok) {
      const error = new Error((data && data.error) || "Something went wrong.");
      error.status = response.status;
      error.code = data && data.code;
      if (error.code === "password_change_required") showChangePassword(true);
      throw error;
    }
    return data;
  }

  async function run(action) {                           // run something and show any error as a toast
    try { return await action(); }
    catch (err) { if (err.message !== "Signed out") toast(err.message, "error"); return undefined; }
  }

  /* ---------- modals ---------- */
  const openModal = (id) => $(id).classList.add("is-open");
  const closeModal = (id) => $(id).classList.remove("is-open");

  /* ---------- badges ---------- */
  function stayBadge(b) {
    if (b.status === "cancelled") return "";               // the red "Cancelled" badge already says it
    if (b.awaitingPayment) return '<span class="badge badge-pending">Awaiting payment</span>';
    if (b.stay === "checked_in") return '<span class="badge badge-current">Checked in</span>';
    if (b.stay === "checked_out") return '<span class="badge badge-completed">Checked out</span>';
    if (b.status === "archived") return '<span class="badge badge-completed">No arrival recorded</span>';
    return b.status === "current"
      ? '<span class="badge badge-pending">Awaiting arrival</span>'
      : '<span class="badge badge-upcoming">Expected</span>';
  }
  function statusBadge(status) {
    const cls = { future: "status-future", current: "status-current", archived: "status-archived", cancelled: "status-cancelled" }[status];
    return `<span class="booking-status ${cls}">${esc(status.charAt(0).toUpperCase() + status.slice(1))}</span>`;
  }
  function payBadge(status) {
    const cls = { Paid: "badge-paid", Pending: "badge-pending", Partial: "badge-partial", Refunded: "badge-refunded" }[status];
    return cls ? `<span class="badge ${cls}">${esc(status)}</span>` : '<span class="muted">\u2014</span>';
  }
  function roleBadge(role, label) {
    return `<span class="badge ${role === "admin" ? "badge-admin" : "badge-front"}">${esc(label)}</span>`;
  }

  function stayActions(b) {
    const buttons = [];
    if (b.stay === "expected" && b.confirmed && b.status === "current" && b.checkOut > todayISO()) {
      buttons.push(`<button class="btn btn-small btn-forest" data-action="checkin" data-id="${b.dbId}" type="button">Check in</button>`);
    }
    if (b.stay === "checked_in") {
      buttons.push(`<button class="btn btn-small btn-ghost" data-action="checkout" data-id="${b.dbId}" type="button">Check out</button>`);
    }
    // a booking can be cancelled until the guest has arrived
    if ((b.status === "future" || b.status === "current") && b.stay === "expected") {
      buttons.push(`<button class="btn btn-small btn-danger" data-action="cancel" data-id="${b.dbId}" type="button">Cancel booking</button>`);
    }
    return buttons.join("");
  }

  /* =======================================================
     VIEWS
     ======================================================= */
  const views = {
    overview: { title: "Overview", load: loadOverview },
    bookings: { title: "Bookings", load: loadBookings },
    week: { title: "This Week's Guests", load: loadWeek },
    guests: { title: "Guests", load: loadGuests },
    customers: { title: "Customers", load: loadCustomers },
    history: { title: "Booking History", load: loadHistory },
    payments: { title: "Payments", load: loadPayments, needs: "payments" },
    rooms: { title: "Rooms", load: loadRooms, needs: "rooms" },
    staff: { title: "Staff & Security", load: loadStaff, needs: "staff" },
  };

  const allowed = (name) => !views[name].needs || state.me.permissions.includes(views[name].needs);

  function currentViewName() {
    const name = location.hash.replace("#", "");
    return views[name] && allowed(name) ? name : "overview";
  }

  async function showView() {
    if (state.forcedPassword) return;
    const name = currentViewName();
    document.querySelectorAll(".admin-view").forEach((v) => { v.hidden = v.id !== "view-" + name; });
    document.querySelectorAll("#adminNav a").forEach((a) => a.classList.toggle("active", a.dataset.view === name));
    $("viewTitle").textContent = views[name].title;
    await run(views[name].load);
  }

  /* ----- overview ----- */
  async function loadOverview() {
    const data = await api("GET", "/dashboard");
    remember([...data.checkinsToday, ...data.checkoutsToday, ...data.recent]);
    const t = data.totals;
    $("ovStats").innerHTML = [
      [t.rooms, "Total rooms"], [t.availableNow, "Available now"], [t.currentGuests, "Current guests"],
      [t.upcomingBookings, "Upcoming bookings"],
    ].map(([n, label]) => `<div class="stat-card"><span class="num">${esc(n)}</span><span class="label">${label}</span></div>`).join("");

    const entry = (b, actions) => `
      <div class="list-item">
        <span>${esc(b.customer.name)}<span class="sub">${esc(b.id)} \u00B7 Room ${esc(b.rooms.join(", "))}</span></span>
        <span class="btn-row">${stayBadge(b)}${actions}</span>
      </div>`;
    $("ovCheckins").innerHTML = data.checkinsToday.length
      ? data.checkinsToday.map((b) => entry(b, stayActions(b))).join("") : '<p class="list-empty">No check-ins today.</p>';
    $("ovCheckouts").innerHTML = data.checkoutsToday.length
      ? data.checkoutsToday.map((b) => entry(b, stayActions(b))).join("") : '<p class="list-empty">No check-outs today.</p>';
    $("ovRecent").innerHTML = data.recent.length
      ? data.recent.map((b) => `<div class="list-item"><span>${esc(b.id)} \u00B7 ${esc(b.customer.name)}<span class="sub">Booked ${fmtDate(b.bookedAt)} \u00B7 ${fmtDate(b.checkIn)} \u2192 ${fmtDate(b.checkOut)}</span></span><span>${peso(b.total)}</span></div>`).join("")
      : '<p class="list-empty">No bookings yet.</p>';

    const pct = t.rooms ? Math.round((t.occupied / t.rooms) * 100) : 0;
    $("ovOccupancyFill").style.width = pct + "%";
    $("ovOccupancyText").textContent = `Occupied: ${t.occupied} \u00B7 Available: ${t.availableNow} \u00B7 Out of service: ${t.outOfService} \u00B7 Total: ${t.rooms}`;
  }

  /* ----- bookings ----- */
  function bookingCard(b) {
    const cancelled = b.status === "cancelled"
      ? `<p class="cancel-note"><strong>Cancelled</strong> ${fmtDate(b.cancelledAt.slice(0, 10))} by ${esc(b.cancelledBy)}<br>Reason: ${esc(b.cancelReason)}</p>`
      : "";
    return `
      <article class="card booking-card${b.status === "cancelled" ? " is-cancelled" : ""}">
        <p class="booking-id">Booking #${esc(b.id)}</p>
        <div class="booking-row"><span>Customer</span><strong>${esc(b.customer.name)}</strong></div>
        <div class="booking-row"><span>Guests</span><strong>${esc(b.guests.map((g) => g.name).join(", "))}</strong></div>
        <div class="booking-row"><span>Rooms</span><strong>${esc(b.rooms.map((r) => "Room " + r).join(", "))}</strong></div>
        <div class="booking-row"><span>Check-in</span><strong>${fmtDate(b.checkIn)}</strong></div>
        <div class="booking-row"><span>Check-out</span><strong>${fmtDate(b.checkOut)}</strong></div>
        <div class="booking-row"><span>Booked on</span><strong>${fmtDate(b.bookedAt)}</strong></div>
        <div class="booking-row"><span>Total</span><strong>${peso(b.total)}</strong></div>
        ${b.status === "cancelled" ? "" : `<div class="booking-row"><span>Paid / Balance</span><strong>${peso(b.paid)} / ${peso(b.balance)}</strong></div>`}
        ${b.awaitingPayment ? `<p class="cancel-note"><strong>Not confirmed yet.</strong> The room is held until ${esc((b.holdExpiresAt || "").slice(11, 16))} for the guest to pay online; otherwise it is released automatically.</p>` : ""}
        <div class="badge-row">${statusBadge(b.status)}${stayBadge(b)}${b.paymentStatus !== "None" ? payBadge(b.paymentStatus) : ""}</div>
        ${cancelled}
        <div class="booking-actions">${stayActions(b)}</div>
      </article>`;
  }
  async function loadBookings() {
    const q = encodeURIComponent($("bookingSearch").value.trim());
    const list = await api("GET", `/bookings?status=${state.bookingTab}&q=${q}`);
    remember(list);
    $("bookingGrid").innerHTML = list.length
      ? list.map(bookingCard).join("") : `<div class="empty-state">No ${esc(state.bookingTab)} bookings found.</div>`;
  }

  /* ----- this week ----- */
  async function loadWeek() {
    const data = await api("GET", "/week-guests");
    $("weekSummary").innerHTML = `
      <div class="stat-pill"><span class="stat-num">${data.summary.guests}</span><span class="stat-label">Guests This Week</span></div>
      <div class="stat-pill"><span class="stat-num">${data.summary.current}</span><span class="stat-label">Current Guests</span></div>
      <div class="stat-pill"><span class="stat-num">${data.summary.upcoming}</span><span class="stat-label">Upcoming Check-ins</span></div>`;
    $("weekRows").innerHTML = data.rows.length ? data.rows.map((r) => `
      <tr><td>${esc(r.guest)}</td><td>${esc(r.bookingId)}</td><td>Room ${esc(r.room)}</td>
      <td>${fmtDate(r.checkIn)}</td><td>${fmtDate(r.checkOut)}</td>
      <td>${r.stay === "checked_in" ? '<span class="badge badge-current">Checked in</span>'
        : r.status === "current" ? '<span class="badge badge-pending">Awaiting arrival</span>'
        : '<span class="badge badge-upcoming">Upcoming</span>'}</td></tr>`).join("")
      : '<tr><td colspan="6" class="muted" style="text-align:center">No guests staying this week.</td></tr>';
  }

  /* ----- guests ----- */
  async function loadGuests() {
    const list = await api("GET", "/guests?q=" + encodeURIComponent($("guestSearch").value.trim()));
    $("guestRows").innerHTML = list.length ? list.map((g) => `
      <tr><td>G-${String(g.id).padStart(3, "0")}</td><td>${esc(g.name)}</td><td>${esc(g.contact) || "\u2014"}</td>
      <td>${esc(g.bookingId) || "\u2014"}</td><td>${g.room ? "Room " + esc(g.room) : "\u2014"}</td>
      <td>${g.checkIn ? fmtDate(g.checkIn) + " \u2192 " + fmtDate(g.checkOut) : "\u2014"}</td></tr>`).join("")
      : '<tr><td colspan="6" class="muted" style="text-align:center">No guests found.</td></tr>';
  }

  /* ----- customers ----- */
  let customerCache = [];
  async function loadCustomers() {
    customerCache = await api("GET", "/customers?q=" + encodeURIComponent($("customerSearch").value.trim()));
    $("customerRows").innerHTML = customerCache.length ? customerCache.map((c) => `
      <tr><td>C-${String(c.id).padStart(3, "0")}</td><td>${esc(c.name)}</td><td>${esc(c.email)}</td>
      <td>${esc(c.phone) || "\u2014"}</td><td>${c.bookingCount}</td>
      <td class="row-actions"><button data-action="edit-customer" data-id="${c.id}" type="button">Edit</button>
      <button data-action="customer-history" data-id="${c.id}" type="button">History</button></td></tr>`).join("")
      : '<tr><td colspan="6" class="muted" style="text-align:center">No customers found.</td></tr>';
  }
  function openCustomerModal(customer) {
    $("customerModalTitle").textContent = customer ? "Edit Customer" : "Add Customer";
    $("custId").value = customer ? customer.id : "";
    $("custName").value = customer ? customer.name : "";
    $("custEmail").value = customer ? customer.email : "";
    $("custPhone").value = customer ? customer.phone : "";
    openModal("customerModal");
  }

  /* ----- history ----- */
  async function loadHistory() {
    const status = $("historyStatus").value;
    const list = await api("GET", `/bookings?status=${status}&q=${encodeURIComponent($("historySearch").value.trim())}`);
    $("historyRows").innerHTML = list.length ? list.map((b) => `
      <tr><td>${esc(b.id)}</td><td>${esc(b.customer.name)}</td><td>${esc(b.rooms.join(", "))}</td>
      <td>${fmtDate(b.checkIn)}</td><td>${fmtDate(b.checkOut)}</td><td>${fmtDate(b.bookedAt)}</td>
      <td>${peso(b.total)}</td><td>${statusBadge(b.status)}${b.status === "cancelled" ? `<br><span class="muted small">${esc(b.cancelReason)} \u2014 ${esc(b.cancelledBy)}</span>` : ""}</td></tr>`).join("")
      : '<tr><td colspan="8" class="muted" style="text-align:center">No bookings found.</td></tr>';
  }

  /* ----- payments (administrators only) ----- */
  let paymentCache = [];
  async function loadPayments() {
    const data = await api("GET", "/payments");
    paymentCache = data.payments;
    state.methods = data.methods;
    state.statuses = data.statuses;
    $("paymentRows").innerHTML = paymentCache.length ? paymentCache.map((p) => `
      <tr><td>${esc(p.id)}</td><td>${esc(p.bookingId)}${p.bookingCancelled ? ' <span class="badge badge-off">booking cancelled</span>' : ""}</td><td>${esc(p.customer)}</td><td>${peso(p.amount)}</td>
      <td>${fmtDate(p.date)}</td><td>${esc(p.method)}${p.note ? `<br><span class="muted small">${esc(p.note)}</span>` : ""}</td><td>${payBadge(p.status)}</td>
      <td class="row-actions"><button data-action="edit-payment" data-id="${p.dbId}" type="button">Update</button></td></tr>`).join("")
      : '<tr><td colspan="8" class="muted" style="text-align:center">No payments recorded.</td></tr>';
  }
  function openPaymentModal(p) {
    $("payId").value = p.dbId;
    $("paymentModalInfo").textContent = `${p.id} \u00B7 ${p.bookingId} \u00B7 ${p.customer}`;
    $("payStatus").innerHTML = state.statuses.map((s) => `<option${s === p.status ? " selected" : ""}>${esc(s)}</option>`).join("");
    $("payMethod").innerHTML = state.methods.map((m) => `<option${m === p.method ? " selected" : ""}>${esc(m)}</option>`).join("");
    $("payAmount").value = p.amount;
    openModal("paymentModal");
  }

  /* ----- rooms (administrators only) ----- */
  let roomCache = [];
  async function loadRooms() {
    roomCache = await api("GET", "/rooms");
    $("roomRows").innerHTML = roomCache.map((r) => {
      const oos = r.outOfService;
      const status = r.inService
        ? '<span class="badge badge-front">In service</span>'
        : `<span class="badge badge-off">Out of service</span>${oos ? `<br><span class="muted small">${esc(oos.reason)} \u2014 ${esc(oos.by)}, ${fmtDateTime(oos.at)}</span>` : ""}`;
      const button = r.inService
        ? `<button class="btn btn-small btn-danger" data-action="room-out" data-id="${r.id}" type="button">Mark out of service</button>`
        : `<button class="btn btn-small btn-forest" data-action="room-in" data-id="${r.id}" type="button">Back in service</button>`;
      return `<tr><td>Room ${esc(r.number)}</td><td>${esc(r.type)}</td><td>${esc(r.floor) || "\u2014"}</td><td>${esc(r.maxGuests)}</td>
        <td>${status}</td><td class="row-actions">${button}</td></tr>`;
    }).join("");
  }
  function openRoomModal(r, goingOut) {
    if (!r) return;
    $("roomId").value = r.id;
    $("roomTarget").value = goingOut ? "out" : "in";
    $("roomModalTitle").textContent = goingOut ? `Take Room ${r.number} out of service?` : `Put Room ${r.number} back in service?`;
    $("roomInfo").textContent = `Room ${r.number} \u00B7 ${r.type}` + (r.floor ? ` \u00B7 ${r.floor}` : "");
    $("roomReasonLabel").textContent = goingOut ? "Reason for taking it out of service" : "Reason for putting it back (e.g. repairs finished)";
    $("roomReason").placeholder = goingOut ? "e.g. Broken air-conditioner, waiting for repair" : "e.g. Repair completed and room inspected";
    const warn = $("roomWarn");
    if (goingOut && r.activeBookings) {
      warn.textContent = `This room has ${r.activeBookings} current or upcoming booking(s). They are NOT cancelled, but the room will show as unavailable. Check Bookings and move or cancel them if needed.`;
      warn.hidden = false;
    } else {
      warn.hidden = true;
    }
    $("roomHint").textContent = goingOut
      ? "The room disappears from new reservations straight away. Your name, the time and this reason go in the Activity log."
      : "The room can be reserved again straight away. Your name, the time and this reason go in the Activity log.";
    $("roomSubmit").textContent = goingOut ? "Mark out of service" : "Back in service";
    $("roomSubmit").className = "btn " + (goingOut ? "btn-danger" : "btn-forest");
    $("roomReason").value = "";
    openModal("roomModal");
    $("roomReason").focus();
  }

  /* ----- staff & security (administrators only) ----- */
  let staffCache = [];
  async function loadStaff() {
    const [staff, audit] = await Promise.all([api("GET", "/staff"), api("GET", "/audit?limit=100")]);
    staffCache = staff;
    $("staffRows").innerHTML = staff.map((s) => {
      const you = s.username === state.me.username;
      return `<tr><td>${esc(s.username)}${you ? ' <span class="muted small">(you)</span>' : ""}</td><td>${esc(s.fullName)}</td>
        <td>${roleBadge(s.role, s.roleLabel)}</td>
        <td>${s.isActive ? '<span class="badge badge-paid">Active</span>' : '<span class="badge badge-off">Inactive</span>'}${s.mustChangePassword ? ' <span class="muted small">must change password</span>' : ""}</td>
        <td>${fmtDateTime(s.lastLogin)}</td>
        <td class="row-actions"><button data-action="edit-staff" data-id="${s.id}" type="button">Edit</button>
        ${you ? "" : `<button data-action="reset-staff" data-id="${s.id}" type="button">Reset password</button>`}</td></tr>`;
    }).join("");
    $("auditRows").innerHTML = audit.length ? audit.map((a) => `
      <tr><td>${fmtDateTime(a.at)}</td><td>${esc(a.username) || '<span class="muted">\u2014</span>'}</td><td>${esc(a.action)}</td>
      <td class="wrap">${esc(a.detail)}</td><td>${esc(a.ip)}</td></tr>`).join("")
      : '<tr><td colspan="5" class="muted" style="text-align:center">Nothing logged yet.</td></tr>';
  }

  /* ---------- cancel booking window ---------- */
  function openCancelModal(b) {
    if (!b) return;
    $("cancelId").value = b.dbId;
    $("cancelInfo").textContent = `${b.id} \u00B7 ${b.customer.name} \u00B7 Room ${b.rooms.join(", ")} \u00B7 ${fmtDate(b.checkIn)} \u2192 ${fmtDate(b.checkOut)} \u00B7 ${peso(b.total)}`;
    const warn = $("cancelWarn");
    if (b.paymentStatus === "Paid" || b.paymentStatus === "Partial") {
      warn.textContent = `A payment marked "${b.paymentStatus}" is on file. Cancelling does NOT refund it \u2014 ask an administrator to update it in Payments.`;
      warn.hidden = false;
    } else {
      warn.hidden = true;
    }
    $("cancelReason").value = "";
    openModal("cancelModal");
    $("cancelReason").focus();
  }

  /* ---------- password change (also used when it is forced) ---------- */
  function showChangePassword(forced) {
    state.forcedPassword = !!forced;
    $("changePwTitle").textContent = forced ? "Choose a new password" : "Change My Password";
    $("changePwHint").textContent = forced
      ? "For security you must choose your own password before you can continue. Use at least 10 characters."
      : "Use at least 10 characters. Don't reuse a password from another site.";
    $("changePwClose").hidden = !!forced;
    $("changePwForm").reset();
    openModal("changePwModal");
  }

  /* =======================================================
     EVENTS
     ======================================================= */
  function bind() {
    // modals: close buttons, click on the dark area, Esc (never for the forced password change)
    document.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => closeModal(b.dataset.close)));
    document.querySelectorAll(".modal-backdrop").forEach((m) => m.addEventListener("click", (e) => {
      if (e.target === m && !(m.id === "changePwModal" && state.forcedPassword)) closeModal(m.id);
    }));
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      document.querySelectorAll(".modal-backdrop.is-open").forEach((m) => {
        if (!(m.id === "changePwModal" && state.forcedPassword)) closeModal(m.id);
      });
    });

    window.addEventListener("hashchange", showView);
    $("refreshBtn").addEventListener("click", showView);

    $("logoutBtn").addEventListener("click", async () => {
      try { await api("POST", "/logout"); } catch (e) { /* signed out anyway */ }
      location.replace("/admin/login.html");
    });
    $("changePwBtn").addEventListener("click", () => showChangePassword(false));

    // search boxes
    $("bookingSearch").addEventListener("input", debounce(() => run(loadBookings)));
    $("guestSearch").addEventListener("input", debounce(() => run(loadGuests)));
    $("customerSearch").addEventListener("input", debounce(() => run(loadCustomers)));
    $("historySearch").addEventListener("input", debounce(() => run(loadHistory)));
    $("historyStatus").addEventListener("change", () => run(loadHistory));

    $("bookingTabs").addEventListener("click", (e) => {
      const tab = e.target.closest(".tab");
      if (!tab) return;
      document.querySelectorAll("#bookingTabs .tab").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      state.bookingTab = tab.dataset.tab;
      run(loadBookings);
    });

    $("addCustomerBtn").addEventListener("click", () => openCustomerModal(null));
    $("addStaffBtn").addEventListener("click", () => { $("staffForm").reset(); openModal("staffModal"); });

    // buttons inside tables / cards
    document.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-action]");
      if (!btn) return;
      const id = Number(btn.dataset.id);
      const action = btn.dataset.action;

      if (action === "checkin" || action === "checkout") {
        btn.disabled = true;
        run(async () => {
          const b = await api("POST", `/bookings/${id}/${action === "checkin" ? "check-in" : "check-out"}`);
          toast(`${b.id}: ${action === "checkin" ? "checked in" : "checked out"}.`);
        }).finally(showView);
      } else if (action === "cancel") {
        openCancelModal(bookingIndex.get(id));
      } else if (action === "room-out" || action === "room-in") {
        openRoomModal(roomCache.find((r) => r.id === id), action === "room-out");
      } else if (action === "edit-customer") {
        openCustomerModal(customerCache.find((c) => c.id === id));
      } else if (action === "customer-history") {
        const c = customerCache.find((x) => x.id === id);
        if (c) { $("historySearch").value = c.email; $("historyStatus").value = "all"; location.hash = "#history"; showView(); }
      } else if (action === "edit-payment") {
        openPaymentModal(paymentCache.find((p) => p.dbId === id));
      } else if (action === "edit-staff") {
        const s = staffCache.find((x) => x.id === id);
        $("editStaffId").value = s.id;
        $("editStaffName").value = s.fullName;
        $("editStaffRole").value = s.role;
        $("editStaffActive").checked = s.isActive;
        const you = s.username === state.me.username;
        $("editStaffRole").disabled = you;
        $("editStaffActive").disabled = you;
        $("staffEditInfo").textContent = you ? "You can't change your own role or deactivate your own account." : s.username;
        openModal("staffEditModal");
      } else if (action === "reset-staff") {
        const s = staffCache.find((x) => x.id === id);
        $("resetStaffId").value = s.id;
        $("resetPwInfo").textContent = `${s.fullName} (${s.username})`;
        $("resetPwForm").reset();
        openModal("resetPwModal");
      }
    });

    // forms
    $("cancelForm").addEventListener("submit", (e) => {
      e.preventDefault();
      const submit = $("cancelSubmit");
      submit.disabled = true;
      run(async () => {
        const b = await api("POST", `/bookings/${$("cancelId").value}/cancel`, { reason: $("cancelReason").value.trim() });
        closeModal("cancelModal");
        toast(`${b.id} cancelled. The room is available again.`);
        await showView();
      }).finally(() => { submit.disabled = false; });
    });

    $("roomForm").addEventListener("submit", (e) => {
      e.preventDefault();
      const submit = $("roomSubmit");
      submit.disabled = true;
      const goingOut = $("roomTarget").value === "out";
      run(async () => {
        const r = await api("POST", `/rooms/${$("roomId").value}/service`,
          { inService: !goingOut, reason: $("roomReason").value.trim() });
        closeModal("roomModal");
        toast(`Room ${r.number} is now ${goingOut ? "out of service" : "back in service"}.`);
        await loadRooms();
      }).finally(() => { submit.disabled = false; });
    });

    $("customerForm").addEventListener("submit", (e) => {
      e.preventDefault();
      const id = $("custId").value;
      const payload = { name: $("custName").value.trim(), email: $("custEmail").value.trim(), phone: $("custPhone").value.trim() };
      run(async () => {
        if (id) await api("PUT", `/customers/${id}`, payload); else await api("POST", "/customers", payload);
        closeModal("customerModal");
        toast(id ? "Customer updated." : "Customer added.");
        await loadCustomers();
      });
    });

    $("paymentForm").addEventListener("submit", (e) => {
      e.preventDefault();
      run(async () => {
        await api("PUT", `/payments/${$("payId").value}`, {
          status: $("payStatus").value, method: $("payMethod").value, amount: Number($("payAmount").value),
        });
        closeModal("paymentModal");
        toast("Payment updated.");
        await loadPayments();
      });
    });

    $("staffForm").addEventListener("submit", (e) => {
      e.preventDefault();
      run(async () => {
        await api("POST", "/staff", {
          username: $("staffUsername").value.trim(), fullName: $("staffFullName").value.trim(),
          role: $("staffRole").value, password: $("staffPassword").value,
        });
        closeModal("staffModal");
        toast("Account created. They must choose their own password at first sign-in.");
        await loadStaff();
      });
    });

    $("staffEditForm").addEventListener("submit", (e) => {
      e.preventDefault();
      run(async () => {
        await api("PUT", `/staff/${$("editStaffId").value}`, {
          fullName: $("editStaffName").value.trim(), role: $("editStaffRole").value, isActive: $("editStaffActive").checked,
        });
        closeModal("staffEditModal");
        toast("Account updated.");
        await loadStaff();
      });
    });

    $("resetPwForm").addEventListener("submit", (e) => {
      e.preventDefault();
      run(async () => {
        await api("POST", `/staff/${$("resetStaffId").value}/password`, { password: $("resetPassword").value });
        closeModal("resetPwModal");
        toast("Password reset. They will be asked to choose a new one.");
        await loadStaff();
      });
    });

    $("changePwForm").addEventListener("submit", (e) => {
      e.preventDefault();
      if ($("pwNew").value !== $("pwConfirm").value) { toast("The two new passwords don't match.", "error"); return; }
      run(async () => {
        const me = await api("POST", "/password", { current: $("pwCurrent").value, new: $("pwNew").value });
        state.me = me;
        state.csrf = me.csrf;
        state.forcedPassword = false;
        closeModal("changePwModal");
        toast("Password changed.");
        applyIdentity();
        showView();
      });
    });
  }

  /* ---------- start ---------- */
  function applyIdentity() {
    $("userName").textContent = state.me.fullName;
    $("userRole").textContent = state.me.roleLabel;
    document.querySelectorAll("#adminNav a[data-needs]").forEach((a) => {
      a.hidden = !state.me.permissions.includes(a.dataset.needs);       // convenience only; the server enforces it
    });
  }

  async function start() {
    bind();
    try {
      const response = await fetch("/api/admin/me", { credentials: "same-origin" });
      if (!response.ok) { location.replace("/admin/login.html"); return; }
      state.me = await response.json();
    } catch (e) {
      toast("Could not reach the server.", "error");
      return;
    }
    state.csrf = state.me.csrf;
    applyIdentity();
    if (state.me.mustChangePassword) { showChangePassword(true); return; }
    showView();
  }

  start();
})();
