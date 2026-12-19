/* Staff sign-in page. The server decides everything; this only sends the form. */
(function () {
  "use strict";

  const form = document.getElementById("loginForm");
  const errorBox = document.getElementById("loginError");
  const button = document.getElementById("loginBtn");

  function showError(message) {
    errorBox.textContent = message;
    errorBox.hidden = false;
  }

  if (new URLSearchParams(location.search).get("expired")) {
    showError("You were signed out. Please sign in again.");
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    errorBox.hidden = true;
    button.disabled = true;
    button.textContent = "Signing in\u2026";

    try {
      const response = await fetch("/api/admin/login", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: document.getElementById("username").value,
          password: document.getElementById("password").value,
        }),
      });
      let data = null;
      try { data = await response.json(); } catch (e) { /* ignore */ }

      if (response.ok) {
        location.replace("/admin/");
        return;
      }
      showError((data && data.error) || "Could not sign in.");
      document.getElementById("password").value = "";
    } catch (e) {
      showError("Could not reach the server. Is it running?");
    } finally {
      button.disabled = false;
      button.textContent = "Sign in";
    }
  });
})();
