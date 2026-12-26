(function (global) {
    "use strict";

    function openMenus(doc) {
        return Array.from(doc.querySelectorAll("details.menu[open]"));
    }

    function bindDocument(doc) {
        doc.addEventListener("click", function (event) {
            openMenus(doc).forEach(function (menu) {
                if (!menu.contains(event.target)) {
                    menu.open = false;
                }
            });
        });
        doc.addEventListener("keydown", function (event) {
            if (event.key !== "Escape") {
                return;
            }
            const open = openMenus(doc);
            if (open.length === 0) {
                return;
            }
            const menu = open[0];
            event.preventDefault();
            menu.open = false;
            const button = menu.querySelector("summary");
            if (button) {
                button.focus();
            }
        });
    }

    const api = { bindDocument: bindDocument };
    if (typeof module !== "undefined" && module.exports) {
        module.exports = api;
    }
    global.LineageMenu = api;

    if (typeof document !== "undefined") {
        bindDocument(document);
    }
})(typeof globalThis !== "undefined" ? globalThis : this);
