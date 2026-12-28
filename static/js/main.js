// University Management & File Tracking System - Main Script

document.addEventListener("DOMContentLoaded", function () {
    // 1. Mobile Sidebar Toggle & Backdrop Dismiss
    const sidebarToggle = document.getElementById("sidebarToggle");
    const sidebar = document.querySelector(".sidebar");
    const sidebarBackdrop = document.getElementById("sidebarBackdrop");
    if (sidebarToggle && sidebar) {
        sidebarToggle.addEventListener("click", function () {
            sidebar.classList.toggle("show");
            if (sidebarBackdrop) sidebarBackdrop.classList.toggle("show");
        });
    }
    if (sidebarBackdrop && sidebar) {
        sidebarBackdrop.addEventListener("click", function () {
            sidebar.classList.remove("show");
            sidebarBackdrop.classList.remove("show");
        });
    }

    // 2. Auto-dismiss Alert Messages after 5 seconds
    const alerts = document.querySelectorAll(".alert-dismissible");
    alerts.forEach(function (alert) {
        setTimeout(function () {
            try {
                const bsAlert = bootstrap.Alert.getOrCreateInstance(alert);
                bsAlert.close();
            } catch (e) {
                alert.style.display = "none";
            }
        }, 5000);
    });

    // 3. Client-side Live Table Filter
    const liveSearchInput = document.getElementById("liveTableSearch");
    if (liveSearchInput) {
        liveSearchInput.addEventListener("keyup", function () {
            const query = this.value.toLowerCase().trim();
            const tableRows = document.querySelectorAll(".live-search-table tbody tr");
            tableRows.forEach(function (row) {
                const rowText = row.textContent.toLowerCase();
                if (rowText.includes(query)) {
                    row.style.display = "";
                } else {
                    row.style.display = "none";
                }
            });
        });
    }

    // 4. Confirmation Dialogs for Dangerous / State Changes
    const confirmForms = document.querySelectorAll(".confirm-action");
    confirmForms.forEach(function (form) {
        form.addEventListener("submit", function (e) {
            const message = form.getAttribute("data-confirm-message") || "Are you sure you want to perform this action?";
            if (!confirm(message)) {
                e.preventDefault();
            }
        });
    });

    // 5. Password Visibility Toggle
    const togglePasswordButtons = document.querySelectorAll(".toggle-password-btn");
    togglePasswordButtons.forEach(function (btn) {
        btn.addEventListener("click", function () {
            const targetId = btn.getAttribute("data-target");
            const input = document.getElementById(targetId);
            if (input) {
                if (input.type === "password") {
                    input.type = "text";
                    btn.innerHTML = '<i class="bi bi-eye-slash"></i>';
                } else {
                    input.type = "password";
                    btn.innerHTML = '<i class="bi bi-eye"></i>';
                }
            }
        });
    });
});

