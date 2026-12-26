(function (global) {
    "use strict";

    function createProfilePanelLoader(options) {
        const panelContent = options.panelContent;
        const labels = options.labels || {};
        let sequence = 0;
        let controller = null;
        let lastId = null;

        function disableControls(disabled) {
            panelContent
                .querySelectorAll("button, input, select, textarea")
                .forEach(function (control) {
                    control.disabled = disabled;
                });
        }

        function showError() {
            panelContent.innerHTML = "";
            const container = document.createElement("div");
            container.className = "tree-panel-error";
            container.setAttribute("role", "alert");
            const message = document.createElement("p");
            message.textContent = labels.panel_error || "Could not load profile.";
            const retry = document.createElement("button");
            retry.type = "button";
            retry.className = "button";
            retry.textContent = labels.retry || "Retry";
            retry.addEventListener("click", function () {
                load(lastId);
            });
            container.appendChild(message);
            container.appendChild(retry);
            panelContent.appendChild(container);
            panelContent.removeAttribute("aria-busy");
            panelContent.removeAttribute("inert");
        }

        function load(id) {
            lastId = id;
            const requestId = ++sequence;
            if (controller !== null) {
                controller.abort();
            }
            controller = new AbortController();
            const requestController = controller;
            const url = options.urlTemplate.replace(
                "__pk__",
                encodeURIComponent(id)
            );
            panelContent.setAttribute("aria-busy", "true");
            panelContent.setAttribute("inert", "");
            disableControls(true);
            return fetch(url, {
                headers: { "X-Requested-With": "XMLHttpRequest" },
                signal: requestController.signal,
            })
                .then(function (response) {
                    if (!response.ok) {
                        throw new Error(
                            "Failed to load profile: " + response.status
                        );
                    }
                    return response.text();
                })
                .then(function (html) {
                    if (requestId !== sequence) {
                        return;
                    }
                    panelContent.innerHTML = html;
                    panelContent.removeAttribute("aria-busy");
                    panelContent.removeAttribute("inert");
                    controller = null;
                })
                .catch(function (error) {
                    if (requestId !== sequence) {
                        return;
                    }
                    if (error && error.name === "AbortError") {
                        return;
                    }
                    showError();
                    controller = null;
                });
        }

        return { load: load };
    }

    const api = { createProfilePanelLoader: createProfilePanelLoader };
    if (typeof module !== "undefined" && module.exports) {
        module.exports = api;
    }
    global.LineageProfilePanel = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
