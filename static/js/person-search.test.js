const test = require("node:test");
const assert = require("node:assert/strict");

const { createPersonSearch } = require("./person-search.js");

class FakeElement {
    constructor(tag) {
        this.tagName = tag;
        this.className = "";
        this.attributes = {};
        this.children = [];
        this.textContent = "";
        this.listeners = {};
        this.hidden = false;
        this.value = "";
        this.type = "";
        this.id = "";
        this.scrollCalls = [];
    }

    set innerHTML(value) {
        this.children = [];
    }

    get innerHTML() {
        return "";
    }

    setAttribute(name, value) {
        this.attributes[name] = String(value);
    }

    getAttribute(name) {
        return this.attributes[name];
    }

    removeAttribute(name) {
        delete this.attributes[name];
    }

    scrollIntoView(options) {
        this.scrollCalls.push(options);
    }

    appendChild(child) {
        this.children.push(child);
    }

    addEventListener(type, listener) {
        if (!this.listeners[type]) {
            this.listeners[type] = [];
        }
        this.listeners[type].push(listener);
    }

    dispatch(type, event) {
        const payload = event || {};
        if (!payload.preventDefault) {
            payload.preventDefault = function () {
                this.defaultPrevented = true;
            };
        }
        (this.listeners[type] || []).forEach((listener) => listener(payload));
        return payload;
    }
}

class FakeDocument {
    constructor() {
        this.listeners = {};
    }

    createElement(tag) {
        return new FakeElement(tag);
    }

    addEventListener(type, listener) {
        if (!this.listeners[type]) {
            this.listeners[type] = [];
        }
        this.listeners[type].push(listener);
    }

    dispatchEvent(event) {
        (this.listeners[event.type] || []).forEach((listener) => listener(event));
        return !event.defaultPrevented;
    }
}

function deferred() {
    let resolve;
    let reject;
    const promise = new Promise((res, rej) => {
        resolve = res;
        reject = rej;
    });
    return { promise, resolve, reject };
}

function successfulResponse(results) {
    return {
        ok: true,
        status: 200,
        json() {
            return Promise.resolve({ results });
        },
    };
}

function waitFor(predicate) {
    return new Promise((resolve, reject) => {
        const started = Date.now();
        function check() {
            if (predicate()) {
                resolve();
            } else if (Date.now() - started > 1000) {
                reject(new Error("Timed out waiting for condition."));
            } else {
                setImmediate(check);
            }
        }
        check();
    });
}

function makeSearch() {
    const doc = new FakeDocument();
    const form = new FakeElement("form");
    const input = new FakeElement("input");
    const results = new FakeElement("ul");
    results.id = "person-search-results";
    results.hidden = true;
    form.action = "http://example.test/people/";
    form.contains = (node) => node === input || node === results;
    const location = {
        href: "http://example.test/people/",
        navigated: [],
        assign(url) {
            this.navigated.push(url);
        },
    };
    createPersonSearch({
        document: doc,
        form,
        input,
        results,
        endpoint: "/people/search/",
        noMatchesLabel: "No matches.",
        showAllLabel: "Show all matches",
        location,
        debounceMs: 0,
    });
    return { doc, form, input, results, location };
}

function keyEvent(key) {
    const event = {
        key,
        defaultPrevented: false,
        preventDefault() {
            this.defaultPrevented = true;
        },
    };
    return event;
}

test("ignores out-of-order search responses", async () => {
    const { input, results } = makeSearch();
    const requests = [];
    const originalFetch = global.fetch;
    global.fetch = (url, init) => {
        const request = deferred();
        requests.push({ url, init, ...request });
        return request.promise;
    };
    try {
        input.value = "a";
        input.dispatch("input", {});
        await waitFor(() => requests.length === 1);
        assert.equal(
            requests[0].url,
            "http://example.test/people/search/?q=a"
        );
        assert.equal(requests[0].init.signal.aborted, false);

        input.value = "b";
        input.dispatch("input", {});
        await waitFor(() => requests.length === 2);
        assert.equal(
            requests[1].url,
            "http://example.test/people/search/?q=b"
        );
        assert.equal(requests[0].init.signal.aborted, true);

        requests[1].resolve(successfulResponse([
            { id: "b", name: "Beta", dates: "", url: "/people/b/" },
        ]));
        await waitFor(() => results.children.length === 2);
        assert.equal(results.hidden, false);

        requests[0].resolve(successfulResponse([
            { id: "a", name: "Alpha", dates: "", url: "/people/a/" },
        ]));
        await new Promise((resolve) => setImmediate(resolve));
        const option = results.children[0];
        assert.equal(option.children[0].textContent, "Beta");
        assert.equal(option.getAttribute("aria-selected"), "true");
        assert.equal(option.id, "person-search-results-option-0");
        assert.equal(input.getAttribute("aria-activedescendant"), option.id);
    } finally {
        global.fetch = originalFetch;
    }
});

test("selects suggestions with keys and respects cancellation", async () => {
    const { doc, input, results, location } = makeSearch();
    const originalFetch = global.fetch;
    global.fetch = () => Promise.resolve(successfulResponse([
        { id: "p1", name: "Ελένη Παππά", dates: "1950 – 2020", url: "/people/p1/" },
    ]));
    try {
        input.value = "ελ";
        input.dispatch("input", {});
        await waitFor(() => results.children.length === 2);
        assert.equal(
            results.children[0].getAttribute("aria-selected"),
            "true"
        );
        assert.equal(
            input.getAttribute("aria-activedescendant"),
            "person-search-results-option-0"
        );
        assert.equal(results.children[0].getAttribute("tabindex"), undefined);
        assert.equal(results.children[0].scrollCalls.length, 1);

        input.dispatch("keydown", keyEvent("ArrowDown"));
        assert.equal(
            results.children[1].getAttribute("aria-selected"),
            "true"
        );
        assert.equal(
            input.getAttribute("aria-activedescendant"),
            "person-search-results-option-1"
        );
        assert.equal(results.children[1].scrollCalls.length, 1);
        input.dispatch("keydown", keyEvent("ArrowUp"));
        assert.equal(
            results.children[0].getAttribute("aria-selected"),
            "true"
        );
        assert.equal(
            input.getAttribute("aria-activedescendant"),
            "person-search-results-option-0"
        );

        const events = [];
        doc.addEventListener("lineage:person-chosen", (event) => {
            events.push(event);
        });
        input.dispatch("keydown", keyEvent("Enter"));
        assert.equal(events.length, 1);
        assert.deepEqual(events[0].detail, {
            id: "p1",
            url: "/people/p1/",
        });
        assert.equal(events[0].cancelable, true);
        assert.equal(input.getAttribute("aria-activedescendant"), undefined);
        assert.deepEqual(location.navigated, ["/people/p1/"]);

        doc.addEventListener("lineage:person-chosen", (event) => {
            event.preventDefault();
        });
        input.value = "ελ";
        input.dispatch("input", {});
        await waitFor(() => results.children.length === 2);
        input.dispatch("keydown", keyEvent("Enter"));
        assert.equal(events.length, 2);
        assert.deepEqual(location.navigated, ["/people/p1/"]);
    } finally {
        global.fetch = originalFetch;
    }
});

test("Show all matches opens the filtered people list", async () => {
    const { input, results, location } = makeSearch();
    const originalFetch = global.fetch;
    global.fetch = () => Promise.resolve(successfulResponse([]));
    try {
        input.value = "zzz";
        input.dispatch("input", {});
        await waitFor(() => results.hidden === false);
        assert.equal(results.children.length, 2);
        assert.equal(
            results.children[0].className,
            "person-search-empty"
        );
        assert.equal(
            results.children[1].getAttribute("aria-selected"),
            "true"
        );
        assert.equal(
            input.getAttribute("aria-activedescendant"),
            "person-search-results-option-0"
        );
        input.dispatch("keydown", keyEvent("Enter"));
        assert.deepEqual(location.navigated, [
            "http://example.test/people/?q=zzz",
        ]);
    } finally {
        global.fetch = originalFetch;
    }
});

test("pointer selection works and focus leaving closes the list", async () => {
    const { form, input, results, location } = makeSearch();
    const originalFetch = global.fetch;
    global.fetch = () => Promise.resolve(successfulResponse([
        { id: "p1", name: "Ελένη Παππά", dates: "", url: "/people/p1/" },
    ]));
    try {
        input.value = "ελ";
        input.dispatch("input", {});
        await waitFor(() => results.children.length === 2);
        assert.equal(
            input.getAttribute("aria-activedescendant"),
            "person-search-results-option-0"
        );
        results.children[0].dispatch("click", {});
        assert.deepEqual(location.navigated, ["/people/p1/"]);
        assert.equal(results.hidden, true);
        assert.equal(input.getAttribute("aria-activedescendant"), undefined);

        input.value = "ελ";
        input.dispatch("input", {});
        await waitFor(() => results.children.length === 2);
        assert.equal(results.hidden, false);
        form.dispatch("focusout", { relatedTarget: {} });
        assert.equal(results.hidden, true);
        assert.equal(input.getAttribute("aria-activedescendant"), undefined);
        assert.equal(input.getAttribute("aria-expanded"), "false");
    } finally {
        global.fetch = originalFetch;
    }
});
