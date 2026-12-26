(function (global) {
    "use strict";

    const upgraded = new WeakSet();
    const documentsWithListener = new WeakSet();
    let openInstance = null;
    let generatedId = 0;

    function normalizeForFilter(value) {
        return value.toLowerCase().replace(/ς/g, "σ");
    }

    function installDocumentListener(doc) {
        if (documentsWithListener.has(doc)) {
            return;
        }
        documentsWithListener.add(doc);
        doc.addEventListener("click", function (event) {
            if (
                openInstance !== null
                && !openInstance.container.contains(event.target)
            ) {
                openInstance.close();
            }
        });
    }

    function createPersonSelect(select) {
        const doc = select.ownerDocument || global.document;
        const baseId = select.id || "person-select-" + (++generatedId);
        const container = doc.createElement("div");
        container.className = "person-select";

        const button = doc.createElement("button");
        button.id = baseId + "-trigger";
        button.type = "button";
        button.className = "person-select-button";
        button.setAttribute("aria-haspopup", "listbox");
        button.setAttribute("aria-expanded", "false");
        button.setAttribute("aria-invalid", "false");

        const label = select.id
            ? doc.querySelector('label[for="' + select.id + '"]')
            : null;
        if (label) {
            if (!label.id) {
                label.id = baseId + "-label";
            }
            label.setAttribute("for", button.id);
            button.setAttribute(
                "aria-labelledby",
                label.id + " " + button.id
            );
        }

        const error = doc.createElement("p");
        error.id = baseId + "-error";
        error.className = "person-select-error";
        error.hidden = true;
        error.setAttribute("role", "alert");
        button.setAttribute("aria-describedby", error.id);

        const popup = doc.createElement("div");
        popup.className = "person-select-popup";
        popup.hidden = true;

        const filter = doc.createElement("input");
        filter.type = "search";
        filter.className = "person-select-filter";
        filter.autocomplete = "off";
        filter.setAttribute("role", "combobox");
        filter.setAttribute("aria-expanded", "false");
        filter.setAttribute("aria-activedescendant", "");
        if (label) {
            filter.setAttribute("aria-label", label.textContent.trim());
        }

        const list = doc.createElement("ul");
        list.id = baseId + "-options";
        list.className = "person-select-options";
        list.setAttribute("role", "listbox");
        filter.setAttribute("aria-controls", list.id);
        popup.appendChild(filter);
        popup.appendChild(list);

        let isOpen = false;
        let entries = [];
        let visibleEntries = [];
        let activeIndex = -1;

        function selectedOption() {
            if (select.selectedIndex < 0) {
                return null;
            }
            return select.options[select.selectedIndex] || null;
        }

        function updateButtonLabel() {
            const option = selectedOption();
            button.textContent = option ? option.textContent : "";
        }

        function clearActive() {
            entries.forEach(function (entry) {
                entry.button.classList.remove("is-active");
                entry.item.setAttribute("aria-selected", "false");
            });
            filter.setAttribute("aria-activedescendant", "");
        }

        function setActive(index) {
            activeIndex = index;
            clearActive();
            if (activeIndex < 0 || activeIndex >= visibleEntries.length) {
                return;
            }
            const active = visibleEntries[activeIndex];
            active.button.classList.add("is-active");
            active.item.setAttribute("aria-selected", "true");
            filter.setAttribute("aria-activedescendant", active.item.id);
            active.button.scrollIntoView({ block: "nearest" });
        }

        function applyFilter() {
            const query = normalizeForFilter(filter.value);
            visibleEntries = [];
            entries.forEach(function (entry) {
                const matches = normalizeForFilter(entry.label).includes(query);
                entry.item.hidden = !matches;
                if (matches) {
                    visibleEntries.push(entry);
                }
            });
            setActive(visibleEntries.length ? 0 : -1);
        }

        function buildOptions() {
            list.innerHTML = "";
            entries = [];
            Array.from(select.options).forEach(function (option, index) {
                const item = doc.createElement("li");
                item.id = list.id + "-option-" + index;
                item.className = "person-select-option";
                item.setAttribute("role", "option");
                item.setAttribute("aria-selected", "false");
                const optionButton = doc.createElement("button");
                optionButton.type = "button";
                optionButton.className = "person-select-option-button";
                optionButton.tabIndex = -1;
                optionButton.textContent = option.textContent;
                item.appendChild(optionButton);
                list.appendChild(item);
                entries.push({
                    option: option,
                    index: index,
                    item: item,
                    button: optionButton,
                    label: option.textContent,
                });
            });
        }

        function clearError() {
            error.hidden = true;
            error.textContent = "";
            button.setAttribute("aria-invalid", "false");
        }

        function showError() {
            error.textContent = (
                select.validationMessage || "Please select a person."
            );
            error.hidden = false;
            button.setAttribute("aria-invalid", "true");
        }

        function choose(entry) {
            select.selectedIndex = entry.index;
            clearError();
            updateButtonLabel();
            select.dispatchEvent(new global.Event("change", { bubbles: true }));
            close();
            button.focus();
        }

        function open() {
            if (isOpen) {
                return;
            }
            if (openInstance !== null) {
                openInstance.close();
            }
            buildOptions();
            filter.value = "";
            popup.hidden = false;
            isOpen = true;
            openInstance = instance;
            button.setAttribute("aria-expanded", "true");
            filter.setAttribute("aria-expanded", "true");
            applyFilter();
            const current = selectedOption();
            const currentIndex = visibleEntries.findIndex(function (entry) {
                return entry.option === current;
            });
            if (currentIndex >= 0) {
                setActive(currentIndex);
            }
            filter.focus();
        }

        function close() {
            if (!isOpen) {
                return;
            }
            popup.hidden = true;
            isOpen = false;
            if (openInstance === instance) {
                openInstance = null;
            }
            button.setAttribute("aria-expanded", "false");
            filter.setAttribute("aria-expanded", "false");
            filter.setAttribute("aria-activedescendant", "");
            list.innerHTML = "";
            entries = [];
            visibleEntries = [];
            activeIndex = -1;
        }

        button.addEventListener("click", function () {
            if (isOpen) {
                close();
            } else {
                open();
            }
        });

        button.addEventListener("keydown", function (event) {
            if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                event.preventDefault();
                open();
            }
        });

        filter.addEventListener("input", function () {
            applyFilter();
        });

        select.addEventListener("invalid", function (event) {
            event.preventDefault();
            showError();
            button.focus();
        });

        select.addEventListener("change", clearError);

        container.addEventListener("focusout", function (event) {
            if (!isOpen) {
                return;
            }
            const next = event.relatedTarget;
            if (next && popup.contains(next)) {
                return;
            }
            close();
        });

        filter.addEventListener("keydown", function (event) {
            if (event.key === "ArrowDown") {
                event.preventDefault();
                if (visibleEntries.length) {
                    setActive(Math.min(activeIndex + 1, visibleEntries.length - 1));
                }
            } else if (event.key === "ArrowUp") {
                event.preventDefault();
                if (visibleEntries.length) {
                    setActive(Math.max(activeIndex - 1, 0));
                }
            } else if (event.key === "Enter") {
                event.preventDefault();
                if (activeIndex >= 0 && activeIndex < visibleEntries.length) {
                    choose(visibleEntries[activeIndex]);
                }
            } else if (event.key === "Escape") {
                event.preventDefault();
                close();
                button.focus();
            }
        });

        list.addEventListener("click", function (event) {
            const optionButton = event.target.closest(
                ".person-select-option-button"
            );
            if (!optionButton) {
                return;
            }
            const entry = visibleEntries.find(function (candidate) {
                return candidate.button === optionButton;
            });
            if (entry) {
                choose(entry);
            }
        });

        select.parentNode.insertBefore(container, select);
        container.appendChild(select);
        container.appendChild(button);
        container.appendChild(error);
        container.appendChild(popup);
        select.hidden = true;
        updateButtonLabel();
        installDocumentListener(doc);

        const instance = {
            container: container,
            open: open,
            close: close,
        };
        return instance;
    }

    function init(root) {
        const selects = [];
        if (root.matches && root.matches("select[data-person-select]")) {
            selects.push(root);
        }
        if (root.querySelectorAll) {
            root.querySelectorAll("select[data-person-select]").forEach(
                function (select) {
                    selects.push(select);
                }
            );
        }
        selects.forEach(function (select) {
            if (upgraded.has(select)) {
                return;
            }
            upgraded.add(select);
            createPersonSelect(select);
        });
    }

    const api = { init: init };
    if (typeof module !== "undefined" && module.exports) {
        module.exports = api;
    }
    global.LineagePersonSelect = api;

    if (typeof document !== "undefined") {
        if (document.readyState === "loading") {
            document.addEventListener("DOMContentLoaded", function () {
                init(document);
            });
        } else {
            init(document);
        }
    }
})(typeof globalThis !== "undefined" ? globalThis : this);
