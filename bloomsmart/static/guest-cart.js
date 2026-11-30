(function () {
    "use strict";

    const storageKey = "bloomsmart_guest_cart_v1";
    let storageError = "";

    function announce(message) {
        const status = document.querySelector(
            "[data-guest-cart-status], [data-guest-cart-message]"
        );
        if (status) {
            status.textContent = message;
        }
    }

    function readCart() {
        try {
            const raw = localStorage.getItem(storageKey);
            if (!raw) {
                return {};
            }
            const parsed = JSON.parse(raw);
            if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
                throw new Error("Invalid cart data");
            }
            const cart = {};
            Object.entries(parsed).forEach(([productId, rawQuantity]) => {
                const quantity = Number(rawQuantity);
                if (productId && Number.isFinite(quantity) && quantity > 0) {
                    cart[productId] = Math.min(quantity, 99);
                }
            });
            return cart;
        } catch (_error) {
            storageError = "無法讀取本機購物車資料。";
            return {};
        }
    }

    function writeCart(cart) {
        try {
            localStorage.setItem(storageKey, JSON.stringify(cart));
            storageError = "";
            return true;
        } catch (_error) {
            storageError = "無法儲存本機購物車，請檢查瀏覽器儲存空間設定。";
            announce(storageError);
            return false;
        }
    }

    function quantityText(quantity) {
        return String(Number(quantity.toFixed(3)));
    }

    function updateCount(cart) {
        const count = Object.values(cart).reduce(
            (total, quantity) => total + Number(quantity),
            0
        );
        document.querySelectorAll("[data-guest-cart-count]").forEach((element) => {
            element.textContent = quantityText(count);
        });
    }

    function renderGuestCart() {
        const rows = document.querySelector("[data-guest-cart-rows]");
        if (!rows) {
            return;
        }

        const productsElement = document.querySelector("#guest-cart-products");
        const products = productsElement ? JSON.parse(productsElement.textContent) : [];
        const productsById = new Map(products.map((product) => [product.id, product]));
        const cart = readCart();
        let total = 0;
        rows.replaceChildren();

        Object.entries(cart).forEach(([productId, quantity]) => {
            const product = productsById.get(productId);
            const unitPrice = product ? Number(product.price) : 0;
            const subtotal = unitPrice * Number(quantity);
            total += subtotal;

            const row = document.createElement("tr");
            const nameCell = document.createElement("td");
            nameCell.textContent = product ? product.name : "產品已不存在";
            if (product && product.is_suspended) {
                const suspended = document.createElement("span");
                suspended.className = "suspended-label";
                suspended.textContent = " 停售";
                nameCell.appendChild(suspended);
            }

            const priceCell = document.createElement("td");
            priceCell.textContent = `$${unitPrice.toFixed(2)}`;
            const quantityCell = document.createElement("td");
            const form = document.createElement("form");
            const input = document.createElement("input");
            input.className = "shop-quantity-input";
            input.type = "number";
            input.min = product ? product.quantity_step : "0.001";
            input.step = product ? product.quantity_step : "0.001";
            input.max = "99";
            input.value = quantityText(Number(quantity));
            form.appendChild(input);

            const updateButton = document.createElement("button");
            updateButton.className = "btn btn-blue btn-sm";
            updateButton.type = "submit";
            updateButton.textContent = "更新";
            form.appendChild(updateButton);
            form.addEventListener("submit", (event) => {
                event.preventDefault();
                const nextQuantity = Number(input.value);
                if (!Number.isFinite(nextQuantity) || nextQuantity < 0 || nextQuantity > 99) {
                    announce("數量必須介乎 0 至 99。");
                    return;
                }
                const step = Number(input.step);
                if (nextQuantity > 0 && Math.abs(nextQuantity / step - Math.round(nextQuantity / step)) > 1e-8) {
                    announce("請輸入符合產品單位的數量。");
                    return;
                }
                const nextCart = readCart();
                if (nextQuantity === 0) {
                    delete nextCart[productId];
                } else {
                    nextCart[productId] = nextQuantity;
                }
                if (writeCart(nextCart)) {
                    renderGuestCart();
                }
            });
            quantityCell.appendChild(form);

            const subtotalCell = document.createElement("td");
            subtotalCell.textContent = `$${subtotal.toFixed(2)}`;
            const actionCell = document.createElement("td");
            const removeButton = document.createElement("button");
            removeButton.className = "btn btn-red btn-sm";
            removeButton.type = "button";
            removeButton.textContent = "刪除";
            removeButton.addEventListener("click", () => {
                const nextCart = readCart();
                delete nextCart[productId];
                if (writeCart(nextCart)) {
                    renderGuestCart();
                }
            });
            actionCell.appendChild(removeButton);
            row.append(nameCell, priceCell, quantityCell, subtotalCell, actionCell);
            rows.appendChild(row);
        });

        const emptyMessage = document.querySelector("[data-guest-cart-empty]");
        const checkoutLink = document.querySelector("[data-guest-checkout]");
        const totalElement = document.querySelector("[data-guest-cart-total]");
        if (emptyMessage) {
            emptyMessage.hidden = Object.keys(cart).length > 0;
        }
        if (checkoutLink) {
            checkoutLink.hidden = Object.keys(cart).length === 0;
        }
        if (totalElement) {
            totalElement.textContent = total.toFixed(2);
        }
        updateCount(cart);
        if (storageError) {
            announce(storageError);
        }
    }

    document.querySelectorAll("[data-guest-cart-add]").forEach((form) => {
        form.addEventListener("submit", (event) => {
            event.preventDefault();
            const productId = form.elements.product_id.value;
            const quantity = Number(form.elements.quantity.value);
            if (!Number.isFinite(quantity) || quantity <= 0 || quantity > 99) {
                announce("請輸入 0 至 99 之間的有效數量。");
                return;
            }
            const cart = readCart();
            cart[productId] = Math.min(
                Math.round(((cart[productId] || 0) + quantity) * 1000) / 1000,
                99
            );
            if (writeCart(cart)) {
                updateCount(cart);
                const status = form.parentElement.querySelector("[data-guest-cart-status]");
                if (status) {
                    status.textContent = "已加入本機購物車。";
                }
            }
        });
    });

    const loginForm = document.querySelector('form[action="/login"]');
    if (loginForm) {
        loginForm.addEventListener("submit", () => {
            const payload = loginForm.querySelector("[data-guest-cart-payload]");
            if (payload) {
                const cart = readCart();
                payload.value = Object.keys(cart).length ? JSON.stringify(cart) : "";
            }
            if (storageError) {
                announce(storageError);
            }
        });
    }

    if (new URLSearchParams(window.location.search).get("guest_cart_merged") === "1") {
        try {
            localStorage.removeItem(storageKey);
        } catch (_error) {
            announce("購物車已同步，但無法清除本機暫存。");
        }
    }

    renderGuestCart();
    const cart = readCart();
    updateCount(cart);
    if (storageError) {
        announce(storageError);
    }
})();
