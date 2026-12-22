// Help pages inside the panel (work without internet): password, keys, yaml,
// supla-reregister, update. Paragraphs come from the translation files.

import { h, icon } from "../components/dom.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../context.js").Screen} Screen */

export const HELP_TOPICS = Object.freeze(["password", "keys", "yaml", "supla-reregister", "update"]);

/**
 * @param {AppContext} ctx
 * @param {string[]} params
 * @returns {Screen}
 */
export function createHelpScreen(ctx, params) {
  const { i18n } = ctx;
  const topic = HELP_TOPICS.includes(params[0] ?? "") ? params[0] : "password";
  const key = `help.${topic}`;
  const heading = h("h1", { tabindex: "-1", text: i18n.t(`${key}.title`) });
  const paragraphs = i18n
    .t(`${key}.body`)
    .split("\n")
    .filter((line) => line.trim() !== "")
    .map((line) => h("p", { text: line }));
  const others = HELP_TOPICS.filter((name) => name !== topic).map((name) =>
    h("li", {}, h("a", { href: `#/help/${name}`, text: i18n.t(`help.${name}.title`) })),
  );
  const back = h("a", { href: "#/", class: "back-link" }, icon("chevron-left"), h("span", { text: i18n.t("detail.back") }));
  const el = h(
    "section",
    { class: "screen help-screen", "data-testid": `help-${topic}` },
    back,
    heading,
    ...paragraphs,
    h("h2", { text: i18n.t("help.more") }),
    h("ul", {}, others),
  );
  return { el, title: i18n.t(`${key}.title`), update() {}, focusTarget: () => heading };
}
