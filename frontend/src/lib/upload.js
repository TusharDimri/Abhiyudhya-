import api from "./api";

/* Photos only Safari shows: a phone's HEIC / HEIF (every iPhone, many
   Android phones) and TIFF. Chrome, Edge and Firefox can't display them. One
   becomes a JPEG here when this browser can read it (Safari can); otherwise
   it goes up as it is and the API keeps a JPEG copy beside it, which is what
   every link to it opens (backend services/photos.py). */
const ONLY_SAFARI_TYPE = /^image\/(heic|heif|heic-sequence|heif-sequence|tiff)$/i;
const ONLY_SAFARI_NAME = /\.(heic|heif|hif|tiff?)$/i;
// a file's type from its name, where the browser doesn't say (a HEIC on Windows)
const TYPE_BY_ENDING = {
  heic: "image/heic", heif: "image/heif", hif: "image/heif", tif: "image/tiff", tiff: "image/tiff",
  jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", webp: "image/webp", gif: "image/gif",
  avif: "image/avif", bmp: "image/bmp", pdf: "application/pdf",
};

/* A file picker's list of what it offers. "image/*" alone hides a HEIC on a
   Windows PC without Microsoft's HEIF extension, so the endings are named too. */
export const acceptPhotos = (accept = "image/*") =>
  (accept.includes("image/*") ? `${accept},.heic,.heif` : accept);

/* A visit's or lecture's report: a PDF, a Word file or a photo of a paper
   one (the server's REPORT_ENDINGS, api/registry.py). */
export const REPORT_ACCEPT = ".pdf,.doc,.docx,application/pdf,application/msword,"
  + "application/vnd.openxmlformats-officedocument.wordprocessingml.document,image/*,.heic,.heif";
export const isReportFile = (file) => /\.(pdf|docx?|jpe?g|png|webp|heic|heif)$/i.test(file?.name || "");
export const isPhotoKey = (key) => /\.(jpe?g|png|webp|heic|heif)$/i.test(String(key || "").split("?")[0]);

export const fileType = (file) =>
  file.type || TYPE_BY_ENDING[String(file.name).split(".").pop().toLowerCase()] || "application/octet-stream";
export const isPhotoFile = (file) => fileType(file).startsWith("image/");
const onlySafari = (file) => ONLY_SAFARI_TYPE.test(fileType(file)) || ONLY_SAFARI_NAME.test(file.name);

// links to the JPEG copies made for this browser's uploads - their previews
const copies = new Map();
// a link showing an uploaded photo that this browser can't show from the file (a HEIC in Chrome)
export const previewLink = (key) => copies.get(key) || null;

/* Put a file in storage straight from the browser: the API hands out a
   one-time upload link (pre-signed), the file goes to that link, and what we
   keep is its storage key - saved on the record like any other answer. */
export async function uploadFile(file) {
  const type = fileType(file);   // the same in the link and in the upload, or storage refuses it
  const { data } = await api.post("/uploads/presign", { filename: file.name, content_type: type });
  const res = await fetch(data.upload_url, { method: "PUT", body: file, headers: { "Content-Type": type } });
  if (!res.ok) throw new Error(`Upload failed (${res.status})`);
  if (onlySafari(file)) {
    // its JPEG copy, made now so it opens at once wherever it's shown
    try {
      const { data: made } = await api.post("/uploads/viewable", { path: data.public_path });
      if (made.view_src) copies.set(data.public_path, made.view_src);
    } catch { /* then the copy is made the first time it's opened */ }
  }
  return data.public_path;
}

/* Phone photos are 2-4 MB. At 1600 px on the long side and JPEG quality 0.8
   they are about 300 KB - still clear as evidence, and far less to send over
   a school's mobile data and to keep in storage. A photo only Safari shows
   becomes a JPEG whatever its size, where this browser can read it. A photo
   that can't be shrunk (an unusual format, an old browser) goes up as it is. */
const PHOTO_MAX_SIDE = 1600;
const PHOTO_QUALITY = 0.8;

export async function shrinkPhoto(file) {
  const convert = onlySafari(file);
  if (!convert && (!/^image\/(jpeg|png|webp)$/.test(file.type) || file.size < 400 * 1024)) return file;
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();
    img.src = url;
    await img.decode();   // (Chrome can't read a HEIC: it goes up as it is)
    const scale = Math.min(1, PHOTO_MAX_SIDE / Math.max(img.naturalWidth, img.naturalHeight));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(img.naturalWidth * scale);
    canvas.height = Math.round(img.naturalHeight * scale);
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#fff";   // see-through parts of a PNG would turn black in a JPEG
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", PHOTO_QUALITY));
    if (!blob || (!convert && blob.size >= file.size)) return file;
    return new File([blob], file.name.replace(/\.[^.]*$/, "") + ".jpg", { type: "image/jpeg" });
  } catch {
    return file;
  } finally {
    URL.revokeObjectURL(url);
  }
}
