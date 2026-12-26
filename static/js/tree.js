(function () {
    "use strict";

    const canvas = document.getElementById("tree-canvas");
    const world = document.getElementById("tree-world");
    const edgesSvg = document.getElementById("tree-edges");
    const nodesContainer = document.getElementById("tree-nodes");
    const panelContent = document.getElementById("tree-panel-content");
    const searchForm = document.getElementById("tree-search-form");
    const searchInput = document.getElementById("tree-search");
    const searchResults = document.getElementById("tree-search-results");
    const dataElement = document.getElementById("tree-data");
    const labelsElement = document.getElementById("tree-labels");
    if (!canvas || !world || !edgesSvg || !nodesContainer || !dataElement) {
        return;
    }

    const data = JSON.parse(dataElement.textContent);
    const labels = JSON.parse(labelsElement.textContent || "{}");
    const people = data.people;
    if (!people.length) {
        return;
    }
    const profilePanel = globalThis.LineageProfilePanel.createProfilePanelLoader({
        panelContent: panelContent,
        labels: labels,
        urlTemplate: canvas.dataset.panelUrl,
        onLoad: function () {
            globalThis.LineagePersonSelect.init(panelContent);
        },
    });

    const SVG_NS = "http://www.w3.org/2000/svg";
    const NODE_WIDTH = 216;
    const NODE_HEIGHT = 48;
    const NODE_GAP = 20;
    const BLOCK_GAP = 44;
    const ROW_GAP = 92;
    const ROW_HEIGHT = NODE_HEIGHT + ROW_GAP;
    const MIN_SCALE = 0.35;
    const MAX_SCALE = 2.4;

    const peopleById = new Map(people.map(function (person) {
        return [person.id, person];
    }));
    const normalizedNames = new Map(people.map(function (person) {
        return [person.id, normalize(person.name)];
    }));
    const parentsByChild = new Map();
    const childrenByParent = new Map();
    const partnersByPerson = new Map();
    const partnershipPairs = [];
    const partnershipKeys = new Set();

    function addToMap(map, key, value) {
        if (!map.has(key)) {
            map.set(key, []);
        }
        const list = map.get(key);
        if (!list.includes(value)) {
            list.push(value);
        }
    }

    data.parents.forEach(function (pair) {
        const parent = pair[0];
        const child = pair[1];
        if (!peopleById.has(parent) || !peopleById.has(child)) {
            return;
        }
        addToMap(parentsByChild, child, parent);
        addToMap(childrenByParent, parent, child);
    });

    data.partnerships.forEach(function (pair) {
        const first = pair[0];
        const second = pair[1];
        if (!peopleById.has(first) || !peopleById.has(second)) {
            return;
        }
        addToMap(partnersByPerson, first, second);
        addToMap(partnersByPerson, second, first);
        const key = [first, second].sort().join("\u0000");
        if (!partnershipKeys.has(key)) {
            partnershipKeys.add(key);
            partnershipPairs.push([first, second]);
        }
    });

    function parentsOf(id) {
        return parentsByChild.get(id) || [];
    }

    function childrenOf(id) {
        return childrenByParent.get(id) || [];
    }

    function partnersOf(id) {
        return partnersByPerson.get(id) || [];
    }

    function normalize(text) {
        return text
            .normalize("NFD")
            .replace(/[\u0300-\u036f]/g, "")
            .toLowerCase()
            .replace(/ς/g, "σ");
    }

    let focusId = canvas.dataset.focus;
    if (!peopleById.has(focusId)) {
        focusId = people[0].id;
    }
    let selectedId = focusId;
    let expandedUp = new Set([focusId]);
    let expandedDown = new Set([focusId]);
    let visible = new Set();
    let layout = null;
    let view = { x: 0, y: 0, scale: 1 };
    let searchMatches = [];
    let activeSearchIndex = -1;

    function computeVisible() {
        const result = new Set([focusId]);
        let changed = true;
        while (changed) {
            changed = false;
            const add = function (id) {
                if (id && peopleById.has(id) && !result.has(id)) {
                    result.add(id);
                    changed = true;
                }
            };
            Array.from(result).forEach(function (id) {
                const showPartners = (
                    id === focusId
                    || expandedUp.has(id)
                    || expandedDown.has(id)
                );
                if (showPartners) {
                    partnersOf(id).forEach(add);
                }
                if (expandedUp.has(id)) {
                    const parents = parentsOf(id);
                    parents.forEach(add);
                    parents.forEach(function (parent) {
                        childrenOf(parent).forEach(add);
                    });
                }
                if (expandedDown.has(id)) {
                    childrenOf(id).forEach(add);
                }
            });
        }
        return result;
    }

    function hasHiddenUp(id) {
        const parents = parentsOf(id);
        if (parents.some(function (parent) { return !visible.has(parent); })) {
            return true;
        }
        return parents.some(function (parent) {
            return childrenOf(parent).some(function (child) {
                return !visible.has(child);
            });
        });
    }

    function hasHiddenDown(id) {
        return childrenOf(id).some(function (child) {
            return !visible.has(child);
        });
    }

    function orderBlock(group) {
        if (group.length === 1) {
            return group;
        }
        const groupSet = new Set(group);
        function sameLevelPartners(id) {
            return partnersOf(id).filter(function (partner) {
                return groupSet.has(partner);
            });
        }
        let hub = group.includes(focusId) ? focusId : group[0];
        if (hub !== focusId) {
            let best = -1;
            group.forEach(function (id) {
                const degree = sameLevelPartners(id).length;
                if (degree > best || (degree === best && id < hub)) {
                    best = degree;
                    hub = id;
                }
            });
        }
        const seen = new Set([hub]);
        const queue = [hub];
        const others = [];
        while (queue.length) {
            const current = queue.shift();
            sameLevelPartners(current).forEach(function (partner) {
                if (!seen.has(partner)) {
                    seen.add(partner);
                    others.push(partner);
                    queue.push(partner);
                }
            });
        }
        group.forEach(function (id) {
            if (!seen.has(id)) {
                others.push(id);
            }
        });
        const left = [];
        const right = [];
        others.forEach(function (id, index) {
            if (index % 2 === 0) {
                right.push(id);
            } else {
                left.push(id);
            }
        });
        return left.reverse().concat([hub], right);
    }

    function computeLayout(currentVisible) {
        const levels = new Map();
        const queue = [focusId];
        levels.set(focusId, 0);
        function assign(id, level) {
            if (!currentVisible.has(id) || levels.has(id)) {
                return;
            }
            levels.set(id, level);
            queue.push(id);
        }
        while (queue.length) {
            const id = queue.shift();
            const level = levels.get(id);
            parentsOf(id).forEach(function (parent) {
                assign(parent, level - 1);
            });
            childrenOf(id).forEach(function (child) {
                assign(child, level + 1);
            });
            partnersOf(id).forEach(function (partner) {
                assign(partner, level);
            });
        }
        currentVisible.forEach(function (id) {
            if (!levels.has(id)) {
                levels.set(id, 0);
            }
        });

        const rowMap = new Map();
        levels.forEach(function (level, id) {
            if (!rowMap.has(level)) {
                rowMap.set(level, []);
            }
            rowMap.get(level).push(id);
        });
        const sortedLevels = Array.from(rowMap.keys()).sort(function (a, b) {
            return a - b;
        });

        const blocksByLevel = new Map();
        const blockByPerson = new Map();
        const offsetByPerson = new Map();
        sortedLevels.forEach(function (level) {
            const members = rowMap.get(level);
            const parentUf = new Map();
            members.forEach(function (id) {
                parentUf.set(id, id);
            });
            function find(id) {
                let current = id;
                while (parentUf.get(current) !== current) {
                    parentUf.set(current, parentUf.get(parentUf.get(current)));
                    current = parentUf.get(current);
                }
                return current;
            }
            function union(first, second) {
                const firstRoot = find(first);
                const secondRoot = find(second);
                if (firstRoot !== secondRoot) {
                    parentUf.set(secondRoot, firstRoot);
                }
            }
            partnershipPairs.forEach(function (pair) {
                const first = pair[0];
                const second = pair[1];
                if (
                    currentVisible.has(first)
                    && currentVisible.has(second)
                    && levels.get(first) === level
                    && levels.get(second) === level
                ) {
                    union(first, second);
                }
            });
            const groups = new Map();
            members.forEach(function (id) {
                const root = find(id);
                if (!groups.has(root)) {
                    groups.set(root, []);
                }
                groups.get(root).push(id);
            });
            const rowBlocks = [];
            groups.forEach(function (group) {
                const ordered = orderBlock(group);
                const block = {
                    level: level,
                    people: ordered,
                    center: 0,
                    halfWidth: (
                        ordered.length * NODE_WIDTH
                        + (ordered.length - 1) * NODE_GAP
                    ) / 2,
                    orderKey: ordered.join(","),
                };
                rowBlocks.push(block);
                const startOffset = -(
                    (ordered.length - 1) * (NODE_WIDTH + NODE_GAP)
                ) / 2;
                ordered.forEach(function (id, index) {
                    blockByPerson.set(id, block);
                    offsetByPerson.set(
                        id,
                        startOffset + index * (NODE_WIDTH + NODE_GAP)
                    );
                });
            });
            blocksByLevel.set(level, rowBlocks);
        });

        function nodeX(id) {
            return blockByPerson.get(id).center + offsetByPerson.get(id);
        }

        function desiredCenter(block, positionedLevels) {
            let sum = 0;
            let count = 0;
            block.people.forEach(function (id) {
                parentsOf(id).forEach(function (parent) {
                    if (
                        currentVisible.has(parent)
                        && positionedLevels.has(levels.get(parent))
                    ) {
                        sum += nodeX(parent);
                        count += 1;
                    }
                });
                childrenOf(id).forEach(function (child) {
                    if (
                        currentVisible.has(child)
                        && positionedLevels.has(levels.get(child))
                    ) {
                        sum += nodeX(child);
                        count += 1;
                    }
                });
            });
            if (!count) {
                return null;
            }
            return sum / count;
        }

        function packRow(rowBlocks, desiredFn) {
            if (!rowBlocks.length) {
                return;
            }
            const desired = new Map();
            const known = [];
            rowBlocks.forEach(function (block) {
                const value = desiredFn(block);
                desired.set(block, value);
                if (value !== null) {
                    known.push(value);
                }
            });
            const fallback = known.length
                ? known.reduce(function (sum, value) {
                    return sum + value;
                }, 0) / known.length
                : 0;
            rowBlocks.forEach(function (block) {
                if (desired.get(block) === null) {
                    desired.set(block, fallback);
                }
            });
            const ordered = rowBlocks.slice().sort(function (a, b) {
                return (
                    desired.get(a) - desired.get(b)
                    || a.orderKey.localeCompare(b.orderKey)
                );
            });
            const centers = ordered.map(function (block) {
                return desired.get(block);
            });
            for (let index = 1; index < ordered.length; index += 1) {
                const minimum = (
                    centers[index - 1]
                    + ordered[index - 1].halfWidth
                    + BLOCK_GAP
                    + ordered[index].halfWidth
                );
                centers[index] = Math.max(centers[index], minimum);
            }
            const desiredSum = ordered.reduce(function (sum, block) {
                return sum + desired.get(block);
            }, 0);
            const centerSum = centers.reduce(function (sum, center) {
                return sum + center;
            }, 0);
            const shift = (desiredSum - centerSum) / ordered.length;
            ordered.forEach(function (block, index) {
                block.center = centers[index] + shift;
            });
        }

        const focusRow = blocksByLevel.get(0) || [];
        packRow(focusRow, function () {
            return 0;
        });
        const positionedLevels = new Set([0]);
        sortedLevels.filter(function (level) {
            return level < 0;
        }).sort(function (a, b) {
            return b - a;
        }).forEach(function (level) {
            packRow(blocksByLevel.get(level), function (block) {
                return desiredCenter(block, positionedLevels);
            });
            positionedLevels.add(level);
        });
        sortedLevels.filter(function (level) {
            return level > 0;
        }).forEach(function (level) {
            packRow(blocksByLevel.get(level), function (block) {
                return desiredCenter(block, positionedLevels);
            });
            positionedLevels.add(level);
        });

        const positions = new Map();
        sortedLevels.forEach(function (level) {
            blocksByLevel.get(level).forEach(function (block) {
                const y = level * ROW_HEIGHT;
                block.people.forEach(function (id) {
                    positions.set(id, { x: nodeX(id), y: y });
                });
            });
        });
        const focusPosition = positions.get(focusId);
        const focusX = focusPosition.x;
        const focusY = focusPosition.y;
        positions.forEach(function (position) {
            position.x -= focusX;
            position.y -= focusY;
        });
        return {
            positions: positions,
            levels: levels,
        };
    }

    function round(value) {
        return Math.round(value * 10) / 10;
    }

    function renderEdges() {
        edgesSvg.innerHTML = "";
        const positions = layout.positions;
        const partnerPaths = [];
        const familyPaths = [];

        partnershipPairs.forEach(function (pair) {
            const first = pair[0];
            const second = pair[1];
            if (!visible.has(first) || !visible.has(second)) {
                return;
            }
            const firstPosition = positions.get(first);
            const secondPosition = positions.get(second);
            if (Math.abs(firstPosition.y - secondPosition.y) > 0.5) {
                return;
            }
            const distance = Math.abs(firstPosition.x - secondPosition.x);
            if (distance <= NODE_WIDTH + NODE_GAP + 2) {
                const leftPosition = (
                    firstPosition.x <= secondPosition.x
                        ? firstPosition
                        : secondPosition
                );
                const rightPosition = (
                    firstPosition.x <= secondPosition.x
                        ? secondPosition
                        : firstPosition
                );
                partnerPaths.push(
                    "M" + round(leftPosition.x + NODE_WIDTH / 2)
                    + "," + round(leftPosition.y)
                    + " H" + round(rightPosition.x - NODE_WIDTH / 2)
                );
            } else {
                const railY = (
                    Math.min(firstPosition.y, secondPosition.y)
                    - NODE_HEIGHT / 2
                    - 12
                );
                partnerPaths.push(
                    "M" + round(firstPosition.x)
                    + "," + round(firstPosition.y - NODE_HEIGHT / 2)
                    + " V" + round(railY)
                    + " H" + round(secondPosition.x)
                    + " V" + round(secondPosition.y - NODE_HEIGHT / 2)
                );
            }
        });

        const groups = new Map();
        Array.from(visible).forEach(function (child) {
            const parents = parentsOf(child).filter(function (parent) {
                return visible.has(parent);
            });
            if (!parents.length) {
                return;
            }
            const sortedParents = parents.slice().sort(function (a, b) {
                return positions.get(a).x - positions.get(b).x
                    || a.localeCompare(b);
            });
            const key = sortedParents.join("\u0000");
            if (!groups.has(key)) {
                groups.set(key, { parents: sortedParents, children: [] });
            }
            groups.get(key).children.push(child);
        });

        groups.forEach(function (group) {
            const parents = group.parents;
            const children = group.children.filter(function (child) {
                return visible.has(child);
            });
            if (!children.length) {
                return;
            }
            const parentPositions = parents.map(function (parent) {
                return positions.get(parent);
            });
            const parentBottom = parentPositions[0].y + NODE_HEIGHT / 2;
            const parentXs = parentPositions.map(function (position) {
                return position.x;
            });
            let anchorX;
            let anchorY;
            let familyPath = "";
            const pairKey = parents.length === 2
                ? parents.slice().sort().join("\u0000")
                : "";
            const adjacentPartners = (
                parents.length === 2
                && partnershipKeys.has(pairKey)
                && Math.abs(parentXs[0] - parentXs[1])
                    <= NODE_WIDTH + NODE_GAP + 2
            );
            if (adjacentPartners) {
                anchorX = (parentXs[0] + parentXs[1]) / 2;
                anchorY = parentPositions[0].y;
            } else {
                anchorX = parentXs.reduce(function (sum, value) {
                    return sum + value;
                }, 0) / parentXs.length;
                anchorY = parents.length > 1
                    ? parentBottom + 16
                    : parentBottom;
                parentXs.forEach(function (x) {
                    familyPath += (
                        "M" + round(x) + "," + round(parentBottom)
                        + " V" + round(anchorY) + " "
                    );
                });
                if (parents.length > 1) {
                    familyPath += (
                        "M" + round(Math.min.apply(null, parentXs))
                        + "," + round(anchorY)
                        + " H" + round(Math.max.apply(null, parentXs)) + " "
                    );
                }
            }
            const childPositions = children.map(function (child) {
                return positions.get(child);
            });
            const childTops = childPositions.map(function (position) {
                return position.y - NODE_HEIGHT / 2;
            });
            const barY = Math.min.apply(null, childTops) - 18;
            const childXs = childPositions.map(function (position) {
                return position.x;
            });
            familyPath += (
                "M" + round(anchorX) + "," + round(anchorY)
                + " V" + round(barY) + " "
            );
            if (children.length > 1) {
                familyPath += (
                    "M" + round(Math.min.apply(null, childXs))
                    + "," + round(barY)
                    + " H" + round(Math.max.apply(null, childXs)) + " "
                );
            }
            childXs.forEach(function (x, index) {
                familyPath += (
                    "M" + round(x) + "," + round(barY)
                    + " V" + round(childTops[index]) + " "
                );
            });
            familyPaths.push(familyPath);
        });

        if (partnerPaths.length) {
            const path = document.createElementNS(SVG_NS, "path");
            path.setAttribute("d", partnerPaths.join(" "));
            path.setAttribute("class", "tree-edge tree-edge-partner");
            edgesSvg.appendChild(path);
        }
        if (familyPaths.length) {
            const path = document.createElementNS(SVG_NS, "path");
            path.setAttribute("d", familyPaths.join(" "));
            path.setAttribute("class", "tree-edge");
            edgesSvg.appendChild(path);
        }
    }

    function renderNodes() {
        nodesContainer.innerHTML = "";
        visible.forEach(function (id) {
            const person = peopleById.get(id);
            const position = layout.positions.get(id);
            const wrapper = document.createElement("div");
            wrapper.className = "tree-node-wrapper";
            wrapper.style.left = round(position.x) + "px";
            wrapper.style.top = round(position.y) + "px";

            const node = document.createElement("button");
            node.type = "button";
            node.className = "tree-node";
            if (id === selectedId) {
                node.classList.add("is-selected");
            }
            node.dataset.personId = id;
            node.setAttribute("aria-pressed", id === selectedId ? "true" : "false");
            const name = document.createElement("span");
            name.className = "tree-node-name";
            name.textContent = person.name;
            name.title = person.name;
            const dates = document.createElement("span");
            dates.className = "tree-node-dates";
            dates.textContent = person.dates || "";
            node.appendChild(name);
            node.appendChild(dates);
            wrapper.appendChild(node);

            const showUp = (
                (hasHiddenUp(id) || (expandedUp.has(id) && parentsOf(id).length > 0))
            );
            if (showUp) {
                const expanded = expandedUp.has(id);
                const button = document.createElement("button");
                button.type = "button";
                button.className = "tree-expand tree-expand-up";
                button.dataset.expand = "up";
                button.dataset.personId = id;
                button.textContent = expanded ? "−" : "+";
                button.setAttribute(
                    "aria-label",
                    expanded ? labels.hide_parents : labels.show_parents
                );
                button.title = expanded ? labels.hide_parents : labels.show_parents;
                wrapper.appendChild(button);
            }
            const showDown = (
                hasHiddenDown(id) || (expandedDown.has(id) && childrenOf(id).length > 0)
            );
            if (showDown) {
                const expanded = expandedDown.has(id);
                const button = document.createElement("button");
                button.type = "button";
                button.className = "tree-expand tree-expand-down";
                button.dataset.expand = "down";
                button.dataset.personId = id;
                button.textContent = expanded ? "−" : "+";
                button.setAttribute(
                    "aria-label",
                    expanded ? labels.hide_children : labels.show_children
                );
                button.title = expanded ? labels.hide_children : labels.show_children;
                wrapper.appendChild(button);
            }
            nodesContainer.appendChild(wrapper);
        });
    }

    function render() {
        renderEdges();
        renderNodes();
    }

    function applyTransform() {
        world.style.transform = (
            "translate(" + round(view.x) + "px," + round(view.y)
            + "px) scale(" + round(view.scale * 1000) / 1000 + ")"
        );
    }

    function canvasSize() {
        return canvas.getBoundingClientRect();
    }

    function clampScale(scale) {
        return Math.min(MAX_SCALE, Math.max(MIN_SCALE, scale));
    }

    function fitView() {
        const positions = Array.from(layout.positions.values());
        let minX = Infinity;
        let maxX = -Infinity;
        let minY = Infinity;
        let maxY = -Infinity;
        positions.forEach(function (position) {
            minX = Math.min(minX, position.x - NODE_WIDTH / 2);
            maxX = Math.max(maxX, position.x + NODE_WIDTH / 2);
            minY = Math.min(minY, position.y - NODE_HEIGHT / 2);
            maxY = Math.max(maxY, position.y + NODE_HEIGHT / 2);
        });
        const rect = canvasSize();
        const toolbar = canvas.querySelector(".tree-toolbar");
        const toolbarHeight = toolbar ? toolbar.getBoundingClientRect().height : 0;
        const topInset = toolbarHeight > 0 ? toolbarHeight + 24 : 24;
        const bottomInset = 32;
        const width = Math.max(rect.width - 96, 120);
        const height = Math.max(rect.height - topInset - bottomInset, 120);
        const fitScale = Math.min(
            width / Math.max(maxX - minX, 1),
            height / Math.max(maxY - minY, 1)
        );
        const scale = clampScale(Math.min(1.1, Math.max(0.75, fitScale)));
        const centeredOnBounds = fitScale >= 0.75;
        const targetX = centeredOnBounds ? (minX + maxX) / 2 : 0;
        const targetY = centeredOnBounds ? (minY + maxY) / 2 : 0;
        view.scale = scale;
        view.x = rect.width / 2 - targetX * scale;
        view.y = topInset + height / 2 - targetY * scale;
        applyTransform();
    }

    function zoomAt(clientX, clientY, factor) {
        const rect = canvasSize();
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
        applyTransform();
    }

    function updateUrl() {
        const protocol = window.location.protocol;
        if (protocol !== "http:" && protocol !== "https:") {
            return;
        }
        const url = new URL(window.location.href);
        url.searchParams.set("person", selectedId);
        window.history.replaceState(null, "", url);
    }

    function updateSelection() {
        nodesContainer.querySelectorAll(".tree-node").forEach(function (node) {
            const active = node.dataset.personId === selectedId;
            node.classList.toggle("is-selected", active);
            node.setAttribute("aria-pressed", active ? "true" : "false");
        });
    }

    function loadPanel(id) {
        profilePanel.load(id);
    }

    function selectPerson(id, shouldLoadPanel) {
        if (!peopleById.has(id)) {
            return;
        }
        selectedId = id;
        updateSelection();
        if (shouldLoadPanel !== false) {
            loadPanel(id);
        }
        updateUrl();
    }

    function toggleExpand(id, direction) {
        const set = direction === "up" ? expandedUp : expandedDown;
        if (set.has(id)) {
            set.delete(id);
        } else {
            set.add(id);
        }
        visible = computeVisible();
        layout = computeLayout(visible);
        if (!visible.has(selectedId)) {
            selectedId = focusId;
            loadPanel(selectedId);
            updateUrl();
        }
        render();
    }

    function sizeWorkspace() {
        const workspace = canvas.closest(".tree-workspace");
        if (!workspace) {
            return;
        }
        const top = workspace.getBoundingClientRect().top;
        const height = Math.max(window.innerHeight - top, 320);
        workspace.style.height = height + "px";
    }

    function refocus() {
        if (!peopleById.has(selectedId)) {
            return;
        }
        focusId = selectedId;
        expandedUp = new Set([focusId]);
        expandedDown = new Set([focusId]);
        visible = computeVisible();
        layout = computeLayout(visible);
        render();
        fitView();
        updateUrl();
    }

    function hideSearchResults() {
        searchResults.hidden = true;
        searchInput.setAttribute("aria-expanded", "false");
        searchResults.innerHTML = "";
        activeSearchIndex = -1;
    }

    function renderSearchResults() {
        searchResults.innerHTML = "";
        searchInput.setAttribute("aria-expanded", "true");
        searchResults.hidden = false;
        if (!searchMatches.length) {
            const empty = document.createElement("li");
            empty.className = "tree-search-empty";
            empty.textContent = labels.no_matches;
            searchResults.appendChild(empty);
            return;
        }
        searchMatches.forEach(function (person, index) {
            const item = document.createElement("li");
            const button = document.createElement("button");
            button.type = "button";
            button.className = "tree-search-result";
            if (index === activeSearchIndex) {
                button.classList.add("is-active");
            }
            button.dataset.personId = person.id;
            button.setAttribute("role", "option");
            button.setAttribute(
                "aria-selected",
                index === activeSearchIndex ? "true" : "false"
            );
            const name = document.createElement("span");
            name.textContent = person.name;
            const dates = document.createElement("span");
            dates.className = "tree-search-dates";
            dates.textContent = person.dates || "";
            button.appendChild(name);
            button.appendChild(dates);
            item.appendChild(button);
            searchResults.appendChild(item);
        });
    }

    function updateSearch() {
        const query = normalize(searchInput.value.trim());
        if (!query) {
            hideSearchResults();
            return;
        }
        const tokens = query.split(/\s+/).filter(Boolean);
        searchMatches = people.filter(function (person) {
            const name = normalizedNames.get(person.id);
            return tokens.every(function (token) {
                return name.includes(token);
            });
        }).slice(0, 12);
        activeSearchIndex = searchMatches.length ? 0 : -1;
        renderSearchResults();
    }

    function chooseSearchResult(id) {
        if (!peopleById.has(id)) {
            return;
        }
        hideSearchResults();
        searchInput.value = "";
        focusId = id;
        selectedId = id;
        expandedUp = new Set([id]);
        expandedDown = new Set([id]);
        visible = computeVisible();
        layout = computeLayout(visible);
        render();
        fitView();
        loadPanel(id);
        updateUrl();
    }

    nodesContainer.addEventListener("click", function (event) {
        const expandButton = event.target.closest(".tree-expand");
        if (expandButton) {
            toggleExpand(expandButton.dataset.personId, expandButton.dataset.expand);
            return;
        }
        const node = event.target.closest(".tree-node");
        if (node) {
            selectPerson(node.dataset.personId);
        }
    });

    searchForm.addEventListener("submit", function (event) {
        event.preventDefault();
        if (searchMatches.length) {
            chooseSearchResult(searchMatches[Math.max(0, activeSearchIndex)].id);
        }
    });

    searchInput.addEventListener("input", updateSearch);

    searchInput.addEventListener("keydown", function (event) {
        if (searchResults.hidden) {
            return;
        }
        if (event.key === "ArrowDown") {
            event.preventDefault();
            activeSearchIndex = Math.min(
                activeSearchIndex + 1,
                searchMatches.length - 1
            );
            renderSearchResults();
        } else if (event.key === "ArrowUp") {
            event.preventDefault();
            activeSearchIndex = Math.max(activeSearchIndex - 1, 0);
            renderSearchResults();
        } else if (event.key === "Enter") {
            event.preventDefault();
            if (searchMatches.length) {
                chooseSearchResult(
                    searchMatches[Math.max(0, activeSearchIndex)].id
                );
            }
        } else if (event.key === "Escape") {
            hideSearchResults();
        }
    });

    searchResults.addEventListener("click", function (event) {
        const result = event.target.closest(".tree-search-result");
        if (result) {
            chooseSearchResult(result.dataset.personId);
        }
    });

    document.addEventListener("pointerdown", function (event) {
        if (!searchForm.contains(event.target)) {
            hideSearchResults();
        }
    });

    document.querySelectorAll(".tree-controls [data-action]").forEach(function (button) {
        button.addEventListener("click", function () {
            const action = button.dataset.action;
            const rect = canvasSize();
            if (action === "zoom-in") {
                zoomAt(rect.left + rect.width / 2, rect.top + rect.height / 2, 1.25);
            } else if (action === "zoom-out") {
                zoomAt(rect.left + rect.width / 2, rect.top + rect.height / 2, 0.8);
            } else if (action === "reset") {
                fitView();
            } else if (action === "refocus") {
                refocus();
            }
        });
    });

    const pointers = new Map();
    let dragPointerId = null;

    canvas.addEventListener("pointerdown", function (event) {
        if (event.target.closest(".tree-toolbar, .tree-search-results, .tree-node, .tree-expand")) {
            return;
        }
        if (event.pointerType === "mouse" && event.button !== 0) {
            return;
        }
        pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
        canvas.setPointerCapture(event.pointerId);
        if (pointers.size === 1) {
            dragPointerId = event.pointerId;
            canvas.classList.add("is-dragging");
        } else {
            dragPointerId = null;
        }
    });

    canvas.addEventListener("pointermove", function (event) {
        if (!pointers.has(event.pointerId)) {
            return;
        }
        const before = new Map(pointers);
        const previous = pointers.get(event.pointerId);
        pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
        if (pointers.size === 2) {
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
            if (previousDistance > 0 && nextDistance > 0) {
                view.x += nextMid.x - previousMid.x;
                view.y += nextMid.y - previousMid.y;
                zoomAt(nextMid.x, nextMid.y, nextDistance / previousDistance);
                applyTransform();
            }
        } else if (pointers.size === 1 && dragPointerId === event.pointerId) {
            view.x += event.clientX - previous.x;
            view.y += event.clientY - previous.y;
            applyTransform();
        }
    });

    function endPointer(event) {
        pointers.delete(event.pointerId);
        if (pointers.size === 0) {
            dragPointerId = null;
            canvas.classList.remove("is-dragging");
        } else if (pointers.size === 1) {
            dragPointerId = Array.from(pointers.keys())[0];
        }
    }

    canvas.addEventListener("pointerup", endPointer);
    canvas.addEventListener("pointercancel", endPointer);

    canvas.addEventListener("wheel", function (event) {
        if (event.target.closest(".tree-toolbar, .tree-search-results")) {
            return;
        }
        event.preventDefault();
        const factor = Math.exp(-event.deltaY * 0.0015);
        zoomAt(event.clientX, event.clientY, factor);
    }, { passive: false });

    window.addEventListener("resize", function () {
        sizeWorkspace();
        fitView();
    });

    sizeWorkspace();
    visible = computeVisible();
    layout = computeLayout(visible);
    render();
    fitView();
})();
