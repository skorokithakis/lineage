(function (global) {
    "use strict";

    function createPersonSearch(options) {
        const doc = options.document || global.document;
        const form = options.form;
        const input = options.input;
        const results = options.results;
        const endpoint = options.endpoint;
        const noMatchesLabel = options.noMatchesLabel || "";
        const showAllLabel = options.showAllLabel || "";
        const location = options.location || global.location;
        const debounceMs = (
            options.debounceMs === undefined ? 150 : options.debounceMs
        );
        let timer = null;
        let controller = null;
        let sequence = 0;
        let matches = [];
        let activeIndex = -1;
        let displayedQuery = "";

        function hideList() {
            results.hidden = true;
            input.setAttribute("aria-expanded", "false");
            input.removeAttribute("aria-activedescendant");
            results.innerHTML = "";
            activeIndex = -1;
        }

        function cancelPending() {
            if (timer !== null) {
                global.clearTimeout(timer);
                timer = null;
            }
            if (controller !== null) {
                controller.abort();
                controller = null;
            }
            sequence += 1;
        }

        function close() {
            cancelPending();
            hideList();
        }

        function optionCount() {
            return matches.length + 1;
        }

        function chooseOption(option) {
            if (option.kind === "all") {
                const url = new URL(form.action, location.href);
                url.searchParams.set("q", option.query);
                location.assign(url.toString());
                return;
            }
            const event = new CustomEvent("lineage:person-chosen", {
                detail: { id: option.person.id, url: option.person.url },
                cancelable: true,
            });
            const proceed = doc.dispatchEvent(event);
            if (proceed) {
                location.assign(option.person.url);
            }
        }

        function chooseActive() {
            if (activeIndex < 0 || activeIndex >= optionCount()) {
                return;
            }
            const option = (
                activeIndex < matches.length
                    ? { kind: "person", person: matches[activeIndex] }
                    : { kind: "all", query: displayedQuery }
            );
            close();
            input.value = "";
            chooseOption(option);
        }

        function renderList() {
            results.innerHTML = "";
            input.setAttribute("aria-expanded", "true");
            results.hidden = false;
            if (!matches.length) {
                const empty = doc.createElement("li");
                empty.className = "person-search-empty";
                empty.textContent = noMatchesLabel;
                results.appendChild(empty);
            }
            let activeOption = null;
            matches.forEach(function (person, index) {
                const option = doc.createElement("li");
                option.id = results.id + "-option-" + index;
                option.className = (
                    "person-search-result"
                    + (index === activeIndex ? " is-active" : "")
                );
                option.setAttribute("role", "option");
                option.setAttribute(
                    "aria-selected",
                    index === activeIndex ? "true" : "false"
                );
                const name = doc.createElement("span");
                name.textContent = person.name;
                const dates = doc.createElement("span");
                dates.className = "person-search-dates";
                dates.textContent = person.dates || "";
                option.appendChild(name);
                option.appendChild(dates);
                option.addEventListener("mousedown", function (event) {
                    event.preventDefault();
                });
                option.addEventListener("click", function () {
                    activeIndex = index;
                    chooseActive();
                });
                if (index === activeIndex) {
                    activeOption = option;
                }
                results.appendChild(option);
            });
            const allIndex = matches.length;
            const allOption = doc.createElement("li");
            allOption.id = results.id + "-option-" + allIndex;
            allOption.className = (
                "person-search-result person-search-all"
                + (allIndex === activeIndex ? " is-active" : "")
            );
            allOption.setAttribute("role", "option");
            allOption.setAttribute(
                "aria-selected",
                allIndex === activeIndex ? "true" : "false"
            );
            allOption.textContent = showAllLabel;
            allOption.addEventListener("mousedown", function (event) {
                event.preventDefault();
            });
            allOption.addEventListener("click", function () {
                activeIndex = allIndex;
                chooseActive();
            });
            if (allIndex === activeIndex) {
                activeOption = allOption;
            }
            results.appendChild(allOption);
            if (activeOption) {
                input.setAttribute("aria-activedescendant", activeOption.id);
                activeOption.scrollIntoView({ block: "nearest" });
            } else {
                input.removeAttribute("aria-activedescendant");
            }
        }

        function handleResponse(value, requestId, data) {
            if (requestId !== sequence) {
                return;
            }
            controller = null;
            displayedQuery = value;
            matches = Array.isArray(data.results) ? data.results : [];
            activeIndex = 0;
            renderList();
        }

        function handleError(requestId, error) {
            if (requestId !== sequence) {
                return;
            }
            if (error && error.name === "AbortError") {
                return;
            }
            controller = null;
            displayedQuery = input.value.trim();
            matches = [];
            activeIndex = 0;
            renderList();
        }

        function requestResults(value) {
            const requestId = ++sequence;
            if (controller !== null) {
                controller.abort();
            }
            controller = new AbortController();
            const requestController = controller;
            const url = new URL(endpoint, location.href);
            url.searchParams.set("q", value);
            global
                .fetch(url.toString(), {
                    headers: { "X-Requested-With": "XMLHttpRequest" },
                    signal: requestController.signal,
                })
                .then(function (response) {
                    if (!response.ok) {
                        throw new Error(
                            "Failed to search people: " + response.status
                        );
                    }
                    return response.json();
                })
                .then(function (data) {
                    handleResponse(value, requestId, data);
                })
                .catch(function (error) {
                    handleError(requestId, error);
                });
        }

        function handleInput() {
            const value = input.value.trim();
            close();
            if (!value) {
                return;
            }
            timer = global.setTimeout(function () {
                timer = null;
                requestResults(value);
            }, debounceMs);
        }

        function handleKeydown(event) {
            if (results.hidden) {
                return;
            }
            if (event.key === "ArrowDown") {
                event.preventDefault();
                activeIndex = Math.min(activeIndex + 1, optionCount() - 1);
                renderList();
            } else if (event.key === "ArrowUp") {
                event.preventDefault();
                activeIndex = Math.max(activeIndex - 1, 0);
                renderList();
            } else if (event.key === "Enter") {
                event.preventDefault();
                chooseActive();
            } else if (event.key === "Escape") {
                close();
            }
        }

        function handleSubmit(event) {
            if (input.value.trim() === "" || results.hidden) {
                return;
            }
            event.preventDefault();
            chooseActive();
        }

        input.addEventListener("input", handleInput);
        input.addEventListener("keydown", handleKeydown);
        form.addEventListener("submit", handleSubmit);
        form.addEventListener("focusout", function (event) {
            if (!form.contains(event.relatedTarget)) {
                close();
            }
        });
        doc.addEventListener("pointerdown", function (event) {
            if (!form.contains(event.target)) {
                close();
            }
        });

        return { close: close };
    }

    const api = { createPersonSearch: createPersonSearch };
    if (typeof module !== "undefined" && module.exports) {
        module.exports = api;
    }
    global.LineagePersonSearch = api;

    if (typeof document !== "undefined") {
        const form = document.getElementById("person-search-form");
        const input = document.getElementById("person-search");
        const results = document.getElementById("person-search-results");
        if (form && input && results) {
            createPersonSearch({
                document: document,
                form: form,
                input: input,
                results: results,
                endpoint: form.dataset.searchUrl,
                noMatchesLabel: form.dataset.noMatches,
                showAllLabel: form.dataset.showAll,
                location: global.location,
            });
        }
    }
})(typeof globalThis !== "undefined" ? globalThis : this);
