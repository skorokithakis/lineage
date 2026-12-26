const test = require("node:test");
const assert = require("node:assert/strict");

const { bindDocument } = require("./menu.js");

function makeDocument() {
    const listeners = {};
    return {
        menus: [],
        addEventListener(type, listener) {
            if (!listeners[type]) {
                listeners[type] = [];
            }
            listeners[type].push(listener);
        },
        querySelectorAll(selector) {
            assert.equal(selector, "details.menu[open]");
            return this.menus.filter((menu) => menu.open);
        },
        dispatch(type, event) {
            (listeners[type] || []).forEach((listener) => listener(event));
        },
    };
}

function makeMenu() {
    const button = {
        focused: false,
        focus() {
            this.focused = true;
        },
    };
    const inside = { tagName: "span" };
    const outside = { tagName: "body" };
    return {
        open: true,
        button,
        inside,
        outside,
        querySelector(selector) {
            return selector === "summary" ? button : null;
        },
        contains(node) {
            return node === inside || node === button;
        },
    };
}

test("closes open menus on an outside click but not on an inside click", () => {
    const document = makeDocument();
    const first = makeMenu();
    document.menus.push(first);
    bindDocument(document);

    document.dispatch("click", { target: first.inside });
    assert.equal(first.open, true);

    document.dispatch("click", { target: first.outside });
    assert.equal(first.open, false);
});

test("closes other open menus when one is used", () => {
    const document = makeDocument();
    const first = makeMenu();
    const second = makeMenu();
    document.menus.push(first, second);
    bindDocument(document);

    document.dispatch("click", { target: first.inside });
    assert.equal(first.open, true);
    assert.equal(second.open, false);
});

test("Escape closes a menu added after binding and focuses its button", () => {
    const document = makeDocument();
    bindDocument(document);
    const menu = makeMenu();
    document.menus.push(menu);

    let prevented = false;
    document.dispatch("keydown", {
        key: "Escape",
        preventDefault() {
            prevented = true;
        },
    });
    assert.equal(menu.open, false);
    assert.equal(menu.button.focused, true);
    assert.equal(prevented, true);
});
