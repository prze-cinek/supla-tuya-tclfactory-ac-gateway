// AppShell: header with MainNav, PrefSwitches and LogoutButton, the bars S0,
// S0b and S0c, the main region and the BottomNav for phones
// (frontend-components.md section 3, BR2.7, BR1.2, BR2.6, BR5.2).

import { LANGUAGES } from "../services/languages.js";
import { h, icon, timeText, toggleAttr, uid } from "./dom.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../types.js").AppState} AppState */

export const NAV_ITEMS = Object.freeze([
  { route: "#/", key: "nav.tiles", icon: "layout-grid", locked: false, testid: "nav-tiles" },
  { route: "#/status", key: "nav.status", icon: "activity", locked: false, testid: "nav-status" },
  { route: "#/devices", key: "nav.devices", icon: "air-conditioning", locked: true, testid: "nav-devices" },
  { route: "#/diagnostics", key: "nav.diagnostics", icon: "stethoscope", locked: true, testid: "nav-diagnostics" },
]);

/**
 * The text of one S0c warning code; unknown codes get the general text.
 * @param {import("../services/i18n.js").I18n} i18n
 * @param {string} code
 * @returns {string}
 */
export function warningText(i18n, code) {
  const key = `warning.${code}`;
  return i18n.has(key) ? i18n.t(key) : i18n.t("warning.generic");
}

/**
 * The short version shown next to the name in the header: "v0.1.20"; empty
 * when the gateway has not said it or does not know it (a raw checkout).
 * @param {unknown} version
 * @returns {string}
 */
export function versionText(version) {
  if (typeof version !== "string" || version === "" || version.startsWith("0.0.0+")) {
    return "";
  }
  return `v${version}`;
}

/**
 * @param {AppContext} ctx
 * @param {string} label
 * @param {string} testid
 */
function createNav(ctx, label, testid) {
  const { i18n } = ctx;
  /** @type {{ link: HTMLAnchorElement, lock: HTMLElement, news: HTMLElement, route: string, locked: boolean }[]} */
  const links = [];
  const list = h("ul");
  for (const item of NAV_ITEMS) {
    const lock = h(
      "span",
      { class: "nav-lock", hidden: true },
      icon("lock"),
      h("span", { class: "sr-only", text: i18n.t("nav.locked") }),
    );
    const news = h(
      "span",
      { class: "nav-news", hidden: true, "data-testid": `${testid}-news` },
      h("span", { class: "sr-only", text: i18n.t("nav.update") }),
    );
    const link = h(
      "a",
      { href: item.route, class: "nav-link", "data-testid": `${testid}-${item.testid}` },
      icon(item.icon),
      h("span", { class: "nav-text", text: i18n.t(item.key) }),
      lock,
      item.route === "#/status" ? news : null,
    );
    links.push({ link, lock, news, route: item.route, locked: item.locked });
    list.append(h("li", {}, link));
  }
  const el = h("nav", { class: testid, "aria-label": label, "data-testid": testid }, list);
  return {
    el,
    /**
     * @param {string} route
     * @param {boolean} passwordSet
     * @param {boolean} updateAvailable
     */
    update(route, passwordSet, updateAvailable) {
      for (const item of links) {
        const active =
          item.route === "#/" ? route === "#/" || route.startsWith("#/device/") : route.startsWith(item.route);
        if (active) {
          item.link.setAttribute("aria-current", "page");
        } else {
          item.link.removeAttribute("aria-current");
        }
        toggleAttr(item.lock, "hidden", !(item.locked && !passwordSet));
        toggleAttr(item.news, "hidden", !updateAvailable);
      }
    },
  };
}

/**
 * Two buttons with `aria-pressed` for one preference.
 * @param {AppContext} ctx
 * @param {"lang" | "unit" | "theme"} name
 * @param {{ value: string, text: string, icon?: string }[]} options
 */
function createPrefSwitch(ctx, name, options) {
  const labelId = uid(`pref-${name}`);
  const buttons = options.map((option) =>
    h(
      "button",
      {
        type: "button",
        class: "pref-option",
        "aria-pressed": "false",
        "data-value": option.value,
        "data-testid": `pref-${name}-${option.value}`,
        onclick: () => ctx.setPref(name, option.value),
      },
      option.icon ? icon(option.icon) : null,
      // With an icon the text is for screen readers only (a compact switch).
      h("span", { class: option.icon ? "sr-only" : undefined, text: option.text }),
    ),
  );
  const el = h(
    "div",
    { class: "pref-switch", role: "group", "aria-labelledby": labelId },
    h("span", { id: labelId, class: "pref-label", text: ctx.i18n.t(`pref.${name}`) }),
    ...buttons,
  );
  return {
    el,
    /** @param {string} value */
    update(value) {
      for (const button of buttons) {
        button.setAttribute("aria-pressed", String(button.dataset.value === value));
      }
    },
  };
}

/** With more languages than this the switch in the header is a list. */
const MAX_LANGUAGE_BUTTONS = 3;

/** @param {AppContext} ctx */
function createLanguageSwitch(ctx) {
  if (LANGUAGES.length <= MAX_LANGUAGE_BUTTONS) {
    return createPrefSwitch(
      ctx,
      "lang",
      LANGUAGES.map(({ code }) => ({ value: code, text: code.toUpperCase() })),
    );
  }
  const select = /** @type {HTMLSelectElement} */ (
    h(
      "select",
      {
        class: "pref-select",
        "aria-label": ctx.i18n.t("pref.lang"),
        "data-testid": "pref-lang",
        onchange: () => ctx.setPref("lang", select.value),
      },
      ...LANGUAGES.map(({ code, name }) => h("option", { value: code, lang: code, text: name })),
    )
  );
  return {
    el: select,
    /** @param {string} value */
    update(value) {
      if (select.value !== value) {
        select.value = value;
      }
    },
  };
}

/** @param {AppContext} ctx */
function createBanners(ctx) {
  const { i18n } = ctx;
  const el = h("div", { class: "banners" });
  const noPassword = () =>
    h(
      "div",
      { class: "banner banner-danger", role: "alert", "data-testid": "banner-no-password" },
      icon("alert-triangle"),
      h("p", { text: i18n.t("banner.no_password") }),
      h("a", { href: "#/help/password", class: "banner-link", text: i18n.t("banner.how_to_password") }),
    );
  const lostText = h("p");
  const connectionLost = () =>
    h(
      "div",
      { class: "banner banner-warning", role: "alert", "data-testid": "banner-connection-lost" },
      icon("wifi-off"),
      lostText,
    );
  const warningList = h("ul", { class: "warning-list" });
  const configWarning = () =>
    h(
      "div",
      { class: "banner banner-warning", role: "alert", "data-testid": "banner-config-warning" },
      icon("alert-triangle"),
      h("div", {}, warningList, h("a", { href: "#/status", class: "banner-link", text: i18n.t("banner.details") })),
    );
  /** @type {Record<"s0" | "s0b" | "s0c", HTMLElement | null>} */
  const shown = { s0: null, s0b: null, s0c: null };

  /**
   * Insert a bar when it becomes visible, so `role="alert"` is read once.
   * @param {"s0" | "s0b" | "s0c"} name
   * @param {boolean} visible
   * @param {() => HTMLElement} build
   */
  function show(name, visible, build) {
    if (visible && shown[name] === null) {
      shown[name] = build();
      el.append(shown[name]);
    } else if (!visible && shown[name] !== null) {
      shown[name]?.remove();
      shown[name] = null;
    }
  }

  return {
    el,
    /** @param {AppState} state */
    update(state) {
      show("s0", state.mode === "open", noPassword);
      const time = state.lastDataAt === null ? null : timeText(new Date(state.lastDataAt).toISOString(), i18n.lang);
      lostText.textContent = i18n.t(time ? "banner.connection_lost" : "banner.connection_lost_no_data", {
        time: time ?? "",
      });
      show("s0b", state.stream === "Lost", connectionLost);
      const warnings = state.mode === "open" || state.loggedIn ? state.warnings : [];
      const signature = warnings.join(",");
      if (warningList.dataset.signature !== signature) {
        warningList.dataset.signature = signature;
        warningList.replaceChildren(...warnings.map((code) => h("li", { text: warningText(i18n, code) })));
      }
      show("s0c", warnings.length > 0, configWarning);
    },
  };
}

/**
 * The frame of every screen except S1.
 * @param {AppContext} ctx
 */
export function createShell(ctx) {
  const { i18n } = ctx;
  const mainNav = createNav(ctx, i18n.t("nav.main_label"), "main-nav");
  const bottomNav = createNav(ctx, i18n.t("nav.bottom_label"), "bottom-nav");
  const lang = createLanguageSwitch(ctx);
  const unit = createPrefSwitch(ctx, "unit", [
    { value: "C", text: "°C" },
    { value: "F", text: "°F" },
  ]);
  const theme = createPrefSwitch(ctx, "theme", [
    { value: "dark", text: i18n.t("pref.theme_dark"), icon: "moon" },
    { value: "light", text: i18n.t("pref.theme_light"), icon: "sun" },
  ]);
  const logout = h(
    "button",
    {
      type: "button",
      class: "btn btn-quiet logout-button",
      title: i18n.t("action.logout"),
      "data-testid": "logout-button",
      onclick: async () => {
        logout.disabled = true;
        await ctx.session.logout();
        logout.disabled = false;
      },
    },
    icon("logout"),
    // On wide screens only the icon is shown (the text stays for screen readers).
    h("span", { class: "logout-text", text: i18n.t("action.logout") }),
  );
  const prefsId = uid("prefs");
  const prefs = h("div", { id: prefsId, class: "prefs" }, lang.el, unit.el, theme.el, logout);
  const more = h(
    "button",
    {
      type: "button",
      class: "btn btn-quiet more-button",
      "aria-expanded": "false",
      "aria-controls": prefsId,
      "data-testid": "more-button",
      onclick: () => {
        const open = more.getAttribute("aria-expanded") !== "true";
        more.setAttribute("aria-expanded", String(open));
        prefs.classList.toggle("is-open", open);
      },
    },
    icon("dots"),
    h("span", { text: i18n.t("nav.more") }),
  );
  const banners = createBanners(ctx);
  // The gateway version from `GET /status`; hidden until it is known (before
  // the login of a protected panel).
  const version = h("span", { class: "brand-version", hidden: true, "data-testid": "brand-version" });
  const brand = h(
    "a",
    { href: "#/", class: "brand", "data-testid": "brand-link" },
    icon("air-conditioning"),
    h("span", { class: "brand-text" }, h("span", { text: i18n.t("app.short_name") }), version),
  );
  const header = h(
    "header",
    { class: "app-header" },
    h("div", { class: "header-inner" }, brand, mainNav.el, more, prefs),
    banners.el,
  );
  const main = h("main", { id: "main", class: "app-main", tabindex: "-1" });
  const el = h("div", { class: "app-frame" }, header, main, bottomNav.el);
  return {
    el,
    main,
    /**
     * @param {AppState} state
     * @param {string} route
     */
    update(state, route) {
      const passwordSet = state.mode === "protected";
      const updateAvailable = state.status?.update?.state === "available";
      mainNav.update(route, passwordSet, updateAvailable);
      bottomNav.update(route, passwordSet, updateAvailable);
      lang.update(state.prefs.lang);
      unit.update(state.prefs.unit);
      theme.update(state.prefs.theme);
      toggleAttr(logout, "hidden", !(state.mode === "protected" && state.loggedIn));
      const text = versionText(state.status?.version);
      if (version.textContent !== text) {
        version.textContent = text;
        version.setAttribute("title", text ? i18n.t("status.version", { version: text.slice(1) }) : "");
      }
      toggleAttr(version, "hidden", text === "");
      banners.update(state);
    },
  };
}

/**
 * "Ustaw hasło, aby włączyć" for S5, S6 and S7 without a password (Q1).
 * @param {AppContext} ctx
 * @param {string} titleKey
 */
export function createLockedNotice(ctx, titleKey) {
  const link = h("a", {
    href: "#/help/password",
    class: "btn",
    "data-testid": "locked-help-link",
    text: ctx.i18n.t("locked.link"),
  });
  const el = h(
    "section",
    { class: "screen locked", "data-testid": "locked-notice" },
    h("h1", { text: ctx.i18n.t(titleKey) }),
    h("p", { class: "notice" }, icon("lock"), h("span", { text: ctx.i18n.t("locked.text") })),
    link,
  );
  return { el, link };
}
