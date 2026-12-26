const test = require("node:test");
const assert = require("node:assert/strict");

const { init } = require("./person-select.js");

class FakeClassList {
    constructor() {
        this.values = new Set();
    }

    add(name) {
        this.values.add(name);
    }

    remove(name) {
        this.values.delete(name);
    }

    contains(name) {
        return this.values.has(name);
    }
}

class FakeElement {
    constructor(tagName, ownerDocument) {
        this.tagName = tagName;
        this.ownerDocument = ownerDocument || null;
        this.classList = new FakeClassList();
        this.attributes = {};
        this.children = [];
        this.parentNode = null;
        this.listeners = {};
        this.textContent = "";
        this.hidden = false;
        this.id = "";
        this.type = "";
        this.tabIndex = 0;
        this.autocomplete = "";
        this.options = [];
        this.selectedIndex = -1;
        this.style = {};
    }

    get className() {
        return Array.from(this.classList.values).join(" ");
    }

    set className(value) {
        this.classList = new FakeClassList();
        value
            .split(/\s+/)
            .filter(Boolean)
            .forEach((name) => this.classList.add(name));
    }

    set innerHTML(value) {
        if (value !== "") {
            throw new Error("Only clearing innerHTML is supported.");
        }
        this.children.forEach((child) => {
            child.parentNode = null;
        });
        this.children = [];
    }

    setAttribute(name, value) {
        this.attributes[name] = String(value);
    }

    getAttribute(name) {
        return this.attributes[name];
    }

    hasAttribute(name) {
        return Object.prototype.hasOwnProperty.call(this.attributes, name);
    }

    appendChild(child) {
        if (child.parentNode !== null) {
            const index = child.parentNode.children.indexOf(child);
            if (index >= 0) {
                child.parentNode.children.splice(index, 1);
            }
        }
        child.parentNode = this;
        this.children.push(child);
        return child;
    }

    insertBefore(newNode, referenceNode) {
        const index = this.children.indexOf(referenceNode);
        if (newNode.parentNode !== null) {
            const oldIndex = newNode.parentNode.children.indexOf(newNode);
            if (oldIndex >= 0) {
                newNode.parentNode.children.splice(oldIndex, 1);
            }
        }
        newNode.parentNode = this;
        this.children.splice(index, 0, newNode);
        return newNode;
    }

    contains(node) {
        let current = node;
        while (current !== null) {
            if (current === this) {
                return true;
            }
            current = current.parentNode || null;
        }
        return false;
    }

    matches(selector) {
        if (selector === "select[data-person-select]") {
            return this.tagName === "select" && this.hasAttribute("data-person-select");
        }
        if (selector.startsWith(".")) {
            return this.classList.contains(selector.slice(1));
        }
        return false;
    }

    closest(selector) {
        let current = this;
        while (current !== null && current.tagName) {
            if (current.matches(selector)) {
                return current;
            }
            current = current.parentNode;
        }
        return null;
    }

    descendants() {
        const found = [];
        this.children.forEach((child) => {
            found.push(child);
            child.descendants().forEach((descendant) => found.push(descendant));
        });
        return found;
    }

    querySelectorAll(selector) {
        return this.descendants().filter((element) => element.matches(selector));
    }

    querySelector(selector) {
        const match = selector.match(/^label\[for="(.*)"\]$/);
        if (match) {
            return (
                this.descendants().find(
                    (element) =>
                        element.tagName === "label"
                        && element.getAttribute("for") === match[1]
                ) || null
            );
        }
        return this.querySelectorAll(selector)[0] || null;
    }

    addEventListener(type, listener) {
        if (!this.listeners[type]) {
            this.listeners[type] = [];
        }
        this.listeners[type].push(listener);
    }

    removeEventListener(type, listener) {
        const listeners = this.listeners[type];
        if (!listeners) {
            return;
        }
        const index = listeners.indexOf(listener);
        if (index >= 0) {
            listeners.splice(index, 1);
        }
    }

    dispatchEvent(event) {
        const target = event.target || this;
        const bubbles = event.bubbles !== false;
        const dispatched = {
            type: event.type,
            key: event.key,
            relatedTarget: event.relatedTarget,
            target: target,
            currentTarget: this,
            preventDefault() {
                this.defaultPrevented = true;
                event.defaultPrevented = true;
            },
            stopPropagation() {
                this.propagationStopped = true;
                event.propagationStopped = true;
            },
        };
        let current = this;
        while (current !== null) {
            const listeners = current.listeners[dispatched.type] || [];
            dispatched.currentTarget = current;
            listeners.forEach((listener) => listener(dispatched));
            if (!bubbles || dispatched.propagationStopped) {
                break;
            }
            current = current.parentNode;
        }
        return true;
    }

    focus() {
        if (this.ownerDocument) {
            this.ownerDocument.activeElement = this;
        }
    }

    scrollIntoView() {}
}

class FakeDocument extends FakeElement {
    constructor() {
        super("#document", null);
        this.ownerDocument = this;
        this.activeElement = null;
        this.listeners = {};
    }

    createElement(tagName) {
        return new FakeElement(tagName, this);
    }
}

function makeEventTarget(properties) {
    const target = Object.assign({ listeners: {} }, properties || {});
    target.addEventListener = function (type, listener) {
        if (!this.listeners[type]) {
            this.listeners[type] = [];
        }
        this.listeners[type].push(listener);
    };
    target.removeEventListener = function (type, listener) {
        const listeners = this.listeners[type];
        if (!listeners) {
            return;
        }
        const index = listeners.indexOf(listener);
        if (index >= 0) {
            listeners.splice(index, 1);
        }
    };
    target.dispatch = function (type, event) {
        (this.listeners[type] || []).slice().forEach((listener) => {
            listener(event || {});
        });
    };
    return target;
}

function makeSetup(optionPairs, selectedIndex) {
    const doc = new FakeDocument();
    const root = doc.createElement("div");
    doc.appendChild(root);
    const label = doc.createElement("label");
    label.setAttribute("for", "person");
    label.textContent = "Person";
    root.appendChild(label);
    const select = doc.createElement("select");
    select.id = "person";
    select.setAttribute("data-person-select", "");
    select.options = optionPairs.map(([value, textContent]) => ({
        value,
        textContent,
    }));
    select.selectedIndex = selectedIndex === undefined ? 0 : selectedIndex;
    root.appendChild(select);
    return { doc, root, select };
}

function click(element) {
    element.dispatchEvent({ type: "click", bubbles: true });
}

function keydown(element, key) {
    element.dispatchEvent({ type: "keydown", key, bubbles: true });
}

function options() {
    return [
        ["", "Select a person"],
        ["first", "Adams Ann"],
        ["second", "adams Carl"],
        ["third", "Beth Adams"],
    ];
}

test("upgrades each select once and keeps the native select as the value holder", () => {
    const { root, select } = makeSetup(options(), 1);
    init(root);
    init(root);

    const container = select.parentNode;
    assert.equal(container.className, "person-select");
    assert.equal(root.querySelectorAll(".person-select").length, 1);
    assert.equal(select.hidden, true);
    const button = container.querySelector(".person-select-button");
    assert.equal(button.textContent, "Adams Ann");
    assert.equal(button.getAttribute("aria-expanded"), "false");
    assert.equal(container.querySelector(".person-select-popup").hidden, true);
    const label = root.querySelector('label[for="' + button.id + '"]');
    assert.notEqual(label, null);
    assert.equal(label.id, "person-label");
});

test("filters options, moves with arrows and selects on Enter", () => {
    const { doc, root, select } = makeSetup(options(), 0);
    let changes = 0;
    select.addEventListener("change", () => {
        changes += 1;
    });
    init(root);
    const container = select.parentNode;
    const button = container.querySelector(".person-select-button");
    const popup = container.querySelector(".person-select-popup");
    const filter = container.querySelector(".person-select-filter");

    click(button);
    assert.equal(popup.hidden, false);
    assert.equal(button.getAttribute("aria-expanded"), "true");
    assert.equal(doc.activeElement, filter);
    const optionButtons = container.querySelectorAll(
        ".person-select-option-button"
    );
    assert.equal(optionButtons.length, 4);

    filter.value = "ADAMS";
    filter.dispatchEvent({ type: "input", bubbles: true });
    const visible = optionButtons.filter(
        (option) => option.parentNode.hidden === false
    );
    assert.deepEqual(
        visible.map((option) => option.textContent),
        ["Adams Ann", "adams Carl", "Beth Adams"]
    );

    keydown(filter, "ArrowDown");
    keydown(filter, "ArrowDown");
    keydown(filter, "Enter");
    assert.equal(select.selectedIndex, 3);
    assert.equal(changes, 1);
    assert.equal(button.textContent, "Beth Adams");
    assert.equal(popup.hidden, true);
    assert.equal(doc.activeElement, button);

    const greek = makeSetup(
        [
            ["", "Select a person"],
            ["greek", "ΚΟΣΜΑΣ"],
            ["other", "Μαρία"],
        ],
        0
    );
    init(greek.root);
    const greekContainer = greek.select.parentNode;
    click(greekContainer.querySelector(".person-select-button"));
    const greekFilter = greekContainer.querySelector(
        ".person-select-filter"
    );
    const greekOptions = greekContainer.querySelectorAll(
        ".person-select-option-button"
    );
    greekFilter.value = "ΚΟΣ";
    greekFilter.dispatchEvent({ type: "input", bubbles: true });
    const greekVisible = greekOptions.filter(
        (option) => option.parentNode.hidden === false
    );
    assert.deepEqual(
        greekVisible.map((option) => option.textContent),
        ["ΚΟΣΜΑΣ"]
    );
});

test("shows the validation error on the visible trigger when invalid", () => {
    const { doc, root, select } = makeSetup(options(), 0);
    select.required = true;
    select.validationMessage = "Please select an item in the list.";
    init(root);
    const container = select.parentNode;
    const button = container.querySelector(".person-select-button");
    const error = container.querySelector(".person-select-error");

    assert.equal(error.hidden, true);
    assert.equal(button.getAttribute("aria-invalid"), "false");
    select.dispatchEvent({ type: "invalid", bubbles: false });
    assert.equal(error.hidden, false);
    assert.equal(error.textContent, "Please select an item in the list.");
    assert.equal(button.getAttribute("aria-invalid"), "true");
    assert.equal(doc.activeElement, button);

    click(button);
    const optionButtons = container.querySelectorAll(
        ".person-select-option-button"
    );
    click(optionButtons[1]);
    assert.equal(error.hidden, true);
    assert.equal(button.getAttribute("aria-invalid"), "false");
});

test("carries server-side validation state and description ids onto the trigger", () => {
    const { root, select } = makeSetup(options(), 0);
    select.setAttribute("aria-invalid", "true");
    select.setAttribute("aria-describedby", "person_error person_helptext");
    init(root);
    const button = select.parentNode.querySelector(".person-select-button");
    assert.equal(button.getAttribute("aria-invalid"), "true");
    assert.equal(
        button.getAttribute("aria-describedby"),
        "person_error person_helptext person-error"
    );
});

test("Escape closes the picker from an option or trigger and releases the second Escape", () => {
    const { doc, root, select } = makeSetup(options(), 2);
    init(root);
    const container = select.parentNode;
    const button = container.querySelector(".person-select-button");
    const popup = container.querySelector(".person-select-popup");
    const filter = container.querySelector(".person-select-filter");

    click(button);
    const optionButtons = container.querySelectorAll(
        ".person-select-option-button"
    );
    optionButtons[1].focus();
    const firstEscape = { type: "keydown", key: "Escape", bubbles: true };
    optionButtons[1].dispatchEvent(firstEscape);
    assert.equal(firstEscape.defaultPrevented, true);
    assert.equal(popup.hidden, true);
    assert.equal(doc.activeElement, button);

    const secondEscape = { type: "keydown", key: "Escape", bubbles: true };
    button.dispatchEvent(secondEscape);
    assert.notEqual(secondEscape.defaultPrevented, true);

    click(button);
    button.focus();
    const triggerEscape = { type: "keydown", key: "Escape", bubbles: true };
    button.dispatchEvent(triggerEscape);
    assert.equal(triggerEscape.defaultPrevented, true);
    assert.equal(popup.hidden, true);
    assert.equal(doc.activeElement, button);

    click(button);
    keydown(filter, "Escape");
    assert.equal(popup.hidden, true);
    assert.equal(doc.activeElement, button);
});

test("keeps the empty option selectable and closes on Escape or outside click", () => {
    const { doc, root, select } = makeSetup(options(), 2);
    init(root);
    const container = select.parentNode;
    const button = container.querySelector(".person-select-button");
    const popup = container.querySelector(".person-select-popup");
    const filter = container.querySelector(".person-select-filter");

    click(button);
    const optionButtons = container.querySelectorAll(
        ".person-select-option-button"
    );
    click(optionButtons[0]);
    assert.equal(select.selectedIndex, 0);
    assert.equal(button.textContent, "Select a person");

    click(button);
    keydown(filter, "Escape");
    assert.equal(popup.hidden, true);
    assert.equal(doc.activeElement, button);

    click(button);
    assert.equal(popup.hidden, false);
    doc.dispatchEvent({ type: "click", target: doc.createElement("div") });
    assert.equal(popup.hidden, true);

    click(button);
    doc.dispatchEvent({ type: "click", target: filter });
    assert.equal(popup.hidden, false);
    keydown(filter, "Escape");

    click(button);
    filter.dispatchEvent({
        type: "focusout",
        bubbles: true,
        relatedTarget: doc.createElement("div"),
    });
    assert.equal(popup.hidden, true);

    click(button);
    filter.dispatchEvent({
        type: "focusout",
        bubbles: true,
        relatedTarget: button,
    });
    assert.equal(popup.hidden, false);
    button.focus();
    keydown(button, "Escape");
    assert.equal(popup.hidden, true);
    assert.equal(doc.activeElement, button);
});

test("positions the popup within the visual viewport and closes when its trigger scrolls out", () => {
    const { doc, root, select } = makeSetup(options(), 0);
    const visualViewport = makeEventTarget({
        width: 400,
        height: 700,
        offsetLeft: 0,
        offsetTop: 0,
    });
    const view = makeEventTarget({
        innerWidth: 400,
        innerHeight: 700,
        visualViewport: visualViewport,
    });
    doc.defaultView = view;
    init(root);
    const container = select.parentNode;
    const button = container.querySelector(".person-select-button");
    const popup = container.querySelector(".person-select-popup");
    const filter = container.querySelector(".person-select-filter");
    button.getBoundingClientRect = () => ({
        left: 300,
        top: 600,
        bottom: 640,
        width: 200,
        height: 40,
    });
    popup.getBoundingClientRect = () => ({ height: 224 });

    click(button);
    assert.equal(popup.style.position, "fixed");
    assert.equal(popup.style.left, "192px");
    assert.equal(popup.style.width, "200px");
    assert.equal(popup.style.top, "374px");
    assert.equal(popup.style.maxHeight, "590px");
    assert.equal(doc.listeners.scroll.length, 1);
    assert.equal(doc.listeners.keydown.length, 1);
    assert.equal(view.listeners.resize.length, 1);
    assert.equal(visualViewport.listeners.resize.length, 1);

    visualViewport.height = 300;
    visualViewport.dispatch("resize");
    assert.equal(popup.style.top, "68px");
    assert.equal(popup.style.maxHeight, "284px");

    button.getBoundingClientRect = () => ({
        left: 20,
        top: 100,
        bottom: 140,
        width: 200,
        height: 40,
    });
    visualViewport.dispatch("resize");
    assert.equal(popup.style.left, "20px");
    assert.equal(popup.style.top, "142px");
    assert.equal(popup.style.maxHeight, "150px");

    button.getBoundingClientRect = () => ({
        left: 20,
        top: -100,
        bottom: -60,
        width: 200,
        height: 40,
    });
    doc.dispatchEvent({ type: "scroll", bubbles: true });
    assert.equal(popup.hidden, true);
    assert.equal(doc.activeElement, button);
    assert.equal((doc.listeners.scroll || []).length, 0);
    assert.equal((doc.listeners.keydown || []).length, 0);
    assert.equal(view.listeners.resize.length, 0);
    assert.equal(visualViewport.listeners.resize.length, 0);

    button.getBoundingClientRect = () => ({
        left: 20,
        top: 100,
        bottom: 140,
        width: 200,
        height: 40,
    });
    for (let index = 0; index < 3; index += 1) {
        click(button);
        assert.equal((doc.listeners.scroll || []).length, 1);
        assert.equal((doc.listeners.keydown || []).length, 1);
        assert.equal(view.listeners.resize.length, 1);
        assert.equal(visualViewport.listeners.resize.length, 1);
        doc.dispatchEvent({
            type: "click",
            target: doc.createElement("div"),
            bubbles: true,
        });
        assert.equal(popup.hidden, true);
        assert.equal((doc.listeners.scroll || []).length, 0);
        assert.equal((doc.listeners.keydown || []).length, 0);
        assert.equal(view.listeners.resize.length, 0);
        assert.equal(visualViewport.listeners.resize.length, 0);
    }
});
