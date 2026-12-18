// DataTable: a native table with caption and `th scope`; on phones the CSS
// shows each row as a card with the column name from `data-label`.

import { append, h } from "./dom.js";

/** @typedef {import("./dom.js").Child} Child */
/** @typedef {{ key: string, label: string }} Column */

/**
 * `detail` may give a row a second row below it, across all columns (S7 settings).
 * @param {{ caption: string, columns: Column[], rows: Record<string, Child | Child[]>[], emptyText: string, testid: string, rowKey?: (row: number) => string, detail?: (row: number) => HTMLElement | null }} options
 * @returns {HTMLElement}
 */
export function dataTable(options) {
  if (options.rows.length === 0) {
    return h("p", { class: "empty-text", "data-testid": `${options.testid}-empty`, text: options.emptyText });
  }
  const head = h(
    "tr",
    {},
    options.columns.map((column) => h("th", { scope: "col", text: column.label })),
  );
  const body = h("tbody");
  options.rows.forEach((row, index) => {
    const tr = h("tr", { "data-row": options.rowKey ? options.rowKey(index) : String(index) });
    options.columns.forEach((column, position) => {
      const cell = h(position === 0 ? "th" : "td", position === 0 ? { scope: "row" } : {});
      cell.dataset.label = column.label;
      const value = row[column.key];
      append(cell, Array.isArray(value) ? value : [value]);
      tr.append(cell);
    });
    body.append(tr);
    const extra = options.detail ? options.detail(index) : null;
    if (extra) {
      body.append(h("tr", { class: "detail-row" }, h("td", { colspan: String(options.columns.length) }, extra)));
    }
  });
  return h(
    "div",
    { class: "table-wrap" },
    h(
      "table",
      { class: "data-table", "data-testid": options.testid },
      h("caption", { text: options.caption }),
      h("thead", {}, head),
      body,
    ),
  );
}
