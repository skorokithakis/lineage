const test = require("node:test");
const assert = require("node:assert/strict");

const { createProfilePanelLoader } = require("./profile-panel.js");

class FakeControl {
    constructor() {
        this.disabled = false;
    }
}

class FakeElement {
    constructor(tag) {
        this.tagName = tag;
        this.className = "";
        this.attributes = {};
        this.children = [];
        this.textContent = "";
        this.listeners = {};
        this.disabled = false;
    }

    setAttribute(name, value) {
        this.attributes[name] = String(value);
    }

    removeAttribute(name) {
        delete this.attributes[name];
    }

    getAttribute(name) {
        return this.attributes[name];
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

    click() {
        (this.listeners.click || []).forEach((listener) => {
            listener({ preventDefault() {}, stopPropagation() {} });
        });
    }
}

class FakePanelContent {
    constructor(controls) {
        this.controls = controls;
        this.attributes = {};
        this.innerHTML = "";
        this.children = [];
    }

    setAttribute(name, value) {
        this.attributes[name] = String(value);
    }

    removeAttribute(name) {
        delete this.attributes[name];
    }

    getAttribute(name) {
        return this.attributes[name];
    }

    querySelectorAll() {
        return this.controls;
    }

    appendChild(child) {
        this.children.push(child);
    }
}

global.document = {
    createElement(tag) {
        return new FakeElement(tag);
    },
};

function deferred() {
    let resolve;
    let reject;
    const promise = new Promise((res, rej) => {
        resolve = res;
        reject = rej;
    });
    return { promise, resolve, reject };
}

function successfulResponse(html) {
    return {
        ok: true,
        status: 200,
        text() {
            return Promise.resolve(html);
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

function makeLoader(panelContent, labels, onLoad) {
    return createProfilePanelLoader({
        panelContent,
        labels: labels || { panel_error: "Could not load profile.", retry: "Retry" },
        urlTemplate: "/people/__pk__/panel/",
        onLoad,
    });
}

test("discards superseded responses that arrive out of order", async () => {
    const controls = [new FakeControl(), new FakeControl()];
    const panelContent = new FakePanelContent(controls);
    const requests = [];
    const originalFetch = global.fetch;
    global.fetch = (url, init) => {
        const request = deferred();
        requests.push({ url, init, ...request });
        return request.promise;
    };
    try {
        const loader = makeLoader(panelContent);
        const first = loader.load("first");
        const second = loader.load("second");
        assert.equal(requests.length, 2);
        assert.equal(requests[0].url, "/people/first/panel/");
        assert.equal(requests[1].url, "/people/second/panel/");
        assert.equal(requests[0].init.signal.aborted, true);
        assert.equal(requests[1].init.signal.aborted, false);
        assert.ok(controls.every((control) => control.disabled));
        assert.equal(panelContent.getAttribute("aria-busy"), "true");
        assert.equal(panelContent.getAttribute("inert"), "");

        requests[1].resolve(successfulResponse("<p>Second</p>"));
        await second;
        assert.equal(panelContent.innerHTML, "<p>Second</p>");
        assert.equal(panelContent.getAttribute("aria-busy"), undefined);
        assert.equal(panelContent.getAttribute("inert"), undefined);

        requests[0].resolve(successfulResponse("<p>First</p>"));
        await first;
        assert.equal(panelContent.innerHTML, "<p>Second</p>");
    } finally {
        global.fetch = originalFetch;
    }
});

test("ignores failures from superseded requests", async () => {
    const controls = [new FakeControl()];
    const panelContent = new FakePanelContent(controls);
    const requests = [];
    const originalFetch = global.fetch;
    global.fetch = (url, init) => {
        const request = deferred();
        requests.push({ url, init, ...request });
        return request.promise;
    };
    try {
        const loader = makeLoader(panelContent);
        const first = loader.load("first");
        const second = loader.load("second");
        requests[1].resolve(successfulResponse("<p>Second</p>"));
        await second;
        requests[0].reject(new Error("Network failure"));
        await first;
        assert.equal(panelContent.innerHTML, "<p>Second</p>");
        assert.equal(panelContent.children.length, 0);
    } finally {
        global.fetch = originalFetch;
    }
});

test("disables stale forms while loading and offers retry after failure", async () => {
    const controls = [new FakeControl(), new FakeControl()];
    const panelContent = new FakePanelContent(controls);
    let shouldFail = true;
    let calls = 0;
    const originalFetch = global.fetch;
    global.fetch = (url, init) => {
        calls += 1;
        assert.equal(init.signal instanceof AbortSignal, true);
        if (shouldFail) {
            return Promise.resolve({
                ok: false,
                status: 500,
                text() {
                    return Promise.resolve("Server error");
                },
            });
        }
        return Promise.resolve(successfulResponse("<p>Loaded</p>"));
    };
    try {
        const loaded = [];
        const loader = makeLoader(panelContent, undefined, (content) => {
            loaded.push(content);
        });
        await loader.load("first");
        assert.equal(loaded.length, 0);
        assert.equal(panelContent.innerHTML, "");
        assert.equal(panelContent.children.length, 1);
        const errorBox = panelContent.children[0];
        assert.equal(errorBox.className, "tree-panel-error");
        assert.equal(errorBox.getAttribute("role"), "alert");
        assert.equal(
            errorBox.children[0].textContent,
            "Could not load profile."
        );
        const retry = errorBox.children[1];
        assert.equal(retry.textContent, "Retry");
        assert.ok(controls.every((control) => control.disabled));
        assert.equal(panelContent.getAttribute("aria-busy"), undefined);
        assert.equal(panelContent.getAttribute("inert"), undefined);

        shouldFail = false;
        retry.click();
        await waitFor(() => panelContent.innerHTML === "<p>Loaded</p>");
        assert.equal(calls, 2);
        assert.deepEqual(loaded, [panelContent]);
        assert.equal(panelContent.getAttribute("aria-busy"), undefined);
        assert.equal(panelContent.getAttribute("inert"), undefined);
    } finally {
        global.fetch = originalFetch;
    }
});

test("keeps loaded content when onLoad throws", async () => {
    const controls = [new FakeControl()];
    const panelContent = new FakePanelContent(controls);
    const originalFetch = global.fetch;
    global.fetch = () => Promise.resolve(successfulResponse("<p>Loaded</p>"));
    try {
        const loader = makeLoader(panelContent, undefined, () => {
            throw new Error("Init failure");
        });
        await assert.rejects(() => loader.load("first"), /Init failure/);
        assert.equal(panelContent.innerHTML, "<p>Loaded</p>");
        assert.equal(panelContent.children.length, 0);
    } finally {
        global.fetch = originalFetch;
    }
});

test("handles a rejected request without leaving a broken panel", async () => {
    const controls = [new FakeControl()];
    const panelContent = new FakePanelContent(controls);
    const originalFetch = global.fetch;
    global.fetch = () => Promise.reject(new Error("Network failure"));
    try {
        const loader = makeLoader(panelContent);
        await loader.load("first");
        assert.equal(panelContent.children.length, 1);
        assert.equal(
            panelContent.children[0].className,
            "tree-panel-error"
        );
        assert.ok(controls.every((control) => control.disabled));
        assert.equal(panelContent.getAttribute("aria-busy"), undefined);
        assert.equal(panelContent.getAttribute("inert"), undefined);
    } finally {
        global.fetch = originalFetch;
    }
});
