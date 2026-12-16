// The way back from Sign in with the relay (ORCH-3867). The server set no cookie and asked nothing yet: this page
// takes code and state out of the address, sends them with this tab's verifier (login.js kept it in sessionStorage:
// per tab and per origin, so another port never has it and two tabs never mix) to POST /signin/relay/finish, keeps
// the page key from the answer and goes to the start page. A refusal shows its one line with "Try again".
// Pinned by its sha256 in the page's CSP (relaylogin._back_script): change it and the pin follows by itself.
(function () {
  var query = location.search || "";
  try { history.replaceState(null, "", location.pathname); } catch (e) { /* the address keeps them: no-referrer */ }
  var verifier = "";
  try {
    verifier = sessionStorage.getItem("orch_relay_verifier") || "";
    sessionStorage.removeItem("orch_relay_verifier");
  } catch (e) { verifier = ""; }
  function fail(line) {
    var card = document.getElementById("relay-card");
    if (!card) return;
    var p = document.createElement("p"), a = document.createElement("a");
    p.className = "door-error"; p.setAttribute("role", "alert");
    p.textContent = line || "This sign-in did not finish. Sign in again.";
    a.className = "btn primary"; a.href = "/"; a.textContent = "Try again";
    card.replaceChildren(p, a);
  }
  fetch("/signin/relay/finish", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query: query, verifier: verifier }),
  }).then(function (r) {
    if (!r.ok) return r.text().then(function (t) { fail(String(t || "").split("\n")[0].slice(0, 300)); });
    return r.json().then(function (j) {
      if (!j || typeof j.secret !== "string" || !j.secret) return fail("");
      try { localStorage.setItem("orch_page_secret", j.secret); sessionStorage.removeItem("orch_page_secret"); } catch (e) { /* no storage: view only */ }
      location.replace("/");
    });
  }).catch(function () { fail("The dashboard could not be reached. Try again."); });
})();
