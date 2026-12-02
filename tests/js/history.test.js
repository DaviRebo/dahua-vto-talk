// Node test for the ring history panel of the card.
// Run: node tests/js/history.test.js  (needs `npm i jsdom`)
const fs = require("fs");
const path = require("path");
const assert = require("assert");
const { JSDOM } = require("jsdom");

const CARD = path.join(__dirname, "../../custom_components/dahua_vto_talk/frontend/dahua-vto-talk-card.js");
const src = fs.readFileSync(CARD, "utf8");

(async () => {
  const dom = new JSDOM("<!doctype html><body></body>", { url: "https://ha.local/", pretendToBeVisual: true });
  const { window } = dom;
  global.window = window;
  for (const k of ["document", "customElements", "HTMLElement", "navigator"]) {
    Object.defineProperty(global, k, { value: window[k], configurable: true, writable: true });
  }
  window.eval(src.replace(/if \(typeof module[\s\S]*$/, ""));
  const tick = () => new Promise((r) => setTimeout(r, 10));
  const now = new Date();

  const hassWith = (history, signed) => ({
    language: "pl",
    states: {
      "sensor.vto_last_ring": {
        state: now.toISOString(), last_updated: String(history.length),
        attributes: { history },
      },
    },
    entities: {
      "sensor.vto_last_ring": { platform: "dahua_vto_talk", translation_key: "last_ring", device_id: "D1" },
    },
    devices: { D1: { config_entries: ["E1"] } },
    connection: { socket: { readyState: 1, send: () => {} }, subscribeMessage: async () => () => {} },
    callService: async () => {},
    callWS: async (m) => { if (m.type === "auth/sign_path") { signed.push(m.path); return { path: m.path + "?authSig=x" }; } },
  });

  // no sensor (older integration): no history chip
  {
    const card = window.document.createElement("dahua-vto-talk-card");
    card.setConfig({});
    window.document.body.appendChild(card);
    card.hass = { language: "pl", states: {}, entities: {}, connection: { socket: { readyState: 1, send: () => {} }, subscribeMessage: async () => () => {} }, callService: async () => {}, callWS: async () => {} };
    await tick();
    assert.strictEqual(card.shadowRoot.getElementById("histchip"), null);
  }

  // history: false hides it
  {
    const card = window.document.createElement("dahua-vto-talk-card");
    card.setConfig({ history: false });
    window.document.body.appendChild(card);
    card.hass = hassWith([], []);
    await tick();
    assert.strictEqual(card.shadowRoot.getElementById("histchip"), null);
  }

  // list with pictures (signed), outcomes in Polish, newest first, opens big picture
  {
    const signed = [];
    const rings = [
      { time: now.toISOString(), outcome: "courier", by: "phone", image: "/media/local/dahua_vto_talk/x/1.jpg" },
      { time: new Date(now - 86400000).toISOString(), outcome: "missed", image: null },
    ];
    const card = window.document.createElement("dahua-vto-talk-card");
    card.setConfig({});
    window.document.body.appendChild(card);
    card.hass = hassWith(rings, signed);
    await tick();
    const root = card.shadowRoot;
    assert(root.getElementById("hist").hidden);
    root.getElementById("histchip").click();
    await tick();
    assert(!root.getElementById("hist").hidden);
    const rows = [...root.querySelectorAll(".hrow")];
    assert.strictEqual(rows.length, 2);
    assert(rows[0].textContent.includes("dziś"), rows[0].textContent);
    assert(rows[0].textContent.includes("Wpuszczony kurier · z telefonu"), rows[0].textContent);
    assert(rows[1].textContent.includes("wczoraj"), rows[1].textContent);
    assert(rows[1].textContent.includes("Nikt nie odebrał"));
    assert.deepStrictEqual(signed, ["/media/local/dahua_vto_talk/x/1.jpg"]);
    assert(rows[0].querySelector(".hthumb").style.backgroundImage.includes("authSig"));
    rows[0].querySelector("[data-img]").click();
    await tick();
    assert(!root.getElementById("histbig").hidden);
    assert(root.querySelector("#histbig img").src.includes("authSig"));
    // a new ring arrives while open: list updates
    card.hass = hassWith([{ time: now.toISOString(), outcome: "answered", image: null }, ...rings], signed);
    await tick();
    assert.strictEqual(root.querySelectorAll(".hrow").length, 3);
    root.getElementById("histclose").click();
    assert(root.getElementById("hist").hidden);
  }

  // popup cards never show the chip (no room)
  {
    const card = window.document.createElement("dahua-vto-talk-card");
    card.setConfig({ popup: true, entry_id: "E1" });
    window.document.body.appendChild(card);
    card.hass = hassWith([], []);
    await tick();
    assert.strictEqual(card.shadowRoot.getElementById("histchip"), null);
  }
  console.log("history ok");
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
