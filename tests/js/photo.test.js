// Node test for the "Picture" button and the pictures taken during a ring.
// Run: node tests/js/photo.test.js  (needs `npm i jsdom`)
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
  const calls = [];
  let fail = null;
  const hassWith = (history) => ({
    language: "pl",
    states: {
      "sensor.vto_last_ring": { state: now.toISOString(), last_updated: String(history.length), attributes: { history } },
    },
    entities: {
      "sensor.vto_last_ring": { platform: "dahua_vto_talk", translation_key: "last_ring", device_id: "D1" },
    },
    devices: { D1: { config_entries: ["E1"] } },
    connection: { socket: { readyState: 1, send: () => {} }, subscribeMessage: async () => () => {} },
    callService: async (d, s, data) => { calls.push([d, s, data]); if (fail) throw new Error(fail); },
    callWS: async (m) => (m.type === "auth/sign_path" ? { path: m.path + "?authSig=x" } : undefined),
  });
  const ring = (state) => window.dispatchEvent(new window.CustomEvent("dahua-vto-call", {
    detail: { entry_id: "E1", state, since: new Date().toISOString() },
  }));

  // the button shows only while it rings or during a call, and saves a picture
  {
    const card = window.document.createElement("dahua-vto-talk-card");
    card.setConfig({ entry_id: "E1" });
    window.document.body.appendChild(card);
    card.hass = hassWith([]);
    await tick();
    const root = card.shadowRoot;
    const photo = root.getElementById("photo");
    assert(photo, "photo button exists");
    assert.strictEqual(photo.hidden, true, "idle card: no photo button");
    ring("ringing");
    assert.strictEqual(photo.hidden, false, "ringing: photo button");
    assert(root.getElementById("photolb").textContent === "Zdjęcie");
    photo.click();
    await tick();
    assert.deepStrictEqual(calls.at(-1), ["dahua_vto_talk", "snapshot", { by: "card", config_entry_id: "E1" }]);
    assert.strictEqual(root.getElementById("photolb").textContent, "Zapisane");
    fail = "no picture";
    photo.click();
    await tick();
    fail = null;
    assert(root.getElementById("stxt").textContent.includes("no picture") || card._error.includes("no picture"), card._error);
    ring("idle");
    assert.strictEqual(photo.hidden, true, "after the ring: hidden again");
  }

  // snapshot_button: false hides it
  {
    const card = window.document.createElement("dahua-vto-talk-card");
    card.setConfig({ snapshot_button: false });
    window.document.body.appendChild(card);
    card.hass = hassWith([]);
    await tick();
    assert.strictEqual(card.shadowRoot.getElementById("photo"), null);
  }

  // the history shows the pictures taken during a ring
  {
    const rings = [{
      time: now.toISOString(), outcome: "answered", image: "/media/local/dahua_vto_talk/x/1.jpg",
      photos: ["/media/local/dahua_vto_talk/x/2-photo.jpg", "/media/local/dahua_vto_talk/x/3-photo.jpg"],
    }, { time: now.toISOString(), outcome: "missed", image: null }];
    const card = window.document.createElement("dahua-vto-talk-card");
    card.setConfig({});
    window.document.body.appendChild(card);
    card.hass = hassWith(rings);
    await tick();
    const root = card.shadowRoot;
    root.getElementById("histchip").click();
    await tick();
    const rows = [...root.querySelectorAll(".hrow")];
    const minis = rows[0].querySelectorAll(".hmini");
    assert.strictEqual(minis.length, 2);
    assert.strictEqual(rows[1].querySelectorAll(".hmini").length, 0);
    assert(minis[1].style.backgroundImage.includes("3-photo.jpg?authSig"));
    minis[1].click();
    await tick();
    assert(!root.getElementById("histbig").hidden);
    assert(root.querySelector("#histbig img").src.includes("3-photo.jpg"));
  }
  console.log("photo ok");
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
