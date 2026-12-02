// Node test for quick reply buttons (TTS / media at the gate, optional open).
// Run: node tests/js/quick_replies.test.js  (needs `npm i jsdom`)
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

  const make = async (config, states = {}, engineLangs = undefined) => {
    const services = [];
    const card = window.document.createElement("dahua-vto-talk-card");
    card.setConfig(config);
    window.document.body.appendChild(card);
    card.hass = {
      language: "pl",
      states,
      connection: { socket: { readyState: 1, send: () => {} }, subscribeMessage: async () => () => {} },
      callService: async (d, s, data) => services.push([d, s, data]),
      callWS: async (m) => (m.type === "tts/engine/get" && engineLangs ? { provider: { supported_languages: engineLangs } } : undefined),
    };
    await tick();
    await tick();
    return { card, root: card.shadowRoot, services };
  };

  // no quick_replies: no row at all (existing cards look the same)
  {
    const { root } = await make({ open_door_entity: "button.domofon_open_door" });
    assert.strictEqual(root.getElementById("replies"), null);
  }

  // quick_replies: true -> built-in Polish buttons, TTS engine picked from tts.* (prefers _pl)
  {
    const { root, services } = await make(
      { open_door_entity: "button.domofon_open_door", quick_replies: true },
      { "tts.google_translate_en_com": {}, "tts.google_translate_pl_pl": {} },
    );
    const buttons = [...root.querySelectorAll("[data-reply]")];
    assert.strictEqual(buttons.length, 3);
    assert(buttons[0].textContent.includes("Wpuść kuriera"), buttons[0].textContent);
    buttons[0].click();
    await tick();
    assert.deepStrictEqual(services[0], ["button", "press", { entity_id: "button.domofon_open_door" }], "gate opens first");
    assert.strictEqual(services[1][0], "dahua_vto_talk");
    assert.strictEqual(services[1][1], "play_media");
    const id = services[1][2].media_content_id;
    assert(id.startsWith("media-source://tts/tts.google_translate_pl_pl?message="), id);
    assert(decodeURIComponent(id.split("message=")[1]).includes("paczkę"), id);
    assert(id.endsWith("&language=pl"), id);
    // no language chips in the card any more: the language lives in the integration
    assert.strictEqual(root.querySelectorAll("[data-rlang]").length, 0);
  }

  // the integration's "Gate message language" select decides what the courier hears
  {
    const { card, root, services } = await make({ quick_replies: true }, {
      "tts.google_translate_pl_pl": {},
      "select.domofon_gate_message_language": { state: "de" },
    });
    card.hass = Object.assign({}, card.hass, { entities: {
      "select.domofon_gate_message_language": { platform: "dahua_vto_talk", translation_key: "reply_language" },
    } });
    root.querySelectorAll("[data-reply]")[0].click();
    await tick();
    const de = services[0][2].media_content_id;
    assert(de.endsWith("&language=de"), de);
    assert(decodeURIComponent(de).includes("Paket"), de);
  }

  // reply_language in the card wins (e.g. a second card for English-speaking couriers)
  {
    const { root, services } = await make({ quick_replies: true, reply_language: "es" }, { "tts.x": {} });
    root.querySelectorAll("[data-reply]")[0].click();
    await tick();
    assert(decodeURIComponent(services[0][2].media_content_id).includes("paquete"));
  }

  // own messages in several languages follow the chosen language
  {
    const { services, root } = await make({
      tts_engine: "tts.g", reply_language: "en",
      quick_replies: [{ name: "Hej", message: { pl: "Cześć", en: "Hi" } }],
    });
    root.querySelector("[data-reply]").click();
    await tick();
    assert.strictEqual(services[0][2].media_content_id, "media-source://tts/tts.g?message=Hi&language=en");
  }

  // the engine tells its languages: codes are mapped to its own ("pl" -> "pl_PL")
  {
    const { root, services } = await make({ quick_replies: true }, { "tts.piper": {} }, ["en-US", "pl_PL"]);
    root.querySelectorAll("[data-reply]")[1].click();
    await tick();
    assert(services[0][2].media_content_id.endsWith("&language=pl_PL"), services[0][2].media_content_id);
  }

  // an engine without the chosen language: clear message, the gate does NOT open
  {
    const { card, root, services } = await make(
      { open_door_entity: "button.d", quick_replies: true, reply_language: "es" }, { "tts.x": {} }, ["en"]);
    root.querySelector("[data-reply]").click();
    await tick();
    assert.strictEqual(services.length, 0, "nothing called, gate stays closed");
    assert(card._error.includes("ES"), card._error);
  }

  // the panel language falls back to the engine's default voice
  {
    const { root, services } = await make({ quick_replies: true }, { "tts.x": {} }, ["en"]);
    root.querySelectorAll("[data-reply]")[1].click();
    await tick();
    assert(!services[0][2].media_content_id.includes("language="), services[0][2].media_content_id);
  }
  // courier autopilot toggle: shown when the integration has the switch, reflects and toggles it
  {
    const states = { "switch.domofon_automat_dla_kuriera": { state: "off" } };
    const { card, root, services } = await make({}, states);
    assert.strictEqual(root.getElementById("courier"), null, "no switch in HA: no toggle");
    card.hass = Object.assign({}, card.hass, { entities: {
      "switch.domofon_automat_dla_kuriera": { platform: "dahua_vto_talk", translation_key: "courier_auto" } } });
    card._build();
    card.hass = card.hass;
    const btn = card.shadowRoot.getElementById("courier");
    assert(btn, "toggle shown");
    assert(!btn.classList.contains("on"));
    assert(card.shadowRoot.getElementById("courierlb").textContent.includes("wył"));
    btn.click();
    await tick();
    assert.deepStrictEqual(services[0], ["switch", "toggle", { entity_id: "switch.domofon_automat_dla_kuriera" }]);
    card.hass = Object.assign({}, card.hass, { states: { "switch.domofon_automat_dla_kuriera": { state: "on" } } });
    assert(btn.classList.contains("on"));
    assert(card.shadowRoot.getElementById("courierlb").textContent.includes("wł."));
    // the popup passes entry_id; hass.entities has no config entry id, only the device
    card.setConfig({ popup: true, entry_id: "E1" });
    card.hass = Object.assign({}, card.hass, {
      entities: { "switch.domofon_automat_dla_kuriera": { platform: "dahua_vto_talk", translation_key: "courier_auto", device_id: "D1" } },
      devices: { D1: { config_entries: ["E1"] } },
    });
    await tick();
    assert(card.shadowRoot.getElementById("courier"), "toggle also in the popup");
    card.hass = Object.assign({}, card.hass, { devices: { D1: { config_entries: ["OTHER"] } } });
    card._build();
    assert.strictEqual(card.shadowRoot.getElementById("courier"), null, "another door station's switch is not used");
    // courier_auto: false hides it
    card.setConfig({ courier_auto: false });
    card.hass = card.hass;
    await tick();
    assert.strictEqual(card.shadowRoot.getElementById("courier"), null);
  }
  console.log("quick replies: ok");
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
