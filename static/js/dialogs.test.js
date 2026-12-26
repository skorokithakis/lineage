const test = require("node:test");
const assert = require("node:assert/strict");

const { bindDialogs } = require("./dialogs.js");

class FakeDocument {
    constructor() {
        this.listeners = {};
        this.activeElement = null;
        this.dialogs = [];
        this.openers = [];
    }

    addEventListener(type, listener) {
        if (!this.listeners[type]) {
            this.listeners[type] = [];
        }
        this.listeners[type].push(listener);
    }

    dispatch(type, event) {
        (this.listeners[type] || []).forEach((listener) => listener(event));
    }

    getElementById(id) {
        return this.dialogs.find((dialog) => dialog.id === id) || null;
    }

    querySelectorAll(selector) {
        assert.equal(selector, "dialog[data-dialog-autoshow]");
        return this.dialogs.filter((dialog) => dialog.autoshow);
    }

    querySelector(selector) {
        const match = /^\[data-dialog-open="(.+)"\]$/.exec(selector);
        assert.ok(match);
        return this.openers.find((opener) => opener.dialogId === match[1]) || null;
    }
}

function makeDialog(document, id, options = {}) {
    const dialog = {
        tagName: "DIALOG",
        id,
        open: false,
        autoshow: Boolean(options.autoshow),
        document,
        focusable: {
            focused: false,
            focus() {
                this.focused = true;
                dialog.document.activeElement = this;
            },
        },
        showModal() {
            this.open = true;
            if (options.focusOnShow !== false) {
                this.document.activeElement = this;
            }
        },
        focus() {
            this.document.activeElement = this;
        },
        contains(node) {
            return node === this || node === this.focusable;
        },
        querySelector() {
            return this.focusable;
        },
        close() {
            this.open = false;
            this.document.dispatch("close", { target: this });
        },
    };
    return dialog;
}

function makeOpener(document, dialogId, options = {}) {
    const opener = {
        dialogId,
        dataset: { dialogOpen: dialogId },
        isConnected: true,
        focused: false,
        focus() {
            this.focused = true;
            document.activeElement = this;
        },
        closest(selector) {
            if (selector === "[data-dialog-open]") {
                return this;
            }
            if (selector === "details.menu" && options.menu) {
                return options.menu;
            }
            return null;
        },
    };
    return opener;
}

test("opens delegated dialogs, closes their menu and restores focus", () => {
    const document = new FakeDocument();
    bindDialogs(document);

    const summary = {
        isConnected: true,
        focused: false,
        focus() {
            this.focused = true;
        },
    };
    const menu = {
        open: true,
        querySelector(selector) {
            return selector === "summary" ? summary : null;
        },
    };
    const dialog = makeDialog(document, "dialog-dynamic", { focusOnShow: false });
    const opener = makeOpener(document, "dialog-dynamic", { menu });
    document.dialogs.push(dialog);
    document.openers.push(opener);

    let prevented = false;
    document.dispatch("click", {
        target: opener,
        preventDefault() {
            prevented = true;
        },
    });
    assert.equal(prevented, true);
    assert.equal(dialog.open, true);
    assert.equal(menu.open, false);
    assert.equal(dialog.focusable.focused, true);
    assert.equal(document.activeElement, dialog.focusable);

    dialog.close();
    assert.equal(summary.focused, true);
});

test("auto-shows error dialogs and returns focus to their opener", () => {
    const document = new FakeDocument();
    const dialog = makeDialog(document, "dialog-error", { autoshow: true });
    const opener = makeOpener(document, "dialog-error");
    document.dialogs.push(dialog);
    document.openers.push(opener);

    bindDialogs(document);
    assert.equal(dialog.open, true);
    assert.equal(document.activeElement, dialog);

    dialog.close();
    assert.equal(opener.focused, true);
});
