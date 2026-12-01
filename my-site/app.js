// Interactive scheduling demo: a demand spike appears, the "AI" reallocates staff.
(function () {
  const root = document.getElementById("demo");
  if (!root) return;

  const hours = ["2 pm", "3 pm", "4 pm", "5 pm", "6 pm", "7 pm", "8 pm", "9 pm"];
  const staff = [
    { name: "Amara", role: "Front desk", plan: ["fd","fd","fd","fd","fd","fd","fd","fd"] },
    { name: "Jonas", role: "Front desk", plan: ["fd","fd","fd","fd","fd","fd","","" ] },
    { name: "Priya", role: "Housekeeping", plan: ["hk","hk","hk","hk","hk","","",""] },
    { name: "Mateo", role: "Housekeeping", plan: ["hk","hk","hk","hk","","","",""] },
    { name: "Lena", role: "Concierge", plan: ["","fd","fd","fd","fd","fd","fd",""] },
    { name: "Tomas", role: "Restaurant", plan: ["","","","fb","fb","fb","fb","fb"] },
  ];
  const label = { fd: "Desk", hk: "Rooms", fb: "Dining" };
  const need = { 1: 4, 2: 4 }; // hour index -> desk staff needed during the spike (3 pm, 4 pm)

  let state, moved, done;

  function reset() {
    state = staff.map(s => ({ ...s, plan: s.plan.slice() }));
    moved = new Set();
    done = false;
    render();
    setLog("A group of <b>140 guests</b> is arriving at 3 pm. The current plan has 3 people on the desk.");
  }

  function deskCount(h) { return state.filter(s => s.plan[h] === "fd").length; }

  function render() {
    const g = root.querySelector(".grid");
    g.innerHTML = "";
    g.appendChild(div("h who", "Team"));
    hours.forEach(h => g.appendChild(div("h", h)));
    state.forEach((s, i) => {
      const w = div("who");
      w.innerHTML = `${s.name}<small>${s.role}</small>`;
      g.appendChild(w);
      s.plan.forEach((p, h) => {
        const c = div("cell");
        if (p) {
          const chip = div("chip " + p + (moved.has(i + "-" + h) ? " moved" : ""), label[p]);
          c.appendChild(chip);
        }
        g.appendChild(c);
      });
    });
    [1, 2].forEach(h => {
      const el = root.querySelector("[data-cov='" + h + "']");
      const have = deskCount(h), want = need[h];
      el.querySelector("b").textContent = have + " of " + want;
      const bar = el.querySelector("i");
      bar.style.width = Math.min(100, (have / want) * 100) + "%";
      bar.classList.toggle("low", have < want);
    });
    const ok = deskCount(1) >= need[1] && deskCount(2) >= need[2];
    root.querySelector("[data-cov='total']").querySelector("b").textContent = ok ? "Covered" : "Short 1";
    root.querySelector("[data-cov='total']").querySelector("i").style.width = ok ? "100%" : "75%";
    root.querySelector("[data-cov='total']").querySelector("i").classList.toggle("low", !ok);
    root.querySelector("#run").textContent = done ? "Reset" : "Let the AI rebalance";
  }

  function rebalance() {
    // Take Mateo (housekeeping, rooms already ahead of schedule) onto the desk for 3 and 4 pm.
    const m = 3;
    [1, 2].forEach(h => { state[m].plan[h] = "fd"; moved.add(m + "-" + h); });
    done = true;
    render();
    setLog("<b>Moved Mateo to the desk, 3 to 5 pm.</b> Rooms are 92% turned over, so no arrivals wait for a clean room. Overtime cost: none.");
  }

  function setLog(html) { root.querySelector(".log").innerHTML = html; }
  function div(cls, text) { const d = document.createElement("div"); d.className = cls; if (text) d.textContent = text; return d; }

  root.querySelector("#run").addEventListener("click", () => (done ? reset() : rebalance()));
  reset();
})();

// Contact form (front-end only)
const form = document.getElementById("contact-form");
if (form) {
  form.addEventListener("submit", e => {
    e.preventDefault();
    const name = form.elements["name"].value.trim().split(" ")[0] || "there";
    document.getElementById("form-note").textContent = "Thanks, " + name + ". We'll reply within one working day.";
    form.reset();
  });
}
