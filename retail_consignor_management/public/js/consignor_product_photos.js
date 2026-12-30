(function () {
  "use strict";
  var MAX = 10;
  var MAX_BYTES = 10 * 1024 * 1024;
  var ACCEPT = /\.(jpe?g|png|webp|gif)$/i;

  function responseError(xhr, data) {
    if (data) {
      try {
        var messages = JSON.parse(data._server_messages || "[]").map(function (m) {
          var parsed = JSON.parse(m);
          return parsed.message || "";
        }).filter(Boolean);
        if (messages.length) {
          var div = document.createElement("div");
          div.innerHTML = messages.join(" ");
          return new Error(div.textContent);
        }
      } catch (e) { /* Use the general message below. */ }
      if (data._error_message) return new Error(String(data._error_message));
    }
    return new Error(xhr.status === 413 ? "The picture is too large." : "The pictures could not be saved. Try again.");
  }

  function post(method, data) {
    var fd = data;
    if (!(data instanceof FormData)) {
      fd = new FormData();
      Object.keys(data).forEach(function (key) {
        fd.append(key, typeof data[key] === "string" ? data[key] : JSON.stringify(data[key]));
      });
    }
    return new Promise(function (resolve, reject) {
      var xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/method/retail_consignor_management.product_photos." + method);
      xhr.setRequestHeader("X-Frappe-CSRF-Token", frappe.csrf_token);
      xhr.onload = function () {
        var r = null;
        try { r = JSON.parse(xhr.responseText); } catch (e) { r = null; }
        if (xhr.status >= 200 && xhr.status < 300 && r && r.message) resolve(r.message);
        else reject(responseError(xhr, r));
      };
      xhr.onerror = function () { reject(new Error("The pictures could not be uploaded. Check your connection and try again.")); };
      xhr.send(fd);
    });
  }

  function create() {
    var input = document.getElementById("product-photos");
    var grid = document.getElementById("photo-preview");
    var count = document.getElementById("photo-count");
    var error = document.getElementById("photo-error");
    var initial = JSON.parse(grid.getAttribute("data-photos") || "[]");
    var photos = initial.map(function (url) { return { url: url, preview: url }; });
    var discarded = [];
    var busy = false;
    var dragged = null;

    function showError(messages) {
      error.textContent = Array.isArray(messages) ? messages.join(" ") : messages || "";
      error.hidden = !error.textContent;
    }

    function button(text, label, disabled, action) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "cx-btn cx-btn-secondary";
      b.textContent = text;
      b.setAttribute("aria-label", label);
      b.disabled = busy || disabled;
      b.addEventListener("click", action);
      return b;
    }

    function move(from, to, focusAction) {
      if (busy || from === to || from < 0 || to < 0 || from >= photos.length || to >= photos.length) return;
      var item = photos.splice(from, 1)[0];
      photos.splice(to, 0, item);
      showError("");
      render();
      var card = grid.children[to];
      if (card && focusAction) {
        var target = card.querySelector('[data-action="' + focusAction + '"]');
        if (!target || target.disabled) target = card.querySelector("button:not(:disabled)");
        if (target) target.focus();
      }
    }

    function remove(index) {
      if (busy) return;
      var item = photos.splice(index, 1)[0];
      if (item.file) URL.revokeObjectURL(item.preview);
      if (item.uploaded) discarded.push(item.uploaded);
      showError("");
      render();
    }

    function render() {
      grid.innerHTML = "";
      photos.forEach(function (photo, idx) {
        var card = document.createElement("div");
        card.className = "cx-photo" + (idx === 0 ? " cx-photo-main" : "");
        card.draggable = !busy;
        var number = idx + 1;

        var img = document.createElement("img");
        img.src = photo.preview;
        img.alt = "Picture " + number;
        img.draggable = false;
        card.appendChild(img);

        var label = document.createElement("div");
        label.className = "cx-photo-label";
        label.textContent = idx === 0 ? "Main picture" : "Picture " + number;
        card.appendChild(label);

        if (photo.file) {
          var filename = document.createElement("div");
          filename.className = "cx-photo-name cx-muted";
          filename.textContent = photo.file.name;
          filename.title = photo.file.name;
          card.appendChild(filename);
        }

        var moves = document.createElement("div");
        moves.className = "cx-photo-moves";
        var left = button("←", "Move picture " + number + " left", idx === 0, function () {
          move(idx, idx - 1, "left");
        });
        left.dataset.action = "left";
        left.title = "Move left";
        var right = button("→", "Move picture " + number + " right", idx === photos.length - 1, function () {
          move(idx, idx + 1, "right");
        });
        right.dataset.action = "right";
        right.title = "Move right";
        moves.appendChild(left);
        moves.appendChild(right);
        card.appendChild(moves);

        if (idx > 0) {
          card.appendChild(button("Make main", "Make picture " + number + " the main picture", false, function () {
            move(idx, 0, "right");
          }));
        }
        card.appendChild(button("Remove", "Remove picture " + number, false, function () { remove(idx); }));

        card.addEventListener("dragstart", function (e) {
          if (busy) { e.preventDefault(); return; }
          dragged = idx;
          card.classList.add("cx-photo-dragging");
          if (e.dataTransfer) {
            e.dataTransfer.effectAllowed = "move";
            e.dataTransfer.setData("text/plain", String(idx));
          }
        });
        card.addEventListener("dragover", function (e) {
          if (dragged !== null) e.preventDefault();
        });
        card.addEventListener("drop", function (e) {
          if (dragged === null) return;
          e.preventDefault();
          var from = dragged;
          dragged = null;
          move(from, idx);
        });
        card.addEventListener("dragend", function () {
          dragged = null;
          card.classList.remove("cx-photo-dragging");
        });
        grid.appendChild(card);
      });
      count.textContent = photos.length + " of " + MAX + " pictures";
      input.disabled = busy || photos.length >= MAX;
      grid.hidden = photos.length === 0;
    }

    input.addEventListener("change", function () {
      if (busy) return;
      var files = Array.prototype.slice.call(input.files || []);
      input.value = "";
      var errors = [], valid = [];
      files.forEach(function (file) {
        if (!ACCEPT.test(file.name)) {
          errors.push(file.name + ": use a JPG, PNG, WebP or GIF picture.");
        } else if (!file.size) {
          errors.push(file.name + " is empty.");
        } else if (file.size > MAX_BYTES) {
          errors.push(file.name + " is larger than 10 MB.");
        } else {
          var duplicate = photos.concat(valid).some(function (p) {
            return p.file && p.file.name === file.name && p.file.size === file.size &&
              p.file.lastModified === file.lastModified;
          });
          if (duplicate) errors.push(file.name + " is already added.");
          else valid.push({ file: file });
        }
      });
      if (photos.length + valid.length > MAX) {
        var remaining = Math.max(0, MAX - photos.length);
        errors.push("You can add up to " + MAX + " pictures. You can add " + remaining + " more.");
      } else {
        valid.forEach(function (p) {
          p.preview = URL.createObjectURL(p.file);
          photos.push(p);
        });
      }
      showError(errors);
      render();
    });

    function changed() {
      if (discarded.length || photos.length !== initial.length) return true;
      return photos.some(function (p, idx) { return !!p.file || p.url !== initial[idx]; });
    }

    function validate() {
      if (photos.length > MAX) {
        showError("A product can have up to " + MAX + " pictures. Remove some before saving.");
        return false;
      }
      return true;
    }

    async function save(product, statusEl) {
      if (!changed()) return;
      if (!validate()) throw new Error(error.textContent);
      var uploads = photos.filter(function (p) { return p.file && !p.uploaded; });
      for (var i = 0; i < uploads.length; i++) {
        var p = uploads[i];
        statusEl.textContent = "Uploading picture " + (i + 1) + " of " + uploads.length + "…";
        var fd = new FormData();
        fd.append("product", product);
        fd.append("photo_count", String(photos.length));
        fd.append("file", p.file, p.file.name);
        var uploaded = await post("upload_product_photo", fd);
        p.uploaded = uploaded.name;
      }
      statusEl.textContent = "Saving pictures…";
      var result = await post("save_product_photos", {
        product: product,
        photos: photos.map(function (p) { return p.file ? { file: p.uploaded } : { image: p.url }; }),
        original: initial,
        discard: discarded
      });
      photos.forEach(function (p) { if (p.file) URL.revokeObjectURL(p.preview); });
      initial = result.photos.slice();
      photos = initial.map(function (url) { return { url: url, preview: url }; });
      discarded = [];
      render();
    }

    function setBusy(value) {
      busy = !!value;
      render();
    }

    render();
    return {
      save: save,
      validate: validate,
      setBusy: setBusy,
      showError: showError,
      count: function () { return photos.length; }
    };
  }

  window.ConsignorProductPhotos = { create: create };

})();
