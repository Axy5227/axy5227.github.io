"use strict";

(() => {
  const strings = JSON.parse(document.querySelector("#locale-data")?.textContent || "{}");
  const t = key => strings[key] || key;
  const MB = 1024 * 1024;
  const accepted = ["image/jpeg", "image/png", "image/webp"];

  async function preparePhoto(file, gallery) {
    if (!gallery) return file;
    const bitmap = await createImageBitmap(file);
    try {
      const scale = Math.min(1, 1280 / Math.max(bitmap.width, bitmap.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(bitmap.width * scale));
      canvas.height = Math.max(1, Math.round(bitmap.height * scale));
      canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      return await new Promise((resolve, reject) => canvas.toBlob(blob => {
        if (blob) resolve(blob);
        else reject(new Error("Could not prepare image"));
      }, "image/webp", .8));
    } finally {
      bitmap.close();
    }
  }

  function encode(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.addEventListener("load", () => resolve(reader.result.split(",")[1]));
      reader.addEventListener("error", reject);
      reader.readAsDataURL(file);
    });
  }

  for (const form of document.querySelectorAll(".menu-edit-form, .showcase-photo-form")) {
    const upload = form.querySelector(".menu-image-input");
    const error = form.querySelector(".menu-edit-error");
    const gallery = form.classList.contains("showcase-photo-form");
    let uploading = false;
    let prepared = false;

    form.addEventListener("submit", async event => {
      const file = upload.files[0];
      if (prepared || !file) return;
      event.preventDefault();
      if (uploading) return;
      if (!accepted.includes(file.type) || file.size > (gallery ? 10 : 2) * MB) {
        error.textContent = t(gallery ? "Choose a JPEG, PNG or WebP photo up to 10 MB." : "Upload a JPEG, PNG or WebP image up to 2 MB.");
        error.hidden = false;
        return;
      }
      error.hidden = true;
      uploading = true;
      try {
        const photo = await preparePhoto(file, gallery);
        if (photo.size > 2 * MB) {
          error.textContent = t("Upload a JPEG, PNG or WebP image up to 2 MB.");
          error.hidden = false;
          return;
        }
        form.elements.image_data.value = await encode(photo);
        prepared = true;
        form.requestSubmit();
        prepared = false;
      } catch {
        error.textContent = t("Could not read the image. Choose the file again.");
        error.hidden = false;
      } finally {
        uploading = false;
      }
    });
  }
})();

