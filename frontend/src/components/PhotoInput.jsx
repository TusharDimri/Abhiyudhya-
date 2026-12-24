/* A photo answer on a form: "Take photo" opens the camera straight away,
   "Choose from gallery" (beside it) picks one already on the device.
   On a phone the camera is the phone's own camera app (the `capture` input);
   on a laptop there's no such app, so the webcam opens here in a small
   window instead. Whatever is picked is uploaded and its storage key becomes
   the field's value.
   cameraOnly (a trainer's daily attendance): no gallery - the photo must be
   taken now. On every device, a phone too, the camera opens live in a window
   here, never through a file input (a phone's file input can still offer the
   gallery in some browsers); there's no "Choose from gallery" and no file
   picker to fall back to if the camera won't open. */
import { useEffect, useRef, useState } from "react";
import { Camera, Image as ImageIcon, RefreshCw, SwitchCamera, X } from "lucide-react";
import { acceptPhotos, isPhotoFile, previewLink, shrinkPhoto, uploadFile } from "../lib/upload";

const isTouch = () => typeof window !== "undefined" && window.matchMedia?.("(pointer: coarse)").matches;
const canStream = () => !!navigator.mediaDevices?.getUserMedia;

const NO_CAMERA = "The camera couldn't be opened - allow camera access in the browser and try again.";
const NO_LIVE_CAMERA = "This browser can't open the camera here - open the portal in Chrome or Safari and allow camera access.";

export default function PhotoInput({ value, onChange, onError, label = "Photo", cameraOnly = false }) {
  const cameraRef = useRef(null);
  const galleryRef = useRef(null);
  const [preview, setPreview] = useState("");      // this browser's copy, to show what was taken
  const [busy, setBusy] = useState(false);
  const [webcam, setWebcam] = useState(false);

  useEffect(() => () => { if (preview) URL.revokeObjectURL(preview); }, [preview]);

  const take = async (file) => {
    if (!file) return;
    // (by its name too: a HEIC can come without a type, e.g. on Windows)
    if (!isPhotoFile(file)) { onError?.("Choose a photo (an image file)."); return; }
    setBusy(true);
    try {
      const photo = await shrinkPhoto(file);
      const key = await uploadFile(photo);
      // a photo this browser can't show itself (a HEIC in Chrome): its JPEG copy
      setPreview(previewLink(key) || URL.createObjectURL(photo));
      onChange(key);
      onError?.("");
    } catch {
      onError?.("The photo couldn't be uploaded - check the connection and try again.");
    } finally {
      setBusy(false);
    }
  };

  const openCamera = () => {
    if (cameraOnly) {
      // live, here, on a phone as on a laptop - or not at all
      if (canStream()) setWebcam(true);
      else onError?.(NO_LIVE_CAMERA);
    } else if (!isTouch() && canStream()) setWebcam(true);
    else cameraRef.current?.click();
  };
  // the webcam wouldn't open: pick a file instead - unless it must be taken now
  const webcamFailed = () => {
    setWebcam(false);
    if (cameraOnly) onError?.(NO_CAMERA);
    else cameraRef.current?.click();
  };
  const clear = () => { setPreview(""); onChange(""); };

  return (
    <div className="photo-input">
      {/* the phone's camera app, and the gallery - hidden, opened by the
          buttons; neither exists when the photo must be taken live */}
      {!cameraOnly && (
        <>
          <input ref={cameraRef} type="file" accept="image/*" capture="environment" hidden
            onChange={(e) => { take(e.target.files[0]); e.target.value = ""; }} />
          <input ref={galleryRef} type="file" accept={acceptPhotos()} hidden
            onChange={(e) => { take(e.target.files[0]); e.target.value = ""; }} />
        </>
      )}

      {value ? (
        <div className="photo-done">
          {/* (a preview that won't show: "Photo attached" - it's uploaded either way) */}
          {preview ? <img src={preview} alt={label} onError={() => setPreview("")} />
            : <span className="photo-attached"><ImageIcon size={18} /> Photo attached</span>}
          <div className="photo-done-actions">
            <button type="button" className="btn btn-ghost btn-sm" onClick={openCamera} disabled={busy}>
              <RefreshCw size={14} /> Retake
            </button>
            <button type="button" className="btn btn-ghost btn-sm" onClick={clear} disabled={busy} aria-label={`Remove ${label}`}>
              <X size={14} /> Remove
            </button>
          </div>
        </div>
      ) : (
        <div className="photo-buttons">
          <button type="button" className="btn btn-primary" onClick={openCamera} disabled={busy}>
            <Camera size={16} /> {busy ? "Uploading…" : "Take photo"}
          </button>
          {!cameraOnly && (
            <button type="button" className="btn btn-ghost" onClick={() => galleryRef.current?.click()} disabled={busy}>
              <ImageIcon size={16} /> Choose from gallery
            </button>
          )}
        </div>
      )}

      {webcam && (
        <Webcam cameraOnly={cameraOnly} onClose={() => setWebcam(false)}
          onShot={(file) => { setWebcam(false); take(file); }} onFail={webcamFailed} />
      )}
    </div>
  );
}

/* The camera, live, with a button to take the picture - a laptop's webcam,
   or a phone's (back camera first, with a switch to the front one). */
function Webcam({ onClose, onShot, onFail, cameraOnly }) {
  const videoRef = useRef(null);
  const [error, setError] = useState("");
  const [facing, setFacing] = useState("environment");
  const [cameras, setCameras] = useState(0);

  useEffect(() => {
    let stream;
    let gone = false;
    navigator.mediaDevices.getUserMedia({ video: { facingMode: facing }, audio: false })
      .then((s) => {
        if (gone) { s.getTracks().forEach((t) => t.stop()); return; }
        stream = s;
        if (videoRef.current) videoRef.current.srcObject = s;
        // (a device lists its cameras only once one may be used)
        navigator.mediaDevices.enumerateDevices?.()
          .then((all) => !gone && setCameras(all.filter((d) => d.kind === "videoinput").length))
          .catch(() => {});
      })
      .catch(() => setError(cameraOnly ? NO_CAMERA
        : "The camera couldn't be opened - allow camera access in the browser, or choose from the gallery."));
    return () => { gone = true; stream?.getTracks().forEach((t) => t.stop()); };
  }, [facing]);

  const snap = () => {
    const v = videoRef.current;
    if (!v?.videoWidth) return;
    const canvas = document.createElement("canvas");
    canvas.width = v.videoWidth;
    canvas.height = v.videoHeight;
    canvas.getContext("2d").drawImage(v, 0, 0);
    canvas.toBlob((blob) => {
      if (blob) onShot(new File([blob], `photo-${Date.now()}.jpg`, { type: "image/jpeg" }));
    }, "image/jpeg", 0.9);
  };

  return (
    <div className="overlay camera-overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="drawer camera-box">
        <header>
          <h3 style={{ margin: 0 }}>Take photo</h3>
          <button type="button" className="close" onClick={onClose}><X size={18} strokeWidth={2} /></button>
        </header>
        <div className="body">
          {error
            ? <p className="hint">{error}</p>
            : <video ref={videoRef} autoPlay playsInline muted className="camera-video" />}
        </div>
        <footer>
          <button type="button" className="btn btn-ghost" onClick={error ? onFail : onClose}>
            {error ? (cameraOnly ? "Close" : "Choose a file instead") : "Cancel"}
          </button>
          {!error && cameras > 1 && (
            <button type="button" className="btn btn-ghost" onClick={() => setFacing((f) => (f === "environment" ? "user" : "environment"))}
              aria-label="Switch between the front and back camera">
              <SwitchCamera size={16} /> Switch
            </button>
          )}
          {!error && <button type="button" className="btn btn-primary" onClick={snap}><Camera size={16} /> Capture</button>}
        </footer>
      </div>
    </div>
  );
}
