(function (global) {
    "use strict";

    function bindDialogs(doc) {
        const openers = new WeakMap();

        function focusReturnTarget(opener) {
            const menu = opener.closest("details.menu");
            if (menu) {
                const summary = menu.querySelector("summary");
                if (summary) {
                    return summary;
                }
            }
            return opener;
        }

        function isModeInput(element) {
            return Boolean(
                element
                    && element.classList
                    && element.classList.contains("mode-input")
            );
        }

        function openDialog(dialog, opener) {
            if (dialog.open) {
                return;
            }
            if (opener) {
                openers.set(dialog, focusReturnTarget(opener));
            }
            dialog.showModal();
            if (
                !dialog.contains(doc.activeElement)
                || isModeInput(doc.activeElement)
            ) {
                const focusable = dialog.querySelector(
                    "input:not([type='hidden']):not(.mode-input), select, textarea, button, a[href]"
                );
                if (focusable) {
                    focusable.focus();
                } else {
                    dialog.focus();
                }
            }
        }

        doc.addEventListener("click", function (event) {
            const opener = event.target.closest("[data-dialog-open]");
            if (opener) {
                event.preventDefault();
                const dialog = doc.getElementById(opener.dataset.dialogOpen);
                if (dialog) {
                    const menu = opener.closest("details.menu");
                    if (menu) {
                        menu.open = false;
                    }
                    openDialog(dialog, opener);
                }
                return;
            }
            const closer = event.target.closest("[data-dialog-close]");
            if (closer) {
                const dialog = closer.closest("dialog");
                if (dialog) {
                    dialog.close();
                }
            }
        });

        doc.addEventListener(
            "close",
            function (event) {
                const dialog = event.target;
                if (!dialog || dialog.tagName !== "DIALOG") {
                    return;
                }
                const opener = openers.get(dialog);
                openers.delete(dialog);
                if (opener && opener.isConnected) {
                    opener.focus();
                }
            },
            true
        );

        Array.from(doc.querySelectorAll("dialog[data-dialog-autoshow]")).forEach(
            function (dialog) {
                if (dialog.open) {
                    return;
                }
                const opener = doc.querySelector(
                    '[data-dialog-open="' + dialog.id + '"]'
                );
                openDialog(dialog, opener);
            }
        );

        return { openDialog: openDialog };
    }

    const api = { bindDialogs: bindDialogs };
    if (typeof module !== "undefined" && module.exports) {
        module.exports = api;
    }
    global.LineageDialogs = api;

    if (typeof document !== "undefined") {
        if (document.readyState === "loading") {
            document.addEventListener("DOMContentLoaded", function () {
                bindDialogs(document);
            });
        } else {
            bindDialogs(document);
        }
    }
})(typeof globalThis !== "undefined" ? globalThis : this);
