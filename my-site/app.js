// Demo: a demand spike appears; the schedule rebalances. Names and numbers are illustrative.
(function () {
  const root = document.getElementById("demo-board");
  if (!root) return;
  const hours = ["2 pm", "3 pm", "4 pm", "5 pm", "6 pm", "7 pm", "8 pm", "9 pm"];
  const label = { fd: "Desk", hk: "Rooms", fb: "Dining" };
  const staff = [
    { name: "Amara", role: "Front desk", plan: ["fd","fd","fd","fd","fd","fd","fd","fd"] },
    { name: "Jonas", role: "Front desk", plan: ["fd","fd","fd","fd","fd","fd","",""] },
    { name: "Priya", role: "Housekeeping", plan: ["hk","hk","hk","hk","hk","","",""] },
    { name: "Mateo", role: "Housekeeping", plan: ["hk","hk","hk","hk","","","",""] },
    { name: "Lena", role: "Concierge", plan: ["","fd","fd","fd","fd","fd","fd",""] },
    { name: "Tomas", role: "Restaurant", plan: ["","","","fb","fb","fb","fb","fb"] },
  ];
  const need = { 1: 4, 2: 4 };
  const grid = root.querySelector(".rgrid");
  const btn = document.getElementById("run");
  const log = root.querySelector(".rlog");
  let state, moved, done;

  const el = (cls, text) => { const d = document.createElement("div"); d.className = cls; if (text) d.textContent = text; return d; };
  const desk = h => state.filter(s => s.plan[h] === "fd").length;

  function render() {
    grid.replaceChildren();
    grid.append(el("rh rwho", "Team"), ...hours.map(h => el("rh", h)));
    state.forEach((s, i) => {
      const w = el("rwho");
      const n = document.createElement("b"); n.textContent = s.name;
      const r = document.createElement("small"); r.textContent = s.role;
      w.append(n, r);
      grid.append(w);
      s.plan.forEach((p, h) => {
        const c = el("rcell");
        if (p) c.append(el("rchip rchip--" + p + (moved.has(i + "-" + h) ? " is-moved" : ""), label[p]));
        grid.append(c);
      });
    });
    [1, 2].forEach(h => {
      const m = root.querySelector("[data-cov='" + h + "']");
      const have = desk(h);
      m.querySelector("b").textContent = have + " of " + need[h];
      const bar = m.querySelector("i");
      bar.style.setProperty("--k", Math.min(1, have / need[h]));
      bar.classList.toggle("is-low", have < need[h]);
    });
    const ok = desk(1) >= need[1] && desk(2) >= need[2];
    const t = root.querySelector("[data-cov='total']");
    t.querySelector("b").textContent = ok ? "Covered" : "One short";
    t.querySelector("i").style.setProperty("--k", ok ? 1 : 0.75);
    t.querySelector("i").classList.toggle("is-low", !ok);
    btn.firstChild.textContent = done ? "Reset the day" : "Rebalance the day";
  }
  function reset() {
    state = staff.map(s => ({ ...s, plan: s.plan.slice() }));
    moved = new Set(); done = false; render();
    log.textContent = "A group of 140 guests arrives at 3 pm. The desk has 3 people and needs 4.";
  }
  function rebalance() {
    [1, 2].forEach(h => { state[3].plan[h] = "fd"; moved.add("3-" + h); });
    done = true; render();
    log.textContent = "Mateo moves to the desk from 3 to 5 pm. His rooms are already ready, so no arrival waits.";
  }
  btn.addEventListener("click", () => (done ? reset() : rebalance()));
  reset();
})();
