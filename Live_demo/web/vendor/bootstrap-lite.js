/*!
 * bootstrap-lite.js — 本地兜底脚本
 * Bootstrap CDN（jsdelivr）不可达时，用最小的实现接管 data-bs-toggle="tab"
 * 的标签页切换，避免页面功能完全失效。
 */
(function () {
    if (window.bootstrap) {
        return; // 真 Bootstrap 已加载，不接管
    }

    function activate(toggle) {
        var target = toggle.getAttribute('data-bs-target');
        if (!target) {
            return;
        }
        var tabList = toggle.closest('.nav');
        if (tabList) {
            Array.prototype.forEach.call(
                tabList.querySelectorAll('[data-bs-toggle="tab"]'),
                function (item) {
                    item.classList.remove('active');
                    item.setAttribute('aria-selected', 'false');
                }
            );
        }
        toggle.classList.add('active');
        toggle.setAttribute('aria-selected', 'true');

        var pane = document.querySelector(target);
        if (!pane) {
            return;
        }
        var container = pane.parentElement;
        if (container) {
            Array.prototype.forEach.call(container.children, function (child) {
                if (child.classList && child.classList.contains('tab-pane')) {
                    child.classList.remove('active', 'show');
                }
            });
        }
        pane.classList.add('active', 'show');
    }

    document.addEventListener('click', function (event) {
        var node = event.target;
        if (!node || typeof node.closest !== 'function') {
            return;
        }
        var toggle = node.closest('[data-bs-toggle="tab"]');
        if (!toggle) {
            return;
        }
        event.preventDefault();
        activate(toggle);
    });

    document.addEventListener('DOMContentLoaded', function () {
        var toggles = document.querySelectorAll('[data-bs-toggle="tab"]');
        for (var i = 0; i < toggles.length; i += 1) {
            if (toggles[i].classList.contains('active')) {
                activate(toggles[i]);
                break;
            }
        }
    });
})();
