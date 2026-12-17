// AddDeviceWizard of S7 (WF6, BR6.1-BR6.3, BR6.7, BR3.3). Three steps in a
// modal dialog. The keys are always masked, live only in this closure and
// are cleared on save, on close and on logout (the dialog is removed).

import { createModal } from "../components/dialog.js";
import { h, icon, toggleAttr, uid } from "../components/dom.js";

/** @typedef {import("../context.js").AppContext} AppContext */
/** @typedef {import("../types.js").ApiResult} ApiResult */
/**
 * @typedef {{ id: string, name: string, address: string, profile_id: string, protocol_version: string, device_id: string, local_key: string }} NewDeviceValues
 * @typedef {{ address?: string, protocol_version?: string, profile_id?: string }} WizardPrefill
 * @typedef {{ profiles: string[], activeIds: string[], reservedIds: string[], prefill?: WizardPrefill, onSaved?: (id: string) => void }} WizardProps
 */

export const PROTOCOL_VERSIONS = Object.freeze(["auto", "3.1", "3.3", "3.4", "3.5"]);
export const ID_PATTERN = /^[a-z0-9-]+$/;
const IPV4_PART = /^(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)$/;

/** BR6.7: the C4 `field` of a 422 answer -> wizard step. */
export const FIELD_STEPS = Object.freeze({
  id: 1,
  name: 1,
  address: 1,
  profile_id: 1,
  protocol_version: 1,
  device_id: 2,
  local_key: 2,
  channel_range: 3,
});

/**
 * @param {string} value
 * @returns {boolean}
 */
export function isIpv4(value) {
  const parts = value.split(".");
  return parts.length === 4 && parts.every((part) => IPV4_PART.test(part));
}

/**
 * BR6.1 for step 1: field -> message key; `info` for a reserved id.
 * @param {NewDeviceValues} values
 * @param {WizardProps} props
 * @returns {{ errors: Record<string, string>, info: string | null }}
 */
export function validateBasic(values, props) {
  /** @type {Record<string, string>} */
  const errors = {};
  let info = null;
  if (!ID_PATTERN.test(values.id)) {
    errors.id = "wizard.error_id_format";
  } else if (props.activeIds.includes(values.id)) {
    errors.id = "wizard.error_id_exists";
  } else if (props.reservedIds.includes(values.id)) {
    info = "wizard.info_reserved";
  }
  if (values.name.trim() === "") {
    errors.name = "wizard.error_required";
  }
  if (!isIpv4(values.address.trim())) {
    errors.address = "wizard.error_ipv4";
  }
  if (!props.profiles.includes(values.profile_id)) {
    errors.profile_id = "wizard.error_profile";
  }
  if (!PROTOCOL_VERSIONS.includes(values.protocol_version)) {
    errors.protocol_version = "wizard.error_protocol";
  }
  return { errors, info };
}

/**
 * Step 2: both keys are required; no format rules (BR6.1).
 * @param {NewDeviceValues} values
 * @returns {Record<string, string>}
 */
export function validateKeys(values) {
  /** @type {Record<string, string>} */
  const errors = {};
  for (const field of /** @type {const} */ (["device_id", "local_key"])) {
    if (values[field] === "") {
      errors[field] = "wizard.error_required";
    }
  }
  return errors;
}

/**
 * Where a failed save or test goes (BR6.3, BR6.7).
 * @param {ApiResult} result
 * @returns {{ step: 1 | 2 | 3, field: string | null, key: string }}
 */
export function placeError(result) {
  if (result.code === "conflict_active_id") {
    return { step: 1, field: "id", key: "wizard.error_id_exists" };
  }
  if (result.code === "validation_error") {
    const step = result.field ? FIELD_STEPS[/** @type {keyof typeof FIELD_STEPS} */ (result.field)] : undefined;
    if (result.field === "channel_range") {
      return { step: 3, field: null, key: "wizard.error_channel_range" };
    }
    if (step === 1 || step === 2) {
      const key = result.field === "profile_id" ? "wizard.error_profile" : "wizard.error_rejected_field";
      return { step, field: /** @type {string} */ (result.field), key };
    }
    return { step: 3, field: null, key: "wizard.error_rejected" };
  }
  return { step: 3, field: null, key: `error.${result.code ?? "generic"}` };
}

/**
 * The message key of a `TestConnectionResult.result`.
 * @param {string} result
 * @returns {string}
 */
export function testResultKey(result) {
  switch (result) {
    case "ok":
      return "wizard.test_ok";
    case "auth_error":
      return "wizard.test_auth_error";
    case "unknown_protocol":
      return "wizard.test_unknown_protocol";
    default:
      return "wizard.test_timeout";
  }
}

/**
 * @param {AppContext} ctx
 * @param {WizardProps} props
 */
export function openAddDeviceWizard(ctx, props) {
  const { i18n } = ctx;
  /** @type {NewDeviceValues} */
  let values = {
    id: "",
    name: "",
    address: props.prefill?.address ?? "",
    profile_id: props.prefill?.profile_id ?? props.profiles[0] ?? "",
    protocol_version: PROTOCOL_VERSIONS.includes(props.prefill?.protocol_version ?? "")
      ? String(props.prefill?.protocol_version)
      : "auto",
    device_id: "",
    local_key: "",
  };
  let step = 1;
  /** @type {"idle" | "testing" | "ok" | "failed"} */
  let test = "idle";
  let saving = false;
  let asking = false;
  /** @type {Record<string, string>} */
  let fieldErrors = {};
  /** @type {{ key: string, params?: Record<string, string | number> } | null} */
  let stepMessage = null;

  const hasData = () =>
    values.id !== "" || values.name !== "" || values.address !== "" || values.device_id !== "" || values.local_key !== "";
  const modal = createModal({
    role: "dialog",
    testid: "add-device-wizard",
    onCancel: () => {
      if (hasData() && !asking) {
        asking = true;
        draw();
        return false;
      }
      clearValues();
      return true;
    },
  });
  const title = h("h2", { id: modal.titleId });
  const stepText = h("p", { class: "step-counter", "data-testid": "wizard-step" });
  const body = h("div", { class: "wizard-body" });
  modal.dialog.append(title, stepText, body);

  function clearValues() {
    values = { ...values, device_id: "", local_key: "", id: "", name: "", address: "" };
  }

  function close() {
    clearValues();
    modal.close();
  }

  /**
   * @param {keyof NewDeviceValues} field
   * @param {{ label: string, type?: string, secret?: boolean, options?: string[], hint?: string }} options
   * @returns {HTMLElement}
   */
  function field(field, options) {
    const inputId = uid(`wizard-${field}`);
    const errorId = `${inputId}-error`;
    const error = fieldErrors[field];
    /** @type {HTMLInputElement | HTMLSelectElement} */
    let control;
    if (options.options) {
      control = h(
        "select",
        { id: inputId, class: "input", "data-testid": `wizard-${field}`, "aria-describedby": error ? errorId : null },
        options.options.map((value) =>
          h("option", { value, text: field === "protocol_version" && value === "auto" ? i18n.t("wizard.protocol_auto") : value }),
        ),
      );
      control.value = values[field];
    } else {
      control = h("input", {
        id: inputId,
        class: "input",
        type: options.secret ? "password" : (options.type ?? "text"),
        autocomplete: options.secret ? "new-password" : "off",
        spellcheck: "false",
        value: values[field],
        "data-testid": `wizard-${field}`,
        "aria-describedby": error || options.secret ? errorId : null,
      });
    }
    if (error) {
      control.setAttribute("aria-invalid", "true");
    }
    const counter = h("p", { class: "field-hint", id: errorId });
    const update = () => {
      values = { ...values, [field]: control.value };
      if (options.secret) {
        counter.textContent = i18n.t("wizard.chars", { n: control.value.length });
      }
    };
    control.addEventListener("input", update);
    control.addEventListener("change", update);
    if (options.secret) {
      counter.textContent = i18n.t("wizard.chars", { n: values[field].length });
    }
    if (error) {
      counter.textContent = `${options.secret ? `${i18n.t("wizard.chars", { n: values[field].length })}. ` : ""}${i18n.t(error)}`;
      counter.classList.add("form-error");
    }
    return h(
      "div",
      { class: "form-field" },
      h("label", { for: inputId, class: "field-label", text: options.label }),
      control,
      error || options.secret ? counter : null,
    );
  }

  /**
   * @param {string} text
   * @param {() => void} onClick
   * @param {{ primary?: boolean, testid: string, disabled?: boolean }} options
   */
  function button(text, onClick, options) {
    return h("button", {
      type: "button",
      class: options.primary ? "btn btn-primary" : "btn",
      "data-testid": options.testid,
      disabled: options.disabled ?? false,
      text,
      onclick: onClick,
    });
  }

  /** @param {number} next */
  function goTo(next) {
    step = next;
    asking = false;
    draw();
    ctx.announce(i18n.t("wizard.step_of", { n: step }));
    const first = body.querySelector(".form-field .input, button");
    if (first instanceof HTMLElement) {
      first.focus();
    }
  }

  function next1() {
    const result = validateBasic(values, props);
    fieldErrors = result.errors;
    stepMessage = result.info ? { key: result.info } : null;
    if (Object.keys(fieldErrors).length > 0) {
      draw();
      const invalid = body.querySelector('[aria-invalid="true"]');
      if (invalid instanceof HTMLElement) {
        invalid.focus();
      }
      return;
    }
    goTo(2);
  }

  function next2() {
    fieldErrors = validateKeys(values);
    if (Object.keys(fieldErrors).length > 0) {
      draw();
      return;
    }
    stepMessage = null;
    goTo(3);
  }

  function payload() {
    return {
      id: values.id,
      name: values.name.trim(),
      address: values.address.trim(),
      profile_id: values.profile_id,
      protocol_version: values.protocol_version,
      device_id: values.device_id,
      local_key: values.local_key,
    };
  }

  /** @param {ApiResult} result */
  function showFailure(result) {
    const placed = placeError(result);
    fieldErrors = placed.field ? { [placed.field]: placed.key } : {};
    stepMessage = placed.field ? null : { key: i18n.has(placed.key) ? placed.key : "error.generic" };
    if (placed.step !== step) {
      goTo(placed.step);
    } else {
      draw();
    }
  }

  async function runTest() {
    test = "testing";
    stepMessage = null;
    draw();
    const result = await ctx.api.post("/devices/test-connection", payload());
    if (!result.ok) {
      test = "failed";
      showFailure(result);
      return;
    }
    const outcome = String(result.data?.result ?? "timeout");
    test = outcome === "ok" ? "ok" : "failed";
    stepMessage = {
      key: testResultKey(outcome),
      params: {
        version: String(result.data?.protocol_version ?? "-"),
        count: Number(result.data?.dps_count ?? 0),
        address: values.address.trim(),
      },
    };
    draw();
    ctx.announce(i18n.t(stepMessage.key, stepMessage.params));
  }

  async function save() {
    saving = true;
    draw();
    const result = await ctx.api.post("/devices", payload());
    saving = false;
    if (result.ok) {
      ctx.announce(i18n.t("wizard.saved", { name: values.name.trim() }));
      const savedId = values.id;
      close();
      if (props.onSaved) {
        props.onSaved(savedId);
      } else {
        ctx.navigate("#/");
      }
      return;
    }
    showFailure(result);
  }

  /** @returns {HTMLElement[]} */
  function stepOne() {
    return [
      field("id", { label: i18n.t("wizard.field_id") }),
      field("name", { label: i18n.t("wizard.field_name") }),
      field("address", { label: i18n.t("wizard.field_address") }),
      field("profile_id", { label: i18n.t("wizard.field_profile"), options: props.profiles }),
      field("protocol_version", { label: i18n.t("wizard.field_protocol"), options: [...PROTOCOL_VERSIONS] }),
    ];
  }

  /** @returns {HTMLElement[]} */
  function stepTwo() {
    return [
      field("device_id", { label: i18n.t("wizard.field_device_id"), secret: true }),
      field("local_key", { label: i18n.t("wizard.field_local_key"), secret: true }),
      h(
        "details",
        { class: "key-help" },
        h("summary", { text: i18n.t("wizard.keys_help_title") }),
        h("p", { text: i18n.t("wizard.keys_help_body") }),
        h("p", { class: "notice", text: i18n.t("wizard.keys_help_warning") }),
        h("a", { href: "#/help/keys", text: i18n.t("help.keys.title") }),
      ),
    ];
  }

  /** @returns {HTMLElement[]} */
  function stepThree() {
    return [
      button(i18n.t(test === "failed" ? "wizard.retry" : "wizard.test"), () => void runTest(), {
        testid: "wizard-test",
        disabled: test === "testing" || saving,
      }),
      test === "testing" ? h("p", { class: "loading" }, icon("loader-2"), h("span", { text: i18n.t("wizard.testing") })) : h("span"),
    ];
  }

  function actions() {
    if (asking) {
      return h(
        "div",
        { class: "dialog-actions" },
        h("p", { text: i18n.t("wizard.close_confirm") }),
        button(i18n.t("wizard.keep_editing"), () => {
          asking = false;
          draw();
        }, { testid: "wizard-keep" }),
        button(i18n.t("wizard.discard"), close, { testid: "wizard-discard" }),
      );
    }
    const cancel = button(i18n.t("action.cancel"), () => {
      if (hasData()) {
        asking = true;
        draw();
      } else {
        close();
      }
    }, { testid: "wizard-cancel" });
    const back = step > 1 ? button(i18n.t("wizard.back"), () => goTo(step - 1), { testid: "wizard-back" }) : null;
    if (step === 1) {
      return h("div", { class: "dialog-actions" }, cancel, button(i18n.t("wizard.next"), next1, { primary: true, testid: "wizard-next" }));
    }
    if (step === 2) {
      return h("div", { class: "dialog-actions" }, cancel, back, button(i18n.t("wizard.next"), next2, { primary: true, testid: "wizard-next" }));
    }
    return h(
      "div",
      { class: "dialog-actions" },
      cancel,
      back,
      test === "failed"
        ? button(i18n.t("wizard.save_without_test"), () => void save(), { testid: "wizard-save-untested", disabled: saving })
        : null,
      button(i18n.t("wizard.save"), () => void save(), {
        primary: true,
        testid: "wizard-save",
        disabled: test !== "ok" || saving,
      }),
    );
  }

  function draw() {
    title.textContent = i18n.t(`wizard.title_${step}`);
    stepText.textContent = i18n.t("wizard.step_of", { n: step });
    const content = step === 1 ? stepOne() : step === 2 ? stepTwo() : stepThree();
    const message = stepMessage
      ? h(
          "p",
          {
            class: test === "ok" ? "notice notice-ok" : "notice",
            role: "status",
            "data-testid": "wizard-message",
            text: i18n.t(stepMessage.key, stepMessage.params),
          },
        )
      : null;
    const goBack =
      step === 3 && stepMessage?.key === "wizard.test_unknown_protocol"
        ? button(i18n.t("wizard.back_to_step1"), () => goTo(1), { testid: "wizard-back-step1" })
        : null;
    body.replaceChildren(...content, ...(message ? [message] : []), ...(goBack ? [goBack] : []), actions());
    toggleAttr(stepText, "hidden", false);
  }

  draw();
  modal.open();
  const first = body.querySelector(".input");
  if (first instanceof HTMLElement) {
    first.focus();
  }
  return { close };
}
