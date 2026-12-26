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
        doc.addEventListener(
            "close",
            function (event) {
                const target = event.target;
                if (
                    openInstance !== null
                    && target
                    && typeof target.contains === "function"
                    && target.contains(openInstance.container)
                ) {
                    openInstance.close();
                }
            },
            true
        );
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
        button.setAttribute("aria-invalid", select.getAttribute("aria-invalid") || "false");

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
        const describedByIds = new Set();
        [select.getAttribute("aria-describedby"), error.id].forEach(function (ids) {
            (ids || "").split(/\s+/).filter(Boolean).forEach(function (id) {
                describedByIds.add(id);
            });
        });
        button.setAttribute("aria-describedby", Array.from(describedByIds).join(" "));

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
        let openListeners = null;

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

        function viewportBounds(view) {
            const visualViewport = view.visualViewport;
            if (
                visualViewport
                && typeof visualViewport.width === "number"
                && typeof visualViewport.height === "number"
            ) {
                const left = typeof visualViewport.offsetLeft === "number"
                    ? visualViewport.offsetLeft
                    : 0;
                const top = typeof visualViewport.offsetTop === "number"
                    ? visualViewport.offsetTop
                    : 0;
                return {
                    left: left,
                    top: top,
                    right: left + visualViewport.width,
                    bottom: top + visualViewport.height,
                    width: visualViewport.width,
                    height: visualViewport.height,
                };
            }
            return {
                left: 0,
                top: 0,
                right: view.innerWidth,
                bottom: view.innerHeight,
                width: view.innerWidth,
                height: view.innerHeight,
            };
        }

        function triggerIsVisible() {
            const view = doc.defaultView;
            if (
                !view
                || typeof button.getBoundingClientRect !== "function"
            ) {
                return true;
            }
            const rect = button.getBoundingClientRect();
            let left = 0;
            let top = 0;
            let right = view.innerWidth;
            let bottom = view.innerHeight;
            let node = button.parentNode;
            while (node && node !== doc && node !== doc.body && node !== doc.documentElement) {
                if (typeof view.getComputedStyle === "function" && typeof node.getBoundingClientRect === "function") {
                    const style = view.getComputedStyle(node);
                    const overflowX = style.overflowX || style.overflow || "";
                    const overflowY = style.overflowY || style.overflow || "";
                    if (overflowX && overflowX !== "visible") {
                        const bounds = node.getBoundingClientRect();
                        left = Math.max(left, bounds.left);
                        right = Math.min(right, bounds.right);
                    }
                    if (overflowY && overflowY !== "visible") {
                        const bounds = node.getBoundingClientRect();
                        top = Math.max(top, bounds.top);
                        bottom = Math.min(bottom, bounds.bottom);
                    }
                }
                node = node.parentNode;
            }
            return (
                rect.right > left
                && rect.left < right
                && rect.bottom > top
                && rect.top < bottom
            );
        }

        function positionPopup() {
            const view = doc.defaultView;
            if (
                !view
                || typeof button.getBoundingClientRect !== "function"
                || typeof popup.getBoundingClientRect !== "function"
            ) {
                return;
            }
            const rect = button.getBoundingClientRect();
            const bounds = viewportBounds(view);
            const margin = 8;
            const gap = 2;
            const minLeft = bounds.left + margin;
            const maxRight = bounds.right - margin;
            const minTop = bounds.top + margin;
            const maxBottom = bounds.bottom - margin;
            const width = Math.max(0, Math.min(rect.width, maxRight - minLeft));
            const left = Math.min(
                Math.max(rect.left, minLeft),
                Math.max(minLeft, maxRight - width)
            );
            popup.style.position = "fixed";
            popup.style.left = left + "px";
            popup.style.width = width + "px";
            popup.style.maxHeight = "none";
            popup.style.top = "0px";
            const popupHeight = popup.getBoundingClientRect().height;
            let maxHeight;
            let top;
            if (rect.top < minTop) {
                maxHeight = Math.max(0, maxBottom - minTop);
                top = minTop;
            } else if (rect.bottom > maxBottom) {
                maxHeight = Math.max(0, maxBottom - minTop);
                top = maxBottom - Math.min(popupHeight, maxHeight);
            } else {
                const spaceBelow = maxBottom - rect.bottom - gap;
                const spaceAbove = rect.top - minTop - gap;
                if (spaceBelow < popupHeight && spaceAbove > spaceBelow) {
                    const height = Math.max(0, Math.min(popupHeight, spaceAbove));
                    maxHeight = Math.max(0, spaceAbove);
                    top = Math.max(minTop, rect.top - height - gap);
                } else {
                    maxHeight = Math.max(0, spaceBelow);
                    top = rect.bottom + gap;
                }
            }
            popup.style.maxHeight = maxHeight + "px";
            popup.style.top = top + "px";
        }

        function closeIfTriggerHidden() {
            if (!triggerIsVisible()) {
                const hadFocus = doc.activeElement && popup.contains(doc.activeElement);
                close();
                if (hadFocus) {
                    button.focus({ preventScroll: true });
                }
                return true;
            }
            return false;
        }

        function handleScroll() {
            if (!isOpen || closeIfTriggerHidden()) {
                return;
            }
            positionPopup();
        }

        function handleResize() {
            if (isOpen) {
                positionPopup();
            }
        }

        function handleKeydown(event) {
            if (!isOpen || event.key !== "Escape") {
                return;
            }
            event.preventDefault();
            event.stopPropagation();
            close();
            button.focus();
        }

        function addOpenListeners() {
            if (openListeners !== null) {
                return;
            }
            const view = doc.defaultView;
            const visualViewport = view && view.visualViewport;
            doc.addEventListener("scroll", handleScroll, true);
            doc.addEventListener("keydown", handleKeydown, true);
            if (view && typeof view.addEventListener === "function") {
                view.addEventListener("resize", handleResize);
            }
            if (visualViewport && typeof visualViewport.addEventListener === "function") {
                visualViewport.addEventListener("resize", handleResize);
            }
            openListeners = { view: view, visualViewport: visualViewport };
        }

        function removeOpenListeners() {
            if (openListeners === null) {
                return;
            }
            doc.removeEventListener("scroll", handleScroll, true);
            doc.removeEventListener("keydown", handleKeydown, true);
            if (openListeners.view && typeof openListeners.view.removeEventListener === "function") {
                openListeners.view.removeEventListener("resize", handleResize);
            }
            if (
                openListeners.visualViewport
                && typeof openListeners.visualViewport.removeEventListener === "function"
            ) {
                openListeners.visualViewport.removeEventListener("resize", handleResize);
            }
            openListeners = null;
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
            if (isOpen) {
                positionPopup();
            }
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
            addOpenListeners();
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
            removeOpenListeners();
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
            if (next && (popup.contains(next) || next === button)) {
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
            reposition: positionPopup,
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
