(function () {
  function copyText(button) {
    var target = document.querySelector(button.getAttribute("data-copy"));
    if (!target) {
      return;
    }
    var value = target.textContent || "";
    if (!navigator.clipboard || !navigator.clipboard.writeText) {
      return;
    }
    navigator.clipboard.writeText(value).then(function () {
      var original = button.textContent;
      button.textContent = "Đã sao chép";
      window.setTimeout(function () {
        button.textContent = original;
      }, 1600);
    });
  }

  function togglePassword(button) {
    var input = document.getElementById(button.getAttribute("aria-controls"));
    if (!input) {
      return;
    }
    var hidden = input.getAttribute("type") === "password";
    input.setAttribute("type", hidden ? "text" : "password");
    button.textContent = hidden ? "Ẩn" : "Hiện";
    button.setAttribute("aria-pressed", hidden ? "true" : "false");
  }

  document.addEventListener("click", function (event) {
    var copyButton = event.target.closest("[data-copy]");
    if (copyButton) {
      copyText(copyButton);
      return;
    }
    var toggle = event.target.closest("[data-toggle-password]");
    if (toggle) {
      togglePassword(toggle);
    }
  });
})();
