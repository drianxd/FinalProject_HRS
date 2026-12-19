/* ---------- Toasts ---------- */
function showToast(message, type = "success") {
  const stack = document.getElementById("toastStack");
  if (!stack) return;
  const toast = document.createElement("div");
  toast.className = "toast" + (type === "error" ? " toast-error" : "");
  toast.textContent = message;
  stack.appendChild(toast);
  const visibleMs = Math.max(3200, Math.min(9000, message.length * 60));   // long messages stay longer
  setTimeout(() => {
    toast.style.transition = "opacity .3s ease";
    toast.style.opacity = "0";
    setTimeout(() => toast.remove(), 300);
  }, visibleMs);
}

/* ---------- Mobile nav ---------- */
function initMobileNav() {
  const toggle = document.getElementById("navToggle");
  const links = document.getElementById("navLinks");
  if (!toggle || !links) return;

  toggle.addEventListener("click", () => {
    const isOpen = links.classList.toggle("is-open");
    toggle.setAttribute("aria-expanded", String(isOpen));
  });

  links.querySelectorAll(".nav-link").forEach((link) => {
    link.addEventListener("click", () => {
      links.classList.remove("is-open");
      toggle.setAttribute("aria-expanded", "false");
    });
  });
}

/* ---------- Scroll-spy active nav link ---------- */
function initScrollSpy() {
  const sections = document.querySelectorAll("main > section[id], .intro[id]");
  const navLinks = document.querySelectorAll(".nav-link");

  const observer = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        const id = entry.target.getAttribute("id");
        navLinks.forEach((link) => {
          link.classList.toggle("active", link.getAttribute("href") === `#${id}`);
        });
      });
    },
    { rootMargin: "-45% 0px -50% 0px" }
  );

  sections.forEach((s) => observer.observe(s));
}

/* ---------- Hero slideshow ---------- */
function initSlideshow() {
  const slidesEl = document.getElementById("slides");
  if (!slidesEl) return;
  const slides = Array.from(slidesEl.querySelectorAll(".slide"));
  const dotsWrap = document.getElementById("slideDots");
  const prevBtn = document.getElementById("slidePrev");
  const nextBtn = document.getElementById("slideNext");
  let current = 0;
  let timer;

  dotsWrap.innerHTML = slides.map((_, i) => `<button class="slide-dot${i === 0 ? " is-active" : ""}" data-index="${i}" aria-label="Go to slide ${i + 1}"></button>`).join("");
  const dots = Array.from(dotsWrap.querySelectorAll(".slide-dot"));

  function goTo(index) {
    slides[current].classList.remove("is-active");
    dots[current].classList.remove("is-active");
    current = (index + slides.length) % slides.length;
    slides[current].classList.add("is-active");
    dots[current].classList.add("is-active");
  }

  function next() { goTo(current + 1); }
  function prev() { goTo(current - 1); }

  function startTimer() { timer = setInterval(next, 5500); }
  function stopTimer() { clearInterval(timer); }

  nextBtn.addEventListener("click", () => { next(); stopTimer(); startTimer(); });
  prevBtn.addEventListener("click", () => { prev(); stopTimer(); startTimer(); });
  dots.forEach((dot) => dot.addEventListener("click", () => { goTo(Number(dot.dataset.index)); stopTimer(); startTimer(); }));

  const slideshowEl = document.getElementById("slideshow");
  slideshowEl.addEventListener("mouseenter", stopTimer);
  slideshowEl.addEventListener("mouseleave", startTimer);

  startTimer();
}

/* ---------- Modals ---------- */
function openModal(backdropId) { document.getElementById(backdropId).classList.add("is-open"); }
function closeModal(backdropId) { document.getElementById(backdropId).classList.remove("is-open"); }

function initModals() {
  document.querySelectorAll("[data-close-modal]").forEach((btn) => btn.addEventListener("click", () => closeModal("modalBackdrop")));
  document.querySelectorAll("[data-close-booking-modal]").forEach((btn) => btn.addEventListener("click", () => closeModal("bookingModalBackdrop")));

  [["modalBackdrop"], ["bookingModalBackdrop"]].forEach(([id]) => {
    document.getElementById(id).addEventListener("click", (e) => {
      if (e.target.id === id) closeModal(id);
    });
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeModal("modalBackdrop");
      closeModal("bookingModalBackdrop");
    }
  });
}

/* ---------- Local-date helper (toISOString() would use UTC and can be a day off) ---------- */
function toLocalISO(date) {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

/* ---------- Room view / book buttons (work anywhere on the page) ---------- */
function initRoomActionDelegation() {
  document.addEventListener("click", async (e) => {
    const viewBtn = e.target.closest(".btn-view-room");
    if (viewBtn) {
      const roomId = viewBtn.dataset.roomId;
      document.getElementById("roomDetailContent").innerHTML = await getRoomDetailHTML(roomId);
      openModal("modalBackdrop");
      return;
    }

    const bookBtn = e.target.closest(".btn-book-room");
    if (bookBtn) {
      if (bookBtn.hasAttribute("disabled")) return;
      openBookingModal(Number(bookBtn.dataset.roomId));
      return;
    }
  });
}

function addDaysISO(iso, days) {
  const d = new Date(iso + "T00:00:00");
  d.setDate(d.getDate() + days);
  return toLocalISO(d);
}

/* ---------- Booking modal ---------- */
// prefill (optional): { name, email, checkIn, nights } - used by "book again" in My Booking
function openBookingModal(roomId, prefill) {
  const room = mockRooms.find((r) => r.id === roomId);
  document.getElementById("bookRoomId").value = roomId;

  const summary = document.getElementById("bookRoomSummary");
  const guestsInput = document.getElementById("bookGuests");
  if (room) {
    summary.textContent = `Room ${room.number} \u00B7 ${roomTypeOf(room).name} \u00B7 ${formatPHP(room.basePrice)} / night \u00B7 up to ${room.maxGuests} guest${room.maxGuests > 1 ? "s" : ""}`;
    guestsInput.max = room.maxGuests;
  }

  // carry over the dates and guest count already chosen in the availability search
  const searchIn = document.getElementById("checkIn").value;
  const searchOut = document.getElementById("checkOut").value;
  const searchGuests = Number(document.getElementById("guestCount").value);
  if (searchIn) document.getElementById("bookCheckIn").value = searchIn;
  if (searchOut) document.getElementById("bookCheckOut").value = searchOut;
  if (searchGuests) guestsInput.value = room ? Math.min(searchGuests, room.maxGuests) : searchGuests;

  if (prefill) {
    if (prefill.name) document.getElementById("bookName").value = prefill.name;
    if (prefill.email) document.getElementById("bookEmail").value = prefill.email;
    if (prefill.checkIn) {
      document.getElementById("bookCheckIn").value = prefill.checkIn;
      document.getElementById("bookCheckOut").value = addDaysISO(prefill.checkIn, Math.max(1, Math.min(prefill.nights || 1, policies.maxNights)));
    }
  }

  // the rule: at most `policies.maxNights` nights per booking
  const ciValue = document.getElementById("bookCheckIn").value;
  const coInput = document.getElementById("bookCheckOut");
  if (ciValue && coInput.value && coInput.value > addDaysISO(ciValue, policies.maxNights)) {
    coInput.value = addDaysISO(ciValue, policies.maxNights);
    showToast(`A single booking can be at most ${policies.maxNights} nights, so check-out was set to ${coInput.value}. For a longer stay, book again from that date.`);
  }
  syncStayLimits();
  document.getElementById("bookRules").textContent =
    `Up to ${policies.maxNights} nights per booking. Your room is held for ${policies.holdMinutes} minutes and is confirmed once you pay on the next step.`;

  updateBookingEstimate();
  closeModal("modalBackdrop");
  openModal("bookingModalBackdrop");
}

// keep the check-out picker inside the allowed stay length
function syncStayLimits() {
  const ci = document.getElementById("bookCheckIn").value;
  const co = document.getElementById("bookCheckOut");
  if (!ci) return;
  co.min = addDaysISO(ci, 1);
  co.max = addDaysISO(ci, policies.maxNights);
}

function updateBookingEstimate() {
  const el = document.getElementById("bookEstimate");
  const room = mockRooms.find((r) => r.id === Number(document.getElementById("bookRoomId").value));
  const checkIn = document.getElementById("bookCheckIn").value;
  const checkOut = document.getElementById("bookCheckOut").value;

  if (!room || !checkIn || !checkOut || new Date(checkOut) <= new Date(checkIn)) {
    el.textContent = "";
    return;
  }
  const nights = Math.round((new Date(checkOut) - new Date(checkIn)) / 86400000);
  if (nights > policies.maxNights) {
    el.textContent = `Maximum stay is ${policies.maxNights} nights per booking. For a longer stay, book again from your check-out date.`;
    return;
  }
  el.textContent = `${nights} night${nights > 1 ? "s" : ""} \u00D7 ${formatPHP(room.basePrice)} = ${formatPHP(nights * room.basePrice)}`;
}

/* ---------- Booking form ---------- */
function initBookingForm() {
  const form = document.getElementById("bookingForm");
  if (!form) return;

  document.getElementById("bookCheckIn").addEventListener("change", () => {
    // moving check-in moves check-out along, so the stay stays valid
    const ci = document.getElementById("bookCheckIn").value;
    const co = document.getElementById("bookCheckOut");
    if (ci && (!co.value || co.value <= ci)) co.value = addDaysISO(ci, 1);
    syncStayLimits();
    if (ci && co.value > addDaysISO(ci, policies.maxNights)) co.value = addDaysISO(ci, policies.maxNights);
    updateBookingEstimate();
  });
  document.getElementById("bookCheckOut").addEventListener("change", updateBookingEstimate);

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const roomId = Number(document.getElementById("bookRoomId").value);
    const name = document.getElementById("bookName").value.trim();
    const email = document.getElementById("bookEmail").value.trim();
    const checkIn = document.getElementById("bookCheckIn").value;
    const checkOut = document.getElementById("bookCheckOut").value;
    const guests = Number(document.getElementById("bookGuests").value);

    if (!name || !email || !checkIn || !checkOut) {
      showToast("Please fill in every field before confirming.", "error");
      return;
    }
    if (new Date(checkOut) <= new Date(checkIn)) {
      showToast("Check-out must be after check-in.", "error");
      return;
    }
    if (checkIn < toLocalISO(new Date())) {
      showToast("Check-in cannot be in the past.", "error");
      return;
    }
    if (Math.round((new Date(checkOut) - new Date(checkIn)) / 86400000) > policies.maxNights) {
      showToast(`A single booking can be at most ${policies.maxNights} nights. For a longer stay, book again from your check-out date.`, "error");
      return;
    }
    if (!Number.isInteger(guests) || guests < 1) {
      showToast("Please enter a valid number of guests.", "error");
      return;
    }

    // Offline demo mode: never pretend a reservation was made
    if (!backendOnline) {
      showToast("Reservations are unavailable right now. Please try again shortly or contact the lodge.", "error");
      return;
    }

    const submitBtn = form.querySelector('button[type="submit"]');
    submitBtn.disabled = true;
    submitBtn.textContent = "Holding your room\u2026";
    try {
      const booking = await apiPost("/api/bookings", { roomId, name, email, checkIn, checkOut, guests });
      closeModal("bookingModalBackdrop");
      form.reset();
      setDefaultDates();
      await refreshAll();
      rerunAvailabilitySearch();
      openPaymentModal(booking, email);          // the reservation is confirmed once it is paid (see payment.js)
    } catch (err) {
      showToast(err.message, "error");
      if (err.status === 409) await refreshAll();   // someone else may have taken the room
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = "Continue to Payment";
    }
  });
}

/* ---------- Availability search ---------- */
function rerunAvailabilitySearch() {
  const results = document.getElementById("availabilityResults");
  if (results && results.innerHTML.trim()) document.getElementById("availabilityForm").requestSubmit();
}

function initAvailabilityForm() {
  const form = document.getElementById("availabilityForm");
  const resultsEl = document.getElementById("availabilityResults");
  if (!form) return;

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const checkIn = document.getElementById("checkIn").value;
    const checkOut = document.getElementById("checkOut").value;
    const guestCount = Number(document.getElementById("guestCount").value);
    const roomCount = Number(document.getElementById("roomCount").value);

    if (!checkIn || !checkOut) {
      showToast("Please choose both a check-in and a check-out date.", "error");
      return;
    }
    if (new Date(checkOut) <= new Date(checkIn)) {
      showToast("Check-out must be after check-in.", "error");
      return;
    }

    let rooms;
    let nights = null;
    if (backendOnline) {
      try {
        const data = await apiGet(`/api/availability?check_in=${checkIn}&check_out=${checkOut}&guests=${guestCount}`);
        rooms = data.rooms.map(enrichRoom);
        nights = data.nights;
      } catch (err) {
        showToast(err.message, "error");
        return;
      }
    } else {
      rooms = (await getRooms()).filter((r) => r.maxGuests >= guestCount);
    }

    // available first, then fully booked, then unavailable
    const rank = { available: 0, booked: 1, unavailable: 2 };
    rooms = [...rooms].sort((a, b) => rank[a.status] - rank[b.status]);
    const available = rooms.filter((r) => r.status === "available");

    const nightsText = nights ? ` for ${nights} night${nights > 1 ? "s" : ""}` : "";
    const longStay = nights && nights > policies.maxNights
      ? `<p class="availability-note">A single booking can be at most ${policies.maxNights} nights. For a longer stay, book up to ${policies.maxNights} nights, then book again from your check-out date.</p>`
      : "";
    const shortage = available.length < roomCount
      ? `<p class="availability-note">You asked for ${roomCount} rooms, but only ${available.length} ${available.length === 1 ? "is" : "are"} free for these dates.</p>`
      : "";

    resultsEl.innerHTML = `
      <p class="availability-summary"><strong>${available.length}</strong> of ${rooms.length} suitable rooms available for ${guestCount} guest${guestCount > 1 ? "s" : ""}${nightsText}.</p>
      ${shortage}
      ${longStay}
      <div class="room-grid">${rooms.length ? rooms.map(roomCardHTML).join("") : `<div class="empty-state">No rooms fit that guest count yet.</div>`}</div>
    `;
    showToast("Availability updated.");
  });
}

/* ---------- Room filter chips ---------- */
function initRoomFilters() {
  const bar = document.getElementById("roomFilterBar");
  if (!bar) return;
  bar.addEventListener("click", (e) => {
    const chip = e.target.closest(".filter-chip");
    if (!chip) return;
    bar.querySelectorAll(".filter-chip").forEach((c) => c.classList.remove("active"));
    chip.classList.add("active");
    renderRooms(chip.dataset.filter);
  });
}

/* ---------- Rooms mini slideshow ---------- */
function initRoomSlideshow() {
  const box = document.getElementById("roomSlideshow");
  if (!box) return;
  document.getElementById("roomPrev").addEventListener("click", () => stepRoomSlide(-1));
  document.getElementById("roomNext").addEventListener("click", () => stepRoomSlide(1));
  document.getElementById("roomDots").addEventListener("click", (e) => {
    const dot = e.target.closest(".slide-dot");
    if (dot) goToRoomSlide(Number(dot.dataset.index));
  });
  box.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft") stepRoomSlide(-1);
    if (e.key === "ArrowRight") stepRoomSlide(1);
  });
  let startX = null;                                   // swipe on phones and tablets
  box.addEventListener("touchstart", (e) => { startX = e.touches[0].clientX; }, { passive: true });
  box.addEventListener("touchend", (e) => {
    if (startX === null) return;
    const dx = e.changedTouches[0].clientX - startX;
    startX = null;
    if (Math.abs(dx) > 50) stepRoomSlide(dx < 0 ? 1 : -1);
  });
}

/* ---------- Recommendation form ---------- */
function initRecommendForm() {
  const form = document.getElementById("recommendForm");
  if (form) form.addEventListener("submit", handleRecommendSubmit);
}

/* ---------- Default date inputs ---------- */
function setDefaultDates() {
  const today = new Date();
  const inThree = new Date(); inThree.setDate(today.getDate() + 3);
  const inSix = new Date(); inSix.setDate(today.getDate() + 6);

  const ci = document.getElementById("checkIn");
  const co = document.getElementById("checkOut");
  if (ci) { ci.value = toLocalISO(inThree); ci.min = toLocalISO(today); }
  if (co) { co.value = toLocalISO(inSix); co.min = toLocalISO(inThree); }

  const bci = document.getElementById("bookCheckIn");
  const bco = document.getElementById("bookCheckOut");
  if (bci) { bci.value = toLocalISO(inThree); bci.min = toLocalISO(today); }
  if (bco) { bco.value = toLocalISO(inSix); bco.min = toLocalISO(today); }
  if (bci && bco) syncStayLimits();
}

/* ---------- Loading + rendering everything ---------- */
function currentRoomFilter() {
  const chip = document.querySelector("#roomFilterBar .filter-chip.active");
  return chip ? chip.dataset.filter : "all";
}
function renderAll() {
  renderRooms(currentRoomFilter());
  renderFacilities();
  renderFacilityLookup();
  renderRecommendationChecks();
}

// Fetch the latest data (or keep the sample data if offline) and redraw the page
async function refreshAll() {
  await loadAllData();
  renderAll();
}

/* ---------- Init ---------- */
document.addEventListener("DOMContentLoaded", async () => {
  initMobileNav();
  initScrollSpy();
  initSlideshow();
  initModals();
  initRoomActionDelegation();
  initBookingForm();
  initAvailabilityForm();
  initRoomFilters();
  initRoomSlideshow();
  initRecommendForm();
  initPaymentUI();
  setDefaultDates();

  await refreshAll();
  if (!backendOnline) {
    showToast("We could not reach the reservation system, so you are seeing sample information and reservations are unavailable right now.", "error");
  }
});
