(function () {
    "use strict";

    const viewer = document.querySelector("[data-fan-viewer]");
    if (!viewer) {
        return;
    }
    const viewport = viewer.querySelector(".fan-viewport");
    const stage = viewer.querySelector(".fan-stage");
    const svg = viewer.querySelector(".fan-svg");
    if (!viewport || !stage || !svg) {
        return;
    }

    const worldSize = svg.offsetWidth || 760;
    const MIN_SCALE = 0.18;
    const MAX_SCALE = 2.6;
    const view = { x: 0, y: 0, scale: 1 };
    let userAdjusted = false;
    let suppressClick = false;
    let gestureMoved = false;
    const pointers = new Map();
    let dragStart = null;

    function applyTransform() {
        stage.style.transform = (
            "translate(" + view.x.toFixed(1) + "px,"
            + view.y.toFixed(1) + "px) scale("
            + view.scale.toFixed(4) + ")"
        );
    }

    function fitScale() {
        const scale = Math.min(
            1,
            viewport.clientWidth / worldSize,
            viewport.clientHeight / worldSize
        );
        return Math.max(MIN_SCALE, scale);
    }

    function centerAt(scale) {
        view.scale = scale;
        view.x = (viewport.clientWidth - worldSize * scale) / 2;
        view.y = (viewport.clientHeight - worldSize * scale) / 2;
        applyTransform();
    }

    function resetView() {
        userAdjusted = false;
        centerAt(fitScale());
    }

    function clampScale(scale) {
        return Math.min(MAX_SCALE, Math.max(MIN_SCALE, scale));
    }

    function zoomAt(clientX, clientY, factor) {
        const rect = viewport.getBoundingClientRect();
        const pointerX = clientX - rect.left;
        const pointerY = clientY - rect.top;
        const previousScale = view.scale;
        const nextScale = clampScale(previousScale * factor);
        if (nextScale === previousScale) {
            return;
        }
        const worldX = (pointerX - view.x) / previousScale;
        const worldY = (pointerY - view.y) / previousScale;
        view.scale = nextScale;
        view.x = pointerX - worldX * nextScale;
        view.y = pointerY - worldY * nextScale;
        userAdjusted = true;
        applyTransform();
    }

    function zoomCenter(factor) {
        const rect = viewport.getBoundingClientRect();
        zoomAt(
            rect.left + rect.width / 2,
            rect.top + rect.height / 2,
            factor
        );
    }

    viewer.querySelectorAll("[data-fan-action]").forEach(function (button) {
        button.addEventListener("click", function () {
            const action = button.dataset.fanAction;
            if (action === "zoom-in") {
                zoomCenter(1.35);
            } else if (action === "zoom-out") {
                zoomCenter(1 / 1.35);
            } else if (action === "reset") {
                resetView();
            }
        });
    });

    viewport.addEventListener("pointerdown", function (event) {
        if (event.pointerType === "mouse" && event.button !== 0) {
            return;
        }
        const wasEmpty = pointers.size === 0;
        pointers.set(event.pointerId, {
            x: event.clientX,
            y: event.clientY,
            startX: event.clientX,
            startY: event.clientY,
        });
        if (wasEmpty) {
            gestureMoved = false;
        }
        if (pointers.size === 1) {
            dragStart = {
                x: event.clientX,
                y: event.clientY,
                viewX: view.x,
                viewY: view.y,
            };
        } else {
            dragStart = null;
        }
    });

    viewport.addEventListener("pointermove", function (event) {
        const previous = pointers.get(event.pointerId);
        if (!previous) {
            return;
        }
        if (event.pointerType === "mouse" && event.buttons === 0) {
            endPointer(event);
            return;
        }
        const before = new Map(pointers);
        pointers.set(event.pointerId, {
            x: event.clientX,
            y: event.clientY,
            startX: previous.startX,
            startY: previous.startY,
        });
        if (!gestureMoved) {
            const movedEnough = Array.from(pointers.values()).some(
                function (pointer) {
                    return (
                        Math.hypot(
                            pointer.x - pointer.startX,
                            pointer.y - pointer.startY
                        ) > 4
                    );
                }
            );
            if (!movedEnough) {
                return;
            }
            gestureMoved = true;
            suppressClick = true;
            viewer.classList.add("is-dragging");
            pointers.forEach(function (_pointer, pointerId) {
                viewport.setPointerCapture(pointerId);
            });
        }
        if (pointers.size === 1 && dragStart) {
            const dx = event.clientX - dragStart.x;
            const dy = event.clientY - dragStart.y;
            view.x = dragStart.viewX + dx;
            view.y = dragStart.viewY + dy;
            userAdjusted = true;
            applyTransform();
        } else if (pointers.size === 2) {
            const ids = Array.from(pointers.keys());
            const firstBefore = before.get(ids[0]) || pointers.get(ids[0]);
            const secondBefore = before.get(ids[1]) || pointers.get(ids[1]);
            const firstNow = pointers.get(ids[0]);
            const secondNow = pointers.get(ids[1]);
            const previousDistance = Math.hypot(
                secondBefore.x - firstBefore.x,
                secondBefore.y - firstBefore.y
            );
            const nextDistance = Math.hypot(
                secondNow.x - firstNow.x,
                secondNow.y - firstNow.y
            );
            const previousMid = {
                x: (firstBefore.x + secondBefore.x) / 2,
                y: (firstBefore.y + secondBefore.y) / 2,
            };
            const nextMid = {
                x: (firstNow.x + secondNow.x) / 2,
                y: (firstNow.y + secondNow.y) / 2,
            };
            view.x += nextMid.x - previousMid.x;
            view.y += nextMid.y - previousMid.y;
            if (previousDistance > 0 && nextDistance > 0) {
                zoomAt(nextMid.x, nextMid.y, nextDistance / previousDistance);
            } else {
                applyTransform();
            }
            dragStart = null;
        }
    });

    function endPointer(event) {
        if (!pointers.has(event.pointerId)) {
            return;
        }
        pointers.delete(event.pointerId);
        if (pointers.size === 0) {
            dragStart = null;
            gestureMoved = false;
            viewer.classList.remove("is-dragging");
            if (suppressClick) {
                window.setTimeout(function () {
                    suppressClick = false;
                }, 0);
            }
        } else if (pointers.size === 1) {
            const remaining = Array.from(pointers.values())[0];
            dragStart = {
                x: remaining.x,
                y: remaining.y,
                viewX: view.x,
                viewY: view.y,
            };
        }
    }

    window.addEventListener("pointerup", endPointer, true);
    window.addEventListener("pointercancel", endPointer, true);

    viewport.addEventListener(
        "click",
        function (event) {
            if (suppressClick) {
                event.preventDefault();
                event.stopPropagation();
                suppressClick = false;
            }
        },
        true
    );

    viewport.addEventListener(
        "wheel",
        function (event) {
            event.preventDefault();
            const factor = Math.exp(-event.deltaY * 0.0015);
            zoomAt(event.clientX, event.clientY, factor);
        },
        { passive: false }
    );

    viewport.addEventListener("keydown", function (event) {
        const panStep = 40;
        if (event.key === "ArrowLeft") {
            view.x += panStep;
            userAdjusted = true;
            applyTransform();
            event.preventDefault();
        } else if (event.key === "ArrowRight") {
            view.x -= panStep;
            userAdjusted = true;
            applyTransform();
            event.preventDefault();
        } else if (event.key === "ArrowUp") {
            view.y += panStep;
            userAdjusted = true;
            applyTransform();
            event.preventDefault();
        } else if (event.key === "ArrowDown") {
            view.y -= panStep;
            userAdjusted = true;
            applyTransform();
            event.preventDefault();
        } else if (event.key === "+" || event.key === "=") {
            zoomCenter(1.2);
            event.preventDefault();
        } else if (event.key === "-" || event.key === "_") {
            zoomCenter(1 / 1.2);
            event.preventDefault();
        } else if (event.key === "0") {
            resetView();
            event.preventDefault();
        }
    });

    window.addEventListener("resize", function () {
        if (!userAdjusted) {
            resetView();
        }
    });

    viewer.classList.add("is-ready");
    resetView();
})();
